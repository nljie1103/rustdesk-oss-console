"""Read-only discovery of locally running official OSS Docker services.

No container name, deployment manager, or data path is assumed. Only the
installation process uses the Docker socket. The web service never does.
"""
import argparse
import base64
import configparser
import ipaddress
import json
import os
from pathlib import Path, PurePosixPath
import re
import socket
import stat
import sqlite3
import subprocess
import sys

from .data import endpoint, profile, devices
from .protocol import online

DOCKER = ["docker", "--host", "unix:///var/run/docker.sock"]
IMAGE = re.compile(r"(?:(?:docker\.io|index\.docker\.io)/)?rustdesk/rustdesk-server(?::[^/@]+)?(?:@sha256:[a-f0-9]{64})?$")


def run(*args):
    return subprocess.run(args, check=True, capture_output=True, text=True, timeout=15).stdout


def local_addresses():
    result = {"127.0.0.1"}
    for interface in json.loads(run("ip", "-j", "-4", "addr", "show", "up")):
        for address in interface.get("addr_info", []):
            if address.get("family") == "inet":
                result.add(str(ipaddress.IPv4Address(address["local"])))
    return sorted(result)


def official(obj):
    return bool(IMAGE.fullmatch(obj.get("Config", {}).get("Image", "")))


def role(obj):
    if not official(obj):
        return None
    command = obj.get("Path", "")
    if PurePosixPath(command).name in ("hbbs", "hbbr"):
        return PurePosixPath(command).name
    # Reject arbitrary wrappers instead of interpreting shell code.
    return None


def read_regular(path, limit=16384):
    if path.is_symlink():
        raise ValueError(f"拒绝符号链接：{path.name}")
    if not stat.S_ISREG(path.stat().st_mode):
        raise ValueError(f"不是普通文件：{path.name}")
    with path.open("rb") as stream:
        raw = stream.read(limit+1)
    if len(raw) > limit:
        raise ValueError(f"文件超过限制：{path.name}")
    return raw.decode("utf-8")


def workdir(obj):
    wd = PurePosixPath(obj["Config"].get("WorkingDir") or "/")
    if not wd.is_absolute() or ".." in wd.parts:
        raise ValueError("不支持的容器工作目录")
    choices = []
    for mount in obj.get("Mounts", []):
        if mount.get("Type") not in ("bind", "volume"):
            continue
        dest = PurePosixPath(mount["Destination"])
        if ".." in dest.parts:
            continue
        if wd.is_relative_to(dest):
            choices.append((len(dest.parts), Path(mount["Source"]) / str(wd.relative_to(dest))))
    if not choices:
        raise ValueError("服务端数据未持久挂载；请提供明确的数据库和公钥路径")
    _, directory = max(choices, key=lambda item: item[0])
    if not directory.is_absolute():
        raise ValueError("无效宿主机挂载路径")
    return directory.resolve(strict=True)


def args_value(args, short, long):
    result = None
    for i, arg in enumerate(args):
        if arg in (short, long):
            if i + 1 >= len(args):
                raise ValueError("缺少启动参数值")
            result = args[i+1]
        elif arg.startswith(long+"=") or arg.startswith(short+"="):
            result = arg.split("=",1)[1]
        elif arg.startswith(short) and not arg.startswith("--") and len(arg)>len(short):
            result = arg[len(short):]
    return result


