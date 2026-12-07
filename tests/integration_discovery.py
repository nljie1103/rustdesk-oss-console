"""Exercise generic discovery against isolated official Docker/Compose servers."""
import json
from pathlib import Path
import subprocess
import tempfile
import time
import uuid
import os
import socket
from console import protocol

from console import discovery, bridge

def docker(*args):
    return subprocess.run(["docker",*args],check=True,capture_output=True,text=True,timeout=25).stdout

def wait_pair(b,r,timeout=20):
    end=time.monotonic()+timeout
    while time.monotonic()<end:
        objs=[json.loads(docker("inspect",n))[0] for n in (b,r)]
        found,problems=discovery.pair_servers(objs,discovery.local_addresses())
        if found:
            assert len(found)==1
            return found[0]
        time.sleep(.4)
    raise AssertionError(f"no usable pair: {problems}")

def run():
    prefix="rd-generic-"+uuid.uuid4().hex[:8]
    image="rustdesk/rustdesk-server:latest"
    with tempfile.TemporaryDirectory(prefix=prefix+"-") as tmp:
        root=Path(tmp)
        # Custom names and arbitrary bind directory with a space.
        directory=root/"arbitrary persistent data"; directory.mkdir()
        b,r=prefix+"-one",prefix+"-two"
        try:
            docker("run","-d","--name",b,"--pull","never","-p","127.0.0.1:34115:21115/tcp","-p","127.0.0.1:34116:21116/tcp","-p","127.0.0.1:34116:21116/udp","--mount",f"type=bind,src={directory},dst=/root",image,"hbbs","-k","_")
            # Let hbbs create its key pair before hbbr starts.
            for _ in range(40):
                if (directory/"id_ed25519.pub").exists(): break
                time.sleep(.25)
            docker("run","-d","--name",r,"--pull","never","-p","127.0.0.1:44317:21117/tcp","--mount",f"type=bind,src={directory},dst=/root",image,"hbbr","-k","_")
            c=wait_pair(b,r)
            assert (c["id_port"],c["nat_port"],c["relay_port"])==(34116,34115,44317)
            assert c["db"]==str(directory/"db_v2.sqlite3")
            assert c["public_key"]==(directory/"id_ed25519.pub").read_text().strip()
            out=root/"snapshot.sqlite3"; bridge.export(c["db"],out)
            assert out.exists()
            # Exercise actual CLI selection; no HDM path or container name.
            result=subprocess.run(["python3","-m","console.discovery","--hbbs",b,"--hbbr",r,"--id-server","rd.example.com","--relay-server","rd.example.com"],check=True,capture_output=True,text=True)
            cfg=json.loads(result.stdout)
            assert cfg["id_server"]=="rd.example.com:34116"
            assert cfg["relay_server"]=="rd.example.com:44317"
            print("PASS Docker arbitrary names, bind path with spaces, port remap, live key, read-only export and CLI",flush=True)
            # Optional test of the full host installation. Never touch a
            # pre-existing console installation; only clean up a successful
            # install owned by this test.
            if os.environ.get("RD_TEST_SYSTEMD")=="1":
                paths=[Path(p) for p in ("/opt/rustdesk-oss-console","/var/lib/rustdesk-oss-console","/etc/rustdesk-oss-console","/etc/systemd/system/rd-oss-console.service","/etc/systemd/system/rd-oss-console-export.service","/etc/systemd/system/rd-oss-console-export.timer")]
                assert all(not p.exists() and not p.is_symlink() for p in paths)
                import pwd,grp
                try: pwd.getpwnam("rdconsole")
                except KeyError: pass
                else: raise AssertionError("existing rdconsole user")
                try: grp.getgrnam("rdconsole")
                except KeyError: pass
                else: raise AssertionError("existing rdconsole group")
                import urllib.request,base64,shutil
                with socket.socket() as listener:
                    listener.bind(("127.0.0.1",0)); web_port=listener.getsockname()[1]
                installed=False
                try:
                    subprocess.run(["bash","deploy/install-local.sh","--port",str(web_port),"--hbbs",b,"--hbbr",r,"--id-server","rd.example.com","--relay-server","rd.example.com"],input="integration-only-password-123\n",text=True,check=True,timeout=35,cwd=os.environ.get("RD_TEST_FROM") or None)
                    installed=True
                    auth=base64.b64encode(b"admin:integration-only-password-123").decode()
                    req=urllib.request.Request(f"http://127.0.0.1:{web_port}/",headers={"Authorization":"Basic "+auth})
                    for _ in range(30):
                        try:
                            with urllib.request.urlopen(req,timeout=2) as response:
                                page=response.read().decode()
                            break
                        except OSError:
                            time.sleep(.25)
                    else: raise AssertionError("web service not ready")
                    assert "复制安装命令" in page
                    assert "rd.example.com:34116" in page and "rd.example.com:44317" in page
                    if os.environ.get("RD_TEST_FROM"):
                        # Legacy version is installed from a separate trusted
                        # checkout. Verify metadata and credentials survive.
                        import sqlite3
                        from contextlib import closing
                        with closing(sqlite3.connect("/var/lib/rustdesk-oss-console/state/state.sqlite3")) as db,db:
                            db.execute("INSERT INTO metadata VALUES('876543210','preserved','upgrade test')")
                        result=subprocess.run(["python3","-m","console.ops","upgrade"],check=True,capture_output=True,text=True,timeout=90)
                        assert "已升级" in result.stdout
                        assert Path("/opt/rustdesk-oss-console/VERSION").read_text().strip()=="0.4.0"
                        with closing(sqlite3.connect("/var/lib/rustdesk-oss-console/state/state.sqlite3")) as db:
                            assert db.execute("SELECT name FROM metadata WHERE id='876543210'").fetchone()==("preserved",)
                        print("PASS v0.3.0 → v0.4.0 in-place upgrade and metadata preservation",flush=True)
                    saved=json.loads(Path("/etc/rustdesk-oss-console/connection.json").read_text())
                    assert saved["db"]==c["db"]
                    ident="876543210"
                    with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:
                        sock.settimeout(3)
                        target=("127.0.0.1",34116)
                        pk=protocol.field(1,ident.encode())+protocol.field(2,os.urandom(16))+protocol.field(3,os.urandom(32))
                        sock.sendto(protocol.field(15,pk),target); sock.recvfrom(4096)
                        sock.sendto(protocol.field(6,protocol.field(1,ident.encode())),target); sock.recvfrom(4096)
                    for _ in range(20):
                        if protocol.online([ident],nat_port=34115)==[True]:
                            break
                        time.sleep(.25)
                    else: raise AssertionError("test device did not register")
                    subprocess.run(["systemctl","start","rd-oss-console-export.service"],check=True)
                    # No browser request triggers the monitor. Inspect the
                    # background state DB before fetching the page.
                    import sqlite3
                    from contextlib import closing
                    deadline=time.monotonic()+30
                    while time.monotonic()<deadline:
                        with closing(sqlite3.connect("/var/lib/rustdesk-oss-console/state/state.sqlite3")) as state_db:
                            row=state_db.execute("SELECT online FROM inventory WHERE id=?",(ident,)).fetchone()
                        if row==(1,):
                            break
                        # Keep isolated synthetic device heartbeat alive.
                        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:
                            sock.settimeout(2)
                            sock.sendto(protocol.field(6,protocol.field(1,ident.encode())),("127.0.0.1",34116))
                            sock.recvfrom(4096)
                        time.sleep(.5)
                    else: raise AssertionError("unattended monitor did not discover device")
                    with urllib.request.urlopen(req,timeout=5) as response:
                        page=response.read().decode()
                    assert ident in page and "● 在线" in page
                    subprocess.run(["systemctl","restart","rd-oss-console.service"],check=True)
                    for _ in range(20):
                        try:
                            with urllib.request.urlopen(req,timeout=2) as response:
                                page=response.read().decode()
                            if ident in page: break
                        except OSError: pass
                        time.sleep(.25)
                    else: raise AssertionError("device not shown after web restart")

                    assert subprocess.run(["runuser","-u","rdconsole","--","test","-r",str(directory/"id_ed25519")]).returncode!=0
                    def ops(*args,stdin=None):
                        return subprocess.run(["python3","-m","console.ops",*args],input=stdin,text=True,capture_output=True,check=True,timeout=35).stdout
                    assert "active" in ops("status")
                    target=Path(ops("backup").strip())
                    assert (target/"connection.json").exists() and (target/"state.sqlite3").exists()
                    assert not (target/"password").exists()
                    with closing(sqlite3.connect(target/"state.sqlite3")) as db:
                        assert db.execute("SELECT count(*) FROM inventory").fetchone()[0]>=1
                    ops("reconnect","--hbbs",b,"--hbbr",r,"--id-server","next.example.com:34116","--relay-server","next.example.com:44317")
                    with urllib.request.urlopen(req,timeout=5) as response:
                        page=response.read().decode()
                    assert "next.example.com:34116" in page
                    ops("password",stdin="new-integration-pass-123\nnew-integration-pass-123\n")
                    try:
                        urllib.request.urlopen(req,timeout=3)
                    except urllib.error.HTTPError as e:
                        assert e.code==401
                    else: raise AssertionError("old password accepted")
                    token=base64.b64encode(b"admin:new-integration-pass-123").decode()
                    req=urllib.request.Request(f"http://127.0.0.1:{web_port}/",headers={"Authorization":"Basic "+token})
                    ops("stop")
                    assert subprocess.run(["systemctl","is-active","--quiet","rd-oss-console.service"]).returncode!=0
                    ops("start")
                    with urllib.request.urlopen(req,timeout=5) as response:
                        assert response.status==200
                    print("PASS console backup, same-key reconnect, password reset, stop/start",flush=True)

                    print("PASS systemd install, generic connection config, authenticated web, new device online, restart, non-root private key isolation",flush=True)
                finally:
                    if installed:
                        subprocess.run(["systemctl","disable","--now","rd-oss-console.service","rd-oss-console-export.timer"],check=False)
                        subprocess.run(["systemctl","stop","rd-oss-console-export.service"],check=False)
                        for p in paths:
                            if p.is_dir(): shutil.rmtree(p)
                            else: p.unlink(missing_ok=True)
                        subprocess.run(["systemctl","daemon-reload"],check=False)
                        subprocess.run(["userdel","rdconsole"],check=False)
                        subprocess.run(["groupdel","rdconsole"],check=False,capture_output=True)
        finally:
            for n in (r,b):
                subprocess.run(["docker","rm","-f",n],capture_output=True)
        # Compose generated names and Docker named volume, no manual paths.
        compose=root/"compose.yaml"
        project=prefix+"-compose"
        compose.write_text(f"""services:
  rendezvous:
    image: {image}
    command: ["hbbs", "-k", "_"]
    ports: ["127.0.0.1:35115:21115/tcp", "127.0.0.1:35116:21116/tcp", "127.0.0.1:35116:21116/udp"]
    volumes: ["persistent:/root"]
  traffic:
    image: {image}
    command: ["hbbr", "-k", "_"]
    ports: ["127.0.0.1:45317:21117/tcp"]
    volumes: ["persistent:/root"]
volumes:
  persistent:
""")
        args=("compose","-p",project,"-f",str(compose))
        try:
            docker(*args,"up","-d","--pull","never","rendezvous")
            bid=docker(*args,"ps","-q","rendezvous").strip()
            for _ in range(40):
                obj=json.loads(docker("inspect",bid))[0]
                folder=discovery.workdir(obj)
                if (folder/"id_ed25519.pub").exists(): break
                time.sleep(.25)
            docker(*args,"up","-d","--pull","never","traffic")
            rid=docker(*args,"ps","-q","traffic").strip()
            c=wait_pair(bid,rid)
            assert c["id_port"]==35116 and c["relay_port"]==45317
            assert Path(c["db"]).parent==folder
            print("PASS real Docker Compose generated names and named-volume data discovery",flush=True)
        finally:
            docker(*args,"down","-v")
        # Host network: online request uses non-loopback host address.
        d=root/"host-network";d.mkdir()
        b,r=prefix+"-host-a",prefix+"-host-b"
        try:
            docker("run","-d","--name",b,"--pull","never","--network","host","--mount",f"type=bind,src={d},dst=/root",image,"hbbs","-p","36116","-k","_")
            for _ in range(40):
                if (d/"id_ed25519.pub").exists(): break
                time.sleep(.25)
            docker("run","-d","--name",r,"--pull","never","--network","host","--mount",f"type=bind,src={d},dst=/root",image,"hbbr","-p","46317","-k","_")
            c=wait_pair(b,r)
            assert c["id_port"]==36116 and c["relay_port"]==46317 and c["query_host"]!="127.0.0.1"
            result=subprocess.run(["python3","-m","console.discovery","--db",c["db"],"--public-key-file",str(d/"id_ed25519.pub"),"--query-host",c["query_host"],"--nat-port",str(c["nat_port"]),"--id-server","rd.example.com:36116","--relay-server","rd.example.com:46317"],check=True,capture_output=True,text=True)
            manual=json.loads(result.stdout)
            assert manual["network"]=="manual" and manual["db"]==c["db"] and manual["public_key"]==c["public_key"]
            print("PASS host network, custom listener ports, non-loopback query and explicit generic manual mode",flush=True)
        finally:
            for n in (r,b):
                subprocess.run(["docker","rm","-f",n],capture_output=True)

if __name__=="__main__":
    run()
