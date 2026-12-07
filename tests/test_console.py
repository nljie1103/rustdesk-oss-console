import base64
import contextlib
import http.client
import socket
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from http.server import HTTPServer
import tomllib

from console import data, protocol, web


class ConsoleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / "peer.sqlite3"
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            db.execute("CREATE TABLE peer(id TEXT, created_at TEXT, info TEXT)")
            db.execute("INSERT INTO peer VALUES(?, ?, ?)", ("<test>", "2026-01-01", '{"ip":"192.0.2.1"}'))
            db.commit()

    def test_read_only(self):
        before = self.db.read_bytes()
        total, rows = data.devices(self.db)
        self.assertEqual(total, 1)
        self.assertEqual(rows[0]["ip"], "192.0.2.1")
        self.assertEqual(self.db.read_bytes(), before)

    def test_online_bitmap_and_bad_response(self):
        msg = protocol.field(24, protocol.field(1, b"\x81\x80"))
        self.assertEqual(protocol.decode_online(msg, 9), [True]+[False]*6+[True, True])
        for bad in (b"", protocol.field(24, protocol.field(1, b"\x00")), b"\xc2"):
            with self.assertRaises(ValueError):
                protocol.decode_online(bad, 9)

    def test_frames(self):
        for n in (1, 63, 64, 16383, 16384):
            a,b = socket.socketpair()
            with a,b:
                packet = protocol.frame(b"x"*n)
                a.sendall(packet)
                self.assertEqual(protocol.response(b, __import__("time").monotonic()+2), b"x"*n)

    def test_profile(self):
        k = base64.b64encode(bytes(32)).decode()
        cfg = tomllib.loads(data.profile("rd.example.com:21116", "rd.example.com:43117", k))
        self.assertEqual(cfg["options"]["relay-server"], "rd.example.com:43117")
        self.assertEqual(cfg["options"]["key"], k)
        with self.assertRaises(ValueError):
            data.profile('evil"\n:21116', "rd.example.com:43117", k)

    def test_http_auth_and_failure_state(self):
        srv = HTTPServer(("127.0.0.1",0), web.handler(self.db,21116,"long-password-123","test config"))
        t = threading.Thread(target=srv.serve_forever, daemon=True); t.start()
        self.addCleanup(srv.server_close)
        self.addCleanup(t.join, 2)
        self.addCleanup(srv.shutdown)
        auth = "Basic "+base64.b64encode(b"admin:long-password-123").decode()
        def fetch(path="/", headers=None):
            conn = http.client.HTTPConnection("127.0.0.1",srv.server_port,timeout=3)
            try:
                conn.request("GET",path,headers=headers or {})
                r=conn.getresponse()
                return r.status,r.read().decode()
            finally:
                conn.close()
        self.assertEqual(fetch()[0],401)
        self.assertEqual(fetch(headers={"Host":"attacker.example","Authorization":auth})[0],403)
        self.assertEqual(fetch("/client.toml")[0],401)
        self.assertEqual(fetch("/client.toml",{"Authorization":auth}),(200,"test config"))
        with patch.object(web,"online",side_effect=TimeoutError):
            status,html=fetch(headers={"Authorization":auth})
        self.assertEqual(status,200)
        self.assertIn("● 未知",html)
        self.assertIn("&lt;test&gt;",html)
        self.assertNotIn("<test>",html)
        with patch.object(web,"online",return_value=[True]):
            self.assertIn("● 在线",fetch(headers={"Authorization":auth})[1])

if __name__=="__main__":
    unittest.main()