def settings(obj, directory):
    args = obj.get("Args", [])
    if args_value(args, "-c", "--config") is not None:
        raise ValueError("使用自定义配置文件的服务端请使用手动接入")
    values = {}
    for entry in obj["Config"].get("Env", []):
        k, _, v = entry.partition("=")
        k = k.upper().replace("_","-")
        if k in ("PORT","RELAY-SERVERS"):
            if k in values and values[k] != v:
                raise ValueError("端口环境变量存在歧义")
            values[k] = v
    envfile = directory / ".env"
    if envfile.exists() or envfile.is_symlink():
        # Upstream reads a simple INI .env before explicit arguments.
        ini = configparser.ConfigParser(interpolation=None, strict=True)
        try:
            ini.read_string("[root]\n"+read_regular(envfile))
        except configparser.Error:
            # Parser diagnostics can include raw lines with unrelated secrets.
            raise ValueError("无法解析服务端 .env；请使用手动接入") from None
        for k, v in ini["root"].items():
            k = k.upper().replace("_","-")
            if k in ("PORT","RELAY-SERVERS"):
                values[k] = v
    for key, short, long in (("PORT","-p","--port"),("RELAY-SERVERS","-r","--relay-servers")):
        val = args_value(args,short,long)
        if val is not None:
            values[key] = val
    if any(ord(ch)<32 or ord(ch)==127 for ch in values.get("RELAY-SERVERS","")):
        raise ValueError("中继参数含控制字符")
    return values


def port(value):
    if isinstance(value, bool) or not str(value).isascii() or not str(value).isdigit() or not 1 <= int(value) <= 65535:
        raise ValueError("无效端口")
    return int(value)


def mapped(obj, internal, proto, addresses):
    mode = obj.get("HostConfig",{}).get("NetworkMode","")
    if mode == "host":
        # Loopback goes to upstream's text admin console, not OnlineRequest.
        return [(host,internal) for host in addresses if not ipaddress.IPv4Address(host).is_loopback]
    found = set()
    for binding in obj.get("NetworkSettings",{}).get("Ports",{}).get(f"{internal}/{proto}") or []:
        host = binding["HostIp"]
        if host == "0.0.0.0":
            found.add(("127.0.0.1",port(binding["HostPort"])))
        elif host in addresses:
            found.add((host,port(binding["HostPort"])))
    if not found:
        raise ValueError(f"缺少 IPv4 {internal}/{proto} 端口映射")
    return sorted(found)


def get_key(path):
    key = read_regular(Path(path),1024).strip()
    if len(base64.b64decode(key,validate=True)) != 32:
        raise ValueError("公钥格式无效")
    return key


def describe(obj, addresses):
    kind = role(obj)
    if not kind:
        raise ValueError("非支持的官方 hbbs/hbbr 命令")
    directory = workdir(obj)
    key = get_key(directory/"id_ed25519.pub")
    config = settings(obj,directory)
    p = port(config.get("PORT",21116 if kind=="hbbs" else 21117))
    if not 1025 <= p <= (65532 if kind=="hbbs" else 65533):
        raise ValueError("不支持的服务端端口")
    result = {"name":obj["Name"].lstrip("/"),"id":obj["Id"],"role":kind,"key":key,
              "directory":str(directory),"network":obj.get("HostConfig",{}).get("NetworkMode"),
              "published":mapped(obj,p,"tcp",addresses),"internal_port":p}
    if kind == "hbbs":
        db=directory/"db_v2.sqlite3"
        if db.is_symlink() or not stat.S_ISREG(db.stat().st_mode):
            raise ValueError("数据库必须是普通文件")
        devices(db)
        result.update(db=str(db),nat=mapped(obj,p-1,"tcp",addresses),
                      udp=mapped(obj,p,"udp",addresses),relay_hint=config.get("RELAY-SERVERS",""))
    return result


def inventory():
    ids=run(*DOCKER,"ps","-q","--no-trunc").split()
    if not ids:
        return []
    # Per-container calls avoid one disappeared unrelated container breaking all discovery.
    result=[]
    for ident in ids:
        try:
            obj=json.loads(run(*DOCKER,"container","inspect",ident))[0]
        except subprocess.CalledProcessError:
            continue
        if obj.get("State",{}).get("Running") and role(obj):
            result.append(obj)
    return result


def probe(host, nat):
    # A syntactically valid response is necessary even for an empty database.
    # Use a non-mutating query, never register a new ID.
    online(["000000000"],host=host,nat_port=nat)


def tcp_ready(host, p):
    with socket.create_connection((host,p),timeout=2):
        pass


