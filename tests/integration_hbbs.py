"""Optional integration test with isolated official Docker hbbs; never use real device IDs."""
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time
import uuid

from console import data, protocol


def run():
    name = "rd-console-test-" + uuid.uuid4().hex[:10]
    port = 33116
    with tempfile.TemporaryDirectory(prefix="rd-console-") as tmp:
        d = Path(tmp)
        try:
            subprocess.run(["docker", "run", "-d", "--name", name, "--pull", "never",
                            "-p", f"127.0.0.1:{port-1}:{port-1}/tcp",
                            "-p", f"127.0.0.1:{port}:{port}/tcp",
                            "-p", f"127.0.0.1:{port}:{port}/udp",
                            "--mount", f"type=bind,src={d},dst=/root", "--workdir", "/root",
                            "rustdesk/rustdesk-server:latest", "hbbs", "-p", str(port), "-k", "_"], check=True)
            ident = "765432109"
            deadline = time.monotonic()+15
            while time.monotonic() < deadline:
                try:
                    assert protocol.online([ident],port=port) == [False]
                    break
                except (OSError,ValueError):
                    time.sleep(.25)
            else:
                raise RuntimeError("hbbs failed to answer")
            with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as s:
                s.settimeout(3)
                target = ("127.0.0.1",port)
                pk = protocol.field(1,ident.encode())+protocol.field(2,os.urandom(16))+protocol.field(3,os.urandom(32))
                s.sendto(protocol.field(15,pk),target)
                s.recvfrom(4096)
                s.sendto(protocol.field(6,protocol.field(1,ident.encode())),target)
                s.recvfrom(4096)
                deadline = time.monotonic()+5
                while time.monotonic() < deadline:
                    total,rows = data.devices(d/"db_v2.sqlite3")
                    if total and protocol.online(["111222333",ident,"111222334"],port=port) == [False,True,False]:
                        assert any(r["id"] == ident for r in rows)
                        # Exercise the exact client-side online-verification code
                        # against the real server, not a fake HTTP callback.
                        source=Path("console/static/enroll.sh").read_text()
                        code=source.split("<<'PY'\n",1)[1].split("\nPY\n",1)[0]
                        result=subprocess.run(["python3","-c",code,f"127.0.0.1:{port}",ident],capture_output=True,text=True,timeout=10,check=True)
                        assert "服务器已报告该设备在线" in result.stdout
                        break
                    time.sleep(.2)
                else:
                    raise AssertionError("peer not registered")
            subprocess.run(["docker","restart",name],check=True,stdout=subprocess.DEVNULL)
            deadline = time.monotonic()+15
            while time.monotonic() < deadline:
                try:
                    assert data.devices(d/"db_v2.sqlite3")[0] >= 1
                    assert protocol.online([ident],port=port) == [False]
                    print("PASS real hbbs registration, database, mixed online states and restart")
                    break
                except (OSError,ValueError):
                    time.sleep(.25)
            else:
                raise AssertionError("restart failed")
        finally:
            subprocess.run(["docker","rm","-f",name],check=False)


if __name__ == "__main__":
    run()
