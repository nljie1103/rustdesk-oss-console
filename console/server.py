"""Explicit installation of a fresh official OSS server; never adopts or replaces existing servers."""
import argparse
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import stat
import subprocess
import sys
import time

from . import discovery

IMAGE="rustdesk/rustdesk-server:latest"
LABEL="org.jiuliu.rustdesk-oss-console.server"


def docker(*args, timeout=30):
    return subprocess.run([*discovery.DOCKER,*args],check=True,capture_output=True,text=True,timeout=timeout).stdout.strip()


def validate_ports(p,r):
    if not 1025<=p<=65532 or not 1025<=r<=65533 or r in (p,p-1):
        raise ValueError("ID/中继端口无效或冲突")


def no_existing():
    ids=docker("ps","-aq","--no-trunc").split()
    if ids:
        for obj in json.loads(docker("inspect",*ids)):
            if discovery.official(obj) or Path(obj.get("Path","")).name in ("hbbs","hbbr"):
                raise ValueError("已存在 RustDesk 容器（包括停止状态），请先使用通用接入，不会重复部署")
    for entry in Path("/proc").glob("[0-9]*/comm"):
        try:
            if entry.read_text().strip() in ("hbbs","hbbr"):
                raise ValueError("检测到原生或其他 RustDesk 服务进程，拒绝重复部署")
        except (FileNotFoundError,PermissionError,ProcessLookupError):
            continue


def preflight(directory,bind,p,r,prefix):
    validate_ports(p,r)
    bind=str(ipaddress.IPv4Address(bind))
    if bind!="0.0.0.0" and bind not in discovery.local_addresses():
        raise ValueError("监听地址必须是本机 IPv4")
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,47}",prefix):
        raise ValueError("无效容器名前缀")
    directory=Path(directory)
    if any(ch in str(directory) for ch in (",","\r","\n")):
        raise ValueError("数据目录不能包含逗号或换行")
    if not directory.is_absolute() or directory.resolve()!=directory or directory.exists() or directory.is_symlink():
        raise ValueError("数据目录必须是尚不存在的绝对路径，不能覆盖或使用符号链接")
    parent=directory.parent
    st=parent.stat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid!=0 or st.st_mode & 0o022:
        raise ValueError("数据目录父目录必须由 root 所有且不可被其他用户写入")
    no_existing()
    existing=set(docker("ps","-a","--format","{{.Names}}").splitlines())
    if existing.intersection({prefix+"-hbbs",prefix+"-hbbr"}):
        raise ValueError("容器名称已存在")
    checks=[]
    try:
        for typ,prt in ((socket.SOCK_STREAM,p-1),(socket.SOCK_STREAM,p),(socket.SOCK_DGRAM,p),(socket.SOCK_STREAM,r)):
            s=socket.socket(socket.AF_INET,typ);checks.append(s);s.bind((bind,prt))
    finally:
        for s in checks:s.close()
    return directory,bind