def pair_servers(objects, addresses, hbbs=None, hbbr=None, verify=probe, verify_tcp=tcp_ready):
    servers=[]; problems=[]
    for obj in objects:
        try:
            servers.append(describe(obj,addresses))
        except (ValueError, OSError, KeyError, configparser.Error, sqlite3.Error) as exc:
            problems.append(f"{obj.get('Name','?')}: {exc}")
    def selected(server, selector):
        return selector is None or selector in (server["name"],server["id"])
    candidates=[]
    for b in servers:
        if b["role"]!="hbbs" or not selected(b,hbbs):
            continue
        for r in servers:
            if r["role"]!="hbbr" or not selected(r,hbbr) or b["key"]!=r["key"]:
                continue
            # Compare concrete published ports. Do not use a guessed default
            # when Docker remaps the host port. Require TCP and UDP same ID port.
            for id_host, id_port in b["published"]:
                if (id_host,id_port) not in b["udp"]:
                    continue
                for query_host,nat_port in b["nat"]:
                    if query_host!=id_host or nat_port!=id_port-1:
                        continue
                    for relay_host,relay_port in r["published"]:
                        if relay_port in (id_port,nat_port):
                            continue
                        candidate={"hbbs":b["name"],"hbbr":r["name"],"db":b["db"],
                                   "public_key":b["key"],"query_host":query_host,"nat_port":nat_port,
                                   "id_port":id_port,"relay_port":relay_port,
                                   "relay_hint":b["relay_hint"],"network":b["network"],
                                   "id_bind":id_host,"relay_bind":relay_host}
                        # Host-mode may offer several interfaces. Probe only
                        # after matching the actual ports and public keys.
                        try:
                            verify(query_host,nat_port)
                            verify_tcp(id_host,id_port)
                            verify_tcp(relay_host,relay_port)
                        except (OSError,ValueError):
                            continue
                        # A port with no local reachable TCP listener isn't usable.
                        candidates.append(candidate)
    # Different local IPs of one host-network pair are equivalent when ports
    # match. Distinct host-port configurations or containers remain ambiguous.
    distinct={}
    for candidate in candidates:
        k=tuple(candidate[x] for x in ("hbbs","hbbr","id_port","nat_port","relay_port"))
        distinct.setdefault(k,candidate)
    return list(distinct.values()),problems


def external(value, default_port):
    if ":" not in value:
        value=f"{value}:{default_port}"
    result=endpoint(value)
    host=result.rsplit(":",1)[0]
    try:
        ip=ipaddress.IPv4Address(host)
    except ValueError:
        pass
    else:
        if ip.is_loopback or ip.is_link_local:
            raise ValueError("客户端地址不能是回环或链路本地地址")
    return result


def finalize(candidate, ident, relay):
    cfg=dict(candidate)
    cfg["id_server"]=external(ident,cfg["id_port"])
    cfg["relay_server"]=external(relay,cfg["relay_port"])
    # Client's verification code uses ID port minus one; valid upper range.
    p=port(cfg["id_server"].rsplit(":",1)[1])
    r=port(cfg["relay_server"].rsplit(":",1)[1])
    if not 1025<=p<=65532 or not 1025<=r<=65533:
        raise ValueError("客户端端口超出当前支持范围")
    profile(cfg["id_server"],cfg["relay_server"],cfg["public_key"])
    return cfg


def choose(candidates):
    if not candidates:
        raise ValueError("未发现可验证的官方 OSS 服务端组合；请检查服务或使用手动接入")
    if len(candidates)==1:
        return candidates[0]
    if not sys.stdin.isatty():
        raise ValueError("存在多个服务端组合；请用 --hbbs、--hbbr 明确指定")
    print("发现多套可接入的服务端：",file=sys.stderr)
    for i,c in enumerate(candidates,1):
        print(f"{i}. {c['hbbs']} / {c['hbbr']} · ID {c['id_port']} · Relay {c['relay_port']} · {c['db']}",file=sys.stderr)
    print("选择序号（q 退出）：",end="",file=sys.stderr,flush=True)
    value=input().strip()
    if not value.isdigit() or not 1<=int(value)<=len(candidates):
        raise ValueError("取消或无效选择")
    return candidates[int(value)-1]


