import base64
import contextlib
import http.client
import tempfile
import threading
import unittest
from http.server import HTTPServer
from pathlib import Path
from console import proxy, recovery, web
from console.state import State

class RecoveryProxyTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)

    def test_restore_metadata_and_history_only(self):
        source=State(self.root/"backup.sqlite3")
        source.annotate("123456789","old name","note")
        source.publish([dict(id="123456789",created="today",ip="",online=True)])
        dest=State(self.root/"dest.sqlite3")
        dest.annotate("other","new","not in backup")
        dest.publish([dict(id="other",created="today",ip="",online=True)])
        self.assertEqual(recovery.restore(source.path,dest.path),(1,1))
        self.assertEqual(dest.view()["counts"]["total"],0)
        self.assertTrue(dest.view()["stale"])
        with contextlib.closing(dest.connect()) as db:
            self.assertEqual(db.execute("SELECT * FROM metadata").fetchall(),[("123456789","old name","note")])
        self.assertEqual(len(dest.history()),1)

    def test_invalid_backup_does_not_change_metadata(self):
        source=State(self.root/"backup.sqlite3")
        with contextlib.closing(source.connect()) as db,db:
            db.execute("INSERT INTO history(id,state,checked) VALUES('old',1,'bad timestamp')")
        dest=State(self.root/"dest.sqlite3")
        dest.annotate("keep","unchanged","")
        with self.assertRaises(ValueError):
            recovery.restore(source.path,dest.path)
        with contextlib.closing(dest.connect()) as db:
            self.assertEqual(db.execute("SELECT name FROM metadata").fetchone(),("unchanged",))

    def test_proxy_config(self):
        self.assertEqual(proxy.hostname("Rd.Example.COM"),"rd.example.com")
        with self.assertRaises(ValueError):
            proxy.hostname("https://rd.example.com")
        conf=proxy.nginx("rd.example.com",8080)
        self.assertIn("listen 443 ssl",conf)
        self.assertIn("proxy_pass http://127.0.0.1:8080",conf)
        self.assertIn("limit_req",conf)

    def test_proxy_host_and_authentication(self):
        state=State(self.root/"state.sqlite3")
        server=HTTPServer(("127.0.0.1",0),web.handler("unused",21116,"test-password-123",state=state,monitored=True,proxy_host="rd.example.com"))
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        self.addCleanup(server.server_close);self.addCleanup(thread.join,2);self.addCleanup(server.shutdown)
        auth="Basic "+base64.b64encode(b"admin:test-password-123").decode()
        def request(host,scheme=None,authenticated=True):
            headers={"Host":host}
            if authenticated:headers["Authorization"]=auth
            if scheme:headers["X-Forwarded-Proto"]=scheme
            c=http.client.HTTPConnection("127.0.0.1",server.server_port,timeout=3)
            try:
                c.request("GET","/api/devices",headers=headers)
                r=c.getresponse();r.read();return r.status
            finally:c.close()
        self.assertEqual(request("rd.example.com","https"),200)
        self.assertEqual(request("rd.example.com","https",False),401)
        self.assertEqual(request("rd.example.com","http"),403)
        self.assertEqual(request("rd.example.com"),403)
        self.assertEqual(request("other.example.com","https"),403)
        self.assertEqual(request(f"127.0.0.1:{server.server_port}"),200)
if __name__=="__main__":
    unittest.main()