def deploy(directory,bind,p,r,prefix,ident,relay,use_local=False):
    directory,bind=preflight(directory,bind,p,r,prefix)
    ident=discovery.external(ident,p); relay=discovery.external(relay,r)
    if int(ident.rsplit(":",1)[1])!=p or int(relay.rsplit(":",1)[1])!=r:
        raise ValueError("新装服务端的外部端口必须与监听端口相同；特殊映射请手动接入")
    if not use_local:
        docker("pull",IMAGE,timeout=180)
    image=json.loads(docker("image","inspect",IMAGE))[0]
    digests=[ref for ref in image.get("RepoDigests",[]) if discovery.IMAGE.fullmatch(ref) and "@sha256:" in ref]
    if not digests:
        raise ValueError("官方镜像没有可固定的 digest")
    pinned=digests[0]
    preflight(directory,bind,p,r,prefix)
    directory.mkdir(mode=0o700)
    created=[]
    common=["--pull","never","--restart","unless-stopped","--cap-drop","ALL",
            "--security-opt","no-new-privileges:true","--log-driver","json-file",
            "--log-opt","max-size=10m","--log-opt","max-file=3","--label",LABEL+"=true",
            "--mount",f"type=bind,src={directory},dst=/root","--workdir","/root"]
    def launch(name,ports,command):
        argv=["create","--name",name,*common]
        for mapping in ports:
            argv.extend(["-p",mapping])
        ident=docker(*argv,pinned,*command)
        created.append(ident)
        docker("start",ident)
    try:
        launch(prefix+"-hbbs",[f"{bind}:{p-1}:{p-1}/tcp",f"{bind}:{p}:{p}/tcp",f"{bind}:{p}:{p}/udp"],["hbbs","-p",str(p),"-k","_","-r",relay])
        for _ in range(40):
            if (directory/"id_ed25519.pub").is_file() and (directory/"db_v2.sqlite3").is_file():
                break
            time.sleep(.25)
        else: raise RuntimeError("hbbs 未生成公钥与数据库")
        launch(prefix+"-hbbr",[f"{bind}:{r}:{r}/tcp"],["hbbr","-p",str(r),"-k","_"])
        for _ in range(20):
            objects=json.loads(docker("inspect",*created))
            if all(obj["State"]["Running"] for obj in objects):
                pairs,_=discovery.pair_servers(objects,discovery.local_addresses())
                if len(pairs)==1:
                    result=discovery.finalize(pairs[0],ident,relay)
                    result["image"]=pinned
                    return result
            time.sleep(.3)
        raise RuntimeError("新建服务端未通过运行和协议验证")
    except BaseException:
        for container in reversed(created):
            try:docker("rm","-f",container)
            except (OSError,subprocess.SubprocessError):pass
        # Never delete persisted keys/database automatically, even on failure.
        print(f"已尝试移除本次新建容器；保留数据目录 {directory} 供检查。",file=sys.stderr)
        raise


def main():
    parser=argparse.ArgumentParser(description="显式部署新的官方 RustDesk OSS 服务端（不修改已有服务）")
    parser.add_argument("--id-server",required=True,help="客户端可访问的 IP/域名")
    parser.add_argument("--relay-server")
    parser.add_argument("--id-port",type=int,default=21116)
    parser.add_argument("--relay-port",type=int,default=21117)
    parser.add_argument("--bind",default="0.0.0.0")
    parser.add_argument("--data-dir",default="/var/lib/rustdesk-oss-server")
    parser.add_argument("--name-prefix",default="rd-oss")
    parser.add_argument("--use-local-image",action="store_true")
    parser.add_argument("--yes",action="store_true",help="明确确认创建新服务并发布 TCP/UDP 端口")
    args=parser.parse_args()
    if os.geteuid()!=0:
        parser.error("需要 root 或 sudo")
    try:
        ident=discovery.external(args.id_server,args.id_port)
        relay=args.relay_server or ident.rsplit(":",1)[0]
        relay=discovery.external(relay,args.relay_port)
        print(f"计划新建官方 hbbs/hbbr；监听 {args.bind}，TCP {args.id_port-1}/{args.id_port}/{args.relay_port}，UDP {args.id_port}；目录 {args.data_dir}",file=sys.stderr)
        if not args.yes:
            if not sys.stdin.isatty() or input("确认部署？[y/N] ").strip().lower()!="y":
                return 1
        import fcntl
        with open("/run/lock/rd-oss-server-install.lock","a") as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            cfg=deploy(args.data_dir,args.bind,args.id_port,args.relay_port,args.name_prefix,ident,relay,args.use_local_image)
        print(json.dumps(cfg,ensure_ascii=False,indent=2))
        print("官方 OSS 已运行；继续执行 sudo bash deploy/install-local.sh 接入控制台。",file=sys.stderr)
        return 0
    except (OSError,ValueError,RuntimeError,KeyError,subprocess.SubprocessError) as exc:
        print(f"部署失败：{exc}",file=sys.stderr)
        return 2

if __name__=="__main__":
    sys.exit(main())