def prompt(label, default=""):
    if not sys.stdin.isatty():
        raise ValueError(f"请明确提供{label}")
    print(f"{label}{' ['+default+']' if default else ''}：",end="",file=sys.stderr,flush=True)
    value=input().strip()
    if value.lower()=="q":
        raise ValueError("已取消")
    return value or default


def main():
    parser=argparse.ArgumentParser(description="通用 RustDesk OSS 服务端接入（只读）")
    parser.add_argument("--list",action="store_true",help="仅列出经过在线协议验证的 Docker 组合")
    parser.add_argument("--hbbs")
    parser.add_argument("--hbbr")
    parser.add_argument("--id-server")
    parser.add_argument("--relay-server")
    parser.add_argument("--db")
    parser.add_argument("--public-key-file")
    parser.add_argument("--query-host",default="127.0.0.1")
    parser.add_argument("--nat-port",type=int)
    args=parser.parse_args()
    try:
        addresses=local_addresses()
        manual=any((args.db,args.public_key_file,args.nat_port))
        if manual:
            if not all((args.db,args.public_key_file,args.nat_port,args.id_server,args.relay_server)) or args.list or args.hbbs or args.hbbr:
                raise ValueError("手动接入必须同时提供数据库、公钥文件、NAT 端口、ID 和中继地址")
            if args.query_host not in addresses:
                raise ValueError("查询地址必须是本机 IPv4")
            db=Path(args.db).resolve(strict=True)
            if not stat.S_ISREG(db.stat().st_mode):
                raise ValueError("数据库不是普通文件")
            devices(db)
            key=get_key(Path(args.public_key_file))
            nat=port(args.nat_port)
            if not 1024<=nat<=65531:
                raise ValueError("NAT 端口超出当前支持范围")
            probe(args.query_host,nat)
            candidate={"db":str(db),"public_key":key,"query_host":args.query_host,"nat_port":nat,
                       "id_port":nat+1,"relay_port":21117,"network":"manual"}
        else:
            if args.query_host!="127.0.0.1":
                raise ValueError("--query-host 仅用于手动接入")
            candidates,problems=pair_servers(inventory(),addresses,args.hbbs,args.hbbr)
            for problem in problems:
                print(f"跳过 {problem}",file=sys.stderr)
            if args.list:
                print(json.dumps(candidates,ensure_ascii=False,indent=2))
                return 0 if candidates else 2
            candidate=choose(candidates)
            print(f"识别到 {candidate['hbbs']} / {candidate['hbbr']}；数据库 {candidate['db']}",file=sys.stderr)
            print(f"ID 端口 {candidate['id_port']}，中继端口 {candidate['relay_port']}，NAT {candidate['query_host']}:{candidate['nat_port']}",file=sys.stderr)
        ident=args.id_server or prompt("客户端可访问的 ID 服务器 IP/域名（可含端口）")
        ident=external(ident,candidate["id_port"])
        hint=candidate.get("relay_hint","")
        default=ident.rsplit(":",1)[0]+":"+str(candidate["relay_port"])
        if hint and "," not in hint:
            try:
                default=external(hint,candidate["relay_port"])
            except ValueError:
                pass
        relay=args.relay_server or prompt("客户端可访问的中继服务器 IP/域名（可含端口）",default)
        cfg=finalize(candidate,ident,relay)
        print(json.dumps(cfg,ensure_ascii=False))
        return 0
    except (OSError,ValueError,KeyError,RuntimeError,subprocess.SubprocessError,configparser.Error,sqlite3.Error,EOFError) as exc:
        print(f"服务端接入失败：{exc}",file=sys.stderr)
        return 2


if __name__=="__main__":
    sys.exit(main())
