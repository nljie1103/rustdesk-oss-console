"""Local operator maintenance. Only the console's own files/services are managed."""
import argparse
import base64
import contextlib
import fcntl
import getpass
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

from .data import profile

APP=Path("/opt/rustdesk-oss-console")
ETC=Path("/etc/rustdesk-oss-console")
DATA=Path("/var/lib/rustdesk-oss-console")
WEB="rd-oss-console.service"
TIMER="rd-oss-console-export.timer"
EXPORT="rd-oss-console-export.service"
UNIT=Path("/etc/systemd/system")/WEB


def system(*args,check=True):
    return subprocess.run(["systemctl",*args],check=check,timeout=45)


def active(unit):
    return subprocess.run(["systemctl","is-active","--quiet",unit],timeout=5).returncode==0


def protected(path, directory=False):
    st=path.lstat()
    kind=stat.S_ISDIR if directory else stat.S_ISREG
    if not kind(st.st_mode) or st.st_uid!=0 or st.st_mode & 0o022:
        raise ValueError(f"不是可信的 root 专有路径：{path}")
    return st


def installed():
    for path in (APP,ETC,DATA):
        protected(path,True)
    for path in (ETC/"connection.json",ETC/"password",UNIT,Path("/etc/systemd/system")/TIMER,Path("/etc/systemd/system")/EXPORT):
        protected(path)
    if "WorkingDirectory=/opt/rustdesk-oss-console" not in UNIT.read_text().splitlines():
        raise ValueError("未识别到本控制台安装")


def atomic(path, data, mode, gid=0):
    fd,tmp=tempfile.mkstemp(prefix=".rd-console-",dir=path.parent)
    try:
        with os.fdopen(fd,"wb") as stream:
            os.fchmod(stream.fileno(),mode)
            os.fchown(stream.fileno(),0,gid)
            stream.write(data)
            stream.flush(); os.fsync(stream.fileno())
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)


def web_port(unit=None):
    content=UNIT.read_text() if unit is None else unit
    lines=[s for s in content.splitlines() if s.startswith("ExecStart=")]
    if len(lines)!=1:
        raise ValueError("不支持的控制台服务定义")
    args=shlex.split(lines[0].split("=",1)[1])
    if args[:4]!=["/usr/bin/python3","-m","console.web","--db"]:
        raise ValueError("不是本控制台服务命令")
    p=int(args[args.index("--port")+1])
    if not 1025<=p<=65535:
        raise ValueError("无效控制台端口")
    return p


def verify_web():
    if not active(WEB):
        raise RuntimeError("控制台服务未运行")
    p=web_port()
    pw=(ETC/"password").read_text().rstrip("\n")
    token=base64.b64encode(("admin:"+pw).encode()).decode()
    req=urllib.request.Request(f"http://127.0.0.1:{p}/",headers={"Authorization":"Basic "+token})
    # Ignore proxy environment, and do not forward authentication via redirects.
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self,*args,**kwargs):
            return None
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
    for _ in range(20):
        try:
            with opener.open(req,timeout=2) as response:
                if response.status==200 and b"RustDesk OSS Console" in response.read(1024*1024):
                    return
        except (OSError,urllib.error.URLError):
            pass
        time.sleep(.25)
    raise RuntimeError("控制台网页验证失败")


def pause():
    was=(active(WEB),active(TIMER))
    system("stop",TIMER,WEB)
    system("stop",EXPORT)
    return was


def resume(was,refresh=False):
    if refresh:
        system("start",EXPORT)
    if was[1]:
        system("start",TIMER)
    if was[0]:
        system("start",WEB)
        verify_web()


