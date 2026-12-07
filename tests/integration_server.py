"""Install a new official OSS pair in isolation on a machine without existing RustDesk."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import uuid

from console import discovery, server

def main():
    prefix="rd-fresh-test-"+uuid.uuid4().hex[:8]
    with tempfile.TemporaryDirectory(prefix=prefix+"-") as tmp:
        directory=Path(tmp)/"server"
        result=server.deploy(directory,"127.0.0.1",37116,47317,prefix,"rd.example.com","rd.example.com",use_local=True)
        try:
            assert result["id_server"]=="rd.example.com:37116"
            assert result["relay_server"]=="rd.example.com:47317"
            assert result["public_key"]==discovery.get_key(directory/"id_ed25519.pub")
            assert result["db"]==str(directory/"db_v2.sqlite3")
            assert directory.stat().st_mode & 0o777==0o700
            objects=json.loads(server.docker("inspect",prefix+"-hbbs",prefix+"-hbbr"))
            assert all(x["State"]["Running"] and x["HostConfig"]["CapDrop"]==["ALL"] for x in objects)
            assert all(not x["HostConfig"]["Privileged"] for x in objects)
            assert set(objects[0]["NetworkSettings"]["Ports"])=={"37115/tcp","37116/tcp","37116/udp"}
            assert set(objects[1]["NetworkSettings"]["Ports"])=={"47317/tcp"}
            try:
                server.deploy(Path(tmp)/"other","127.0.0.1",38116,48317,prefix+"-other","rd.example.com","rd.example.com",use_local=True)
            except ValueError as e:
                assert "已存在" in str(e) or "进程" in str(e)
            else:raise AssertionError("duplicate server accepted")
            assert not (Path(tmp)/"other").exists()
            print("PASS new official OSS pinned image deployment, verified ports/key and duplicate-install refusal")
        finally:
            for role in ("hbbr","hbbs"):
                subprocess.run(["docker","rm","-f",prefix+"-"+role],check=True,stdout=subprocess.DEVNULL)

if __name__=="__main__":
    main()
