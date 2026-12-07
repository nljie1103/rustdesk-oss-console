import base64
import hashlib
import contextlib
import http.client
import re
import shlex
import sqlite3
import subprocess
import tempfile
import threading
import unittest
from http.server import HTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode
from html import unescape

from console import bridge, data, enrollment, web
from console.state import State

KEY=base64.b64encode(bytes(range(32))).decode()
PROFILE=data.profile("rd.example.com:21116","rd.example.com:43117",KEY)

class EnrollmentTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.db=self.root/"upstream.sqlite3"
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            db.execute("CREATE TABLE peer(id TEXT, created_at TEXT, info TEXT, pk BLOB, uuid BLOB)")
            db.execute("INSERT INTO peer VALUES(?,?,?,?,?)",("765432109","2026-01-01",'{"ip":"192.0.2.1","private":"NOEXPORT"}',b"SECRET",b"UUID"))
            db.commit()

    def test_command_exact_template_and_values(self):
        cmd=enrollment.command(PROFILE)
        args=shlex.split(cmd)
        self.assertEqual(base64.b64decode(args[4]),Path("console/static/enroll.sh").read_bytes())
        self.assertEqual(args[5],hashlib.sha256(base64.b64decode(args[4])).hexdigest())
        self.assertIn("rd.example.com:43117",args)
        self.assertIn(KEY,args)
        subprocess.run(["bash","-n"],input=cmd,text=True,check=True)
        subprocess.run(["bash","-n","console/static/enroll.sh"],check=True)
        self.assertNotIn("--password",cmd)
        script=base64.b64decode(args[4]).decode()
        self.assertIn("sha256sum -c",script)
        self.assertIn("rustdesk --option",script)
        self.assertIn("sys.exit(2)",script)
        self.assertNotIn("rustdesk --password",script)

    def test_generated_command_executes_only_verified_payload(self):
        import os
        bindir=self.root/"bin"
        bindir.mkdir()
        sudo=bindir/"sudo"
        sudo.write_text(chr(10).join(['#!/bin/sh', 'exec "$@"', '']))
        sudo.chmod(0o700)
        env=dict(os.environ,PATH=str(bindir)+":"+os.environ["PATH"])
        harmless=('printf "TEST:%s|%s|%s" "$1" "$2" "$3"'+chr(10)).encode()
        with patch.object(Path,"read_bytes",return_value=harmless):
            cmd=enrollment.command(PROFILE)
        result=subprocess.run(["bash","-c",cmd],capture_output=True,text=True,env=env,check=True)
        self.assertIn("TEST:rd.example.com:21116|rd.example.com:43117|"+KEY,result.stdout)
        args=shlex.split(cmd); args[5]="0"*64
        result=subprocess.run(args,capture_output=True,text=True,env=env)
        self.assertNotEqual(result.returncode,0)
        self.assertNotIn("TEST:",result.stdout)

    def test_bridge_minimum_data(self):
        before=self.db.read_bytes()
        out=self.root/"peers.sqlite3"
        bridge.export(self.db,out)
        self.assertEqual(self.db.read_bytes(),before)
        with contextlib.closing(sqlite3.connect(out)) as db:
            self.assertEqual([r[1] for r in db.execute("PRAGMA table_info(peer)")],["id","created_at","info"])
            self.assertEqual(db.execute("SELECT info FROM peer").fetchone()[0],'{"ip": "192.0.2.1"}')
        self.assertNotIn(b"NOEXPORT",out.read_bytes())
        self.assertNotIn(b"SECRET",out.read_bytes())
        with self.assertRaises(ValueError):
            bridge.export(self.db,self.db)

    def test_observation_history(self):
        state=State(self.root/"state.sqlite3")
        rows=[{"id":"765432109","online":True}]
        state.decorate(rows)
        state.decorate(rows)
        self.assertEqual(len(state.history()),1)
        rows[0]["online"]=None
        state.decorate(rows)
        self.assertEqual(len(state.history()),1)
        rows[0]["online"]=False
        state.decorate(rows)
        self.assertEqual([r[1] for r in state.history()],[0,1])
        state.annotate("765432109","Test device","note")
        state.decorate(rows)
        self.assertEqual(rows[0]["name"],"Test device")

    def test_web_copy_metadata_csrf(self):
        state=State(self.root/"state.sqlite3")
        srv=HTTPServer(("127.0.0.1",0),web.handler(self.db,21116,"long-password-123",PROFILE,state))
        t=threading.Thread(target=srv.serve_forever,daemon=True); t.start()
        self.addCleanup(srv.server_close); self.addCleanup(t.join,2); self.addCleanup(srv.shutdown)
        auth="Basic "+base64.b64encode(b"admin:long-password-123").decode()
        def fetch(path="/",method="GET",body=None,authenticated=True):
            headers={"Authorization":auth} if authenticated else {}
            if body is not None: headers["Content-Type"]="application/x-www-form-urlencoded"
            conn=http.client.HTTPConnection("127.0.0.1",srv.server_port,timeout=5)
            try:
                conn.request(method,path,body,headers)
                r=conn.getresponse(); return r.status,r.read().decode()
            finally: conn.close()
        self.assertEqual(fetch("/enroll.sh",authenticated=False)[0],401)
        with patch.object(web,"online",return_value=[True]):
            code,html=fetch()
        self.assertEqual(code,200)
        self.assertIn("复制安装命令",html)
        actual=unescape(re.search(r'<textarea id="install-command"[^>]*>(.*?)</textarea>',html).group(1))
        self.assertEqual(actual,enrollment.command(PROFILE))
        csrf=re.search(r'name="csrf" value="([^"]+)"',html).group(1)
        self.assertEqual(fetch("/metadata","POST",urlencode({"id":"765432109","name":"<script>","note":"test","csrf":"bad"}))[0],403)
        self.assertEqual(fetch("/metadata","POST",urlencode({"id":"765432109","name":"<script>","note":"test","csrf":csrf}))[0],303)
        with patch.object(web,"online",side_effect=TimeoutError):
            code,html=fetch()
        self.assertIn("&lt;script&gt;",html)
        self.assertIn("● 未知",html)

if __name__=="__main__":
    unittest.main()