def backup():
    # Run the SQLite backup as the unprivileged web account, not root.
    dest=DATA/"backups"
    dest.mkdir(mode=0o700,exist_ok=True)
    protected(dest,True)
    target=Path(tempfile.mkdtemp(prefix=datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-"),dir=dest))
    try:
        shutil.copyfile(ETC/"connection.json",target/"connection.json")
        with (target/"state.sqlite3").open("wb") as stream:
            # Inline fixed helper also works when upgrading a v0.3 install
            # that predates console.ops. It runs as the dedicated web user.
            helper="""import contextlib,sqlite3,tempfile,shutil,sys
from pathlib import Path
with tempfile.TemporaryDirectory(prefix='rd-console-backup-') as tmp:
    out=Path(tmp)/'snapshot.sqlite3'
    with contextlib.closing(sqlite3.connect('file:/var/lib/rustdesk-oss-console/state/state.sqlite3?mode=ro',uri=True,timeout=5)) as src, contextlib.closing(sqlite3.connect(out)) as dst:
        src.execute('PRAGMA trusted_schema=OFF')
        src.backup(dst)
    with out.open('rb') as stream:
        shutil.copyfileobj(stream,sys.stdout.buffer)
"""
            subprocess.run(["runuser","-u","rdconsole","--","/usr/bin/python3","-c",helper],cwd=APP,stdout=stream,check=True,timeout=60)
        if (APP/"VERSION").is_file():
            shutil.copyfile(APP/"VERSION",target/"VERSION")
        for file in target.iterdir():
            file.chmod(0o600)
        return target
    except BaseException:
        shutil.rmtree(target)
        raise


def password():
    old=(ETC/"password").read_bytes()
    gid=protected(ETC/"password").st_gid
    new=getpass.getpass("新控制台密码（12–256 字符）：")
    confirm=getpass.getpass("再次输入：")
    if new!=confirm or not 12<=len(new)<=256 or any(c in new for c in "\r\n"):
        raise ValueError("密码不符合要求或两次输入不一致")
    running=active(WEB)
    atomic(ETC/"password",(new+"\n").encode(),0o640,gid)
    if running:
        try:
            system("restart",WEB);verify_web()
        except BaseException:
            atomic(ETC/"password",old,0o640,gid)
            system("restart",WEB,check=False)
            raise


def reconnect(args):
    result=subprocess.run([sys.executable,"-m","console.discovery",*args],stdout=subprocess.PIPE,text=True,check=True,cwd=APP,timeout=180)
    cfg=json.loads(result.stdout)
    old_cfg=(ETC/"connection.json").read_bytes()
    if cfg["public_key"]!=json.loads(old_cfg)["public_key"]:
        raise ValueError("新服务端公钥不同，拒绝混合两套设备的名称及历史；请独立备份并重新安装")
    profile(cfg["id_server"],cfg["relay_server"],cfg["public_key"])
    old_unit=UNIT.read_text()
    port=web_port(old_unit)
    # Values originate from the validated discovery result. No shell expansion.
    command=(f"ExecStart=/usr/bin/python3 -m console.web --db {DATA}/bridge/peers.sqlite3 "
             f"--state {DATA}/state/state.sqlite3 --snapshot-max-age 60 --query-host {cfg['query_host']} "
             f"--nat-port {cfg['nat_port']} --port {port} --id-server {cfg['id_server']} "
             f"--relay-server {cfg['relay_server']} --public-key {cfg['public_key']} --password-file {ETC}/password")
    new_unit=re.sub(r"^ExecStart=.*$",lambda m:command,old_unit,flags=re.M)
    was=pause()
    try:
        atomic(ETC/"connection.json",(json.dumps(cfg,ensure_ascii=False)+"\n").encode(),0o600)
        atomic(UNIT,new_unit.encode(),0o644)
        system("daemon-reload")
        resume(was,refresh=True)
    except BaseException:
        system("stop",TIMER,WEB,check=False)
        system("stop",EXPORT,check=False)
        atomic(ETC/"connection.json",old_cfg,0o600)
        atomic(UNIT,old_unit.encode(),0o644)
        system("daemon-reload")
        resume(was,refresh=True)
        raise


def upgrade():
    source=Path(__file__).resolve().parent.parent
    if source==APP or not (source/"VERSION").is_file():
        raise ValueError("请从可信的新版本源码目录执行升级")
    new_version=(source/"VERSION").read_text().strip()
    old_version=(APP/"VERSION").read_text().strip() if (APP/"VERSION").is_file() else "0.3.0"
    def version(s):
        if not re.fullmatch(r"\d+\.\d+\.\d+",s):
            raise ValueError("无效版本")
        return tuple(map(int,s.split(".")))
    if version(new_version)<=version(old_version):
        raise ValueError("只允许升级到更高版本")
    stage=Path(tempfile.mkdtemp(prefix=".rd-console-upgrade-",dir=APP.parent))
    saved=stage.with_name(stage.name+"-old")
    moved=False
    try:
        stage.chmod(0o755)
        (stage/"console/static").mkdir(parents=True,mode=0o755)
        (stage/"console").chmod(0o755)
        for folder in ("console","console/static"):
            files=(source/folder).glob("*.py") if folder=="console" else (source/folder).iterdir()
            for file in files:
                if file.is_file() and not file.is_symlink():
                    dest=stage/folder/file.name
                    shutil.copyfile(file,dest);dest.chmod(0o644)
        shutil.copyfile(source/"VERSION",stage/"VERSION");(stage/"VERSION").chmod(0o644)
        subprocess.run([sys.executable,"-m","compileall","-q",str(stage/"console")],check=True,timeout=15)
        # Save a coherent backup before a schema migration.
        was=pause()
        try:
            target=backup()
            APP.rename(saved);moved=True
            stage.rename(APP)
            resume(was,refresh=True)
        except BaseException:
            system("stop",TIMER,WEB,check=False)
            system("stop",EXPORT,check=False)
            if moved:
                if APP.exists():shutil.rmtree(APP)
                saved.rename(APP);moved=False
                # New versions may have migrated the state database.
                with (target/"state.sqlite3").open("rb") as stream:
                    subprocess.run(["runuser","-u","rdconsole","--","/usr/bin/python3","-c",
                                    "import os,sys,tempfile,shutil; from pathlib import Path; "
                                    "p=Path('/var/lib/rustdesk-oss-console/state/state.sqlite3'); "
                                    "fd,t=tempfile.mkstemp(dir=p.parent); "
                                    "f=os.fdopen(fd,'wb'); shutil.copyfileobj(sys.stdin.buffer,f); f.close(); "
                                    "os.replace(t,p); [Path(str(p)+x).unlink(missing_ok=True) for x in ('-wal','-shm','-journal')]"],
                                   stdin=stream,check=True,timeout=30)
            resume(was,refresh=True)
            raise
        shutil.rmtree(saved)
        print(f"已升级 {old_version} → {new_version}；数据备份：{target}")
    finally:
        if stage.exists():shutil.rmtree(stage)


def main():
    parser=argparse.ArgumentParser(description="RustDesk OSS Console 本地运维")
    parser.add_argument("action",choices=["status","logs","start","stop","restart","backup","password","reconnect","upgrade"])
    parser.add_argument("options",nargs=argparse.REMAINDER)
    args=parser.parse_args()
    try:
        if os.geteuid()!=0:
            raise ValueError("需要 root 或 sudo")
        if args.action!="reconnect" and args.options:
            raise ValueError("此操作不接受额外参数")
        installed()
        with open("/run/lock/rd-oss-console-install.lock","a") as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            if args.action=="status":
                for unit in (WEB,TIMER,EXPORT):
                    print(f"{unit}: {'active' if active(unit) else 'inactive'}")
                print("网页：http://127.0.0.1:"+str(web_port()))
            elif args.action=="logs":
                subprocess.run(["journalctl","--no-pager","-n","100","-u",WEB,"-u",EXPORT],check=True,timeout=15)
            elif args.action=="start":
                system("start",EXPORT);system("start",TIMER,WEB);verify_web()
            elif args.action=="stop":
                pause()
            elif args.action=="restart":
                was=pause();resume((True,True),refresh=True)
            elif args.action=="backup":
                print(backup())
            elif args.action=="password":
                password()
            elif args.action=="reconnect":
                reconnect(args.options)
            elif args.action=="upgrade":
                upgrade()
        return 0
    except (OSError,ValueError,RuntimeError,KeyError,subprocess.SubprocessError,sqlite3.Error,EOFError) as exc:
        print(f"控制台运维失败：{exc}",file=sys.stderr)
        return 2

if __name__=="__main__":
    sys.exit(main())
