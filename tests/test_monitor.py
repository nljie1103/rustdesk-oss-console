import base64
import csv
import http.client
import io
import json
import os
import sqlite3
import tempfile
import threading
import time
import unittest
from contextlib import closing
from http.server import HTTPServer
from pathlib import Path
from unittest.mock import patch

from console.monitor import Monitor
from console.state import State
from console import web

class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.db=self.root/"peer.sqlite3"
        self.state=State(self.root/"state.sqlite3")
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("CREATE TABLE peer(id TEXT PRIMARY KEY,created_at TEXT,info TEXT)")
            db.executemany("INSERT INTO peer VALUES(?,?,?)",((str(100000000+i),"2026-01-01",'{"ip":"192.0.2.10"}') for i in range(205)))
        self.monitor=Monitor(self.db,self.state)

    def test_full_inventory_and_transitions(self):
        with patch("console.monitor.online",side_effect=lambda ids,**kw:[int(i)%2==0 for i in ids]) as query:
            self.monitor.scan()
        self.assertEqual(query.call_count,3)
        view=self.state.view()
        self.assertEqual(view["counts"],{"total":205,"online":103,"offline":102,"unknown":0})
        self.assertEqual(len(view["rows"]),100)
        self.assertEqual(len(self.state.view(3)["rows"]),5)
        self.state.annotate("100000000","服务器 A","=1+1")
        self.assertEqual(self.state.view(query="服务器 A")["filtered"],1)
        self.assertEqual(self.state.view(status="online")["filtered"],103)
        history=len(self.state.history())
        with patch("console.monitor.online",side_effect=OSError):
            self.monitor.scan()
        view=self.state.view()
        self.assertEqual(view["counts"]["unknown"],205)
        self.assertTrue(view["error"])
        self.assertEqual(len(self.state.history()),history)
        with patch("console.monitor.online",return_value=[True]*100) as query:
            # Partial success cannot mark an unqueried batch as offline.
            query.side_effect=[[True]*100,OSError()]
            self.monitor.scan()
        self.assertEqual(self.state.view()["counts"],{"total":205,"online":100,"offline":0,"unknown":105})

    def test_stale_and_source_error(self):
        with patch("console.monitor.online",side_effect=lambda ids,**kw:[True]*len(ids)):
            self.monitor.scan()
        with patch("console.state.time.time",return_value=time.time()+120):
            self.assertTrue(self.state.view()["stale"])
            self.assertEqual(self.state.view()["counts"]["unknown"],205)
        self.db.unlink()
        self.monitor.scan()
        self.assertTrue(self.state.view()["stale"])
        self.assertEqual(self.state.view()["counts"]["unknown"],205)

    def test_background_without_browser(self):
        self.monitor.interval=.03
        with patch("console.monitor.online",side_effect=lambda ids,**kw:[True]*len(ids)):
            self.monitor.start()
            try:
                until=time.monotonic()+3
                while time.monotonic()<until and self.state.view()["counts"]["online"]!=205:
                    time.sleep(.02)
                self.assertEqual(self.state.view()["counts"]["online"],205)
                with closing(sqlite3.connect(self.db)) as db,db:
                    db.execute("INSERT INTO peer VALUES('999999999','2026-01-02','{}')")
                until=time.monotonic()+3
                while time.monotonic()<until and self.state.view()["counts"]["total"]!=206:
                    time.sleep(.02)
                self.assertEqual(self.state.view()["counts"]["total"],206)
            finally:
                self.monitor.stop()

    def test_web_api_and_csv_auth_and_formula_protection(self):
        with patch("console.monitor.online",side_effect=lambda ids,**kw:[True]*len(ids)):
            self.monitor.scan()
        self.state.annotate("100000000","=1+1","note")
        server=HTTPServer(("127.0.0.1",0),web.handler(self.db,21116,"test-password-123",state=self.state,monitored=True))
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        self.addCleanup(server.server_close); self.addCleanup(thread.join,2);self.addCleanup(server.shutdown)
        auth="Basic "+base64.b64encode(b"admin:test-password-123").decode()
        def request(path,allowed=True):
            conn=http.client.HTTPConnection("127.0.0.1",server.server_port,timeout=3)
            try:
                conn.request("GET",path,headers={"Authorization":auth} if allowed else {})
                result=conn.getresponse()
                return result.status,result.read().decode()
            finally:
                conn.close()
        self.assertEqual(request("/api/devices",False)[0],401)
        self.assertEqual(request("/devices.csv",False)[0],401)
        status,payload=request("/api/devices?status=online&page=3")
        self.assertEqual(status,200)
        obj=json.loads(payload);self.assertEqual(obj["counts"]["total"],205);self.assertEqual(len(obj["rows"]),5)
        self.assertEqual(request("/api/devices?status=bad")[0],400)
        status,payload=request("/devices.csv?q=100000000")
        self.assertEqual(status,200)
        rows=list(csv.reader(io.StringIO(payload.lstrip("\ufeff"))))
        self.assertEqual(len(rows),2);self.assertEqual(rows[1][1],"'=1+1")
        self.assertIn("全部在线",request("/")[1])

if __name__=="__main__":
    unittest.main()
