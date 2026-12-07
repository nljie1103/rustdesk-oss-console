import base64
import contextlib
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from console import discovery

KEY=base64.b64encode(bytes(range(32))).decode()
ADDR=["127.0.0.1","192.0.2.20"]

class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)/"custom data"
        self.root.mkdir()
        (self.root/"id_ed25519.pub").write_text(KEY)
        with contextlib.closing(sqlite3.connect(self.root/"db_v2.sqlite3")) as db:
            db.execute("CREATE TABLE peer(id TEXT,created_at TEXT,info TEXT)")
            db.commit()

    def obj(self, role, name, data=None, mode="bridge", args=None, env=None, hp=None):
        p=21116 if role=="hbbs" else 21117
        hp=hp or (34116 if role=="hbbs" else 44317)
        maps={f"{p}/tcp":[{"HostIp":"0.0.0.0","HostPort":str(hp)}]}
        if role=="hbbs":
            maps[f"{p}/udp"]=[{"HostIp":"0.0.0.0","HostPort":str(hp)}]
            maps[f"{p-1}/tcp"]=[{"HostIp":"0.0.0.0","HostPort":str(hp-1)}]
        return {"Name":"/"+name,"Id":name+"-id","Path":"/usr/bin/"+role,"Args":args or [],
                "Config":{"Image":"rustdesk/rustdesk-server:latest","WorkingDir":"/root","Env":env or []},
                "Mounts":[{"Type":"volume","Source":str(data or self.root),"Destination":"/root"}],
                "HostConfig":{"NetworkMode":mode},"NetworkSettings":{"Ports":maps},
                "State":{"Running":True}}

    def pairs(self, objs, **kw):
        return discovery.pair_servers(objs,ADDR,verify=lambda *a: None,verify_tcp=lambda *a: None,**kw)[0]

    def test_arbitrary_names_and_remapped_ports(self):
        b=self.obj("hbbs","anything",args=["-r","rd.example.com:44317"])
        r=self.obj("hbbr","random-relay")
        found=self.pairs([b,r])
        self.assertEqual(len(found),1)
        c=found[0]
        self.assertEqual((c["id_port"],c["nat_port"],c["relay_port"]),(34116,34115,44317))
        self.assertEqual(c["db"],str(self.root/"db_v2.sqlite3"))
        self.assertEqual(c["public_key"],KEY)
        self.assertEqual(c["relay_hint"],"rd.example.com:44317")
        self.assertEqual(discovery.finalize(c,"rd.example.com","relay.example.com")["relay_server"],"relay.example.com:44317")

    def test_ambiguous_multiple_pairs_require_selection(self):
        b=self.obj("hbbs","server-a")
        r1=self.obj("hbbr","relay-a")
        r2=self.obj("hbbr","relay-b",hp=44318)
        found=self.pairs([b,r1,r2])
        self.assertEqual(len(found),2)
        with patch.object(discovery.sys.stdin,"isatty",return_value=False):
            with self.assertRaises(ValueError):
                discovery.choose(found)
        self.assertEqual(self.pairs([b,r1,r2],hbbr="relay-b")[0]["relay_port"],44318)

    def test_missing_udp_or_wrong_key_not_adopted(self):
        b=self.obj("hbbs","server")
        r=self.obj("hbbr","relay")
        del b["NetworkSettings"]["Ports"]["21116/udp"]
        self.assertEqual(self.pairs([b,r]),[])
        b=self.obj("hbbs","server")
        other=Path(self.tmp.name)/"other";other.mkdir()
        (other/"id_ed25519.pub").write_text(base64.b64encode(bytes(32)).decode())
        r=self.obj("hbbr","relay",data=other)
        self.assertEqual(self.pairs([b,r]),[])

    def test_host_network_and_config(self):
        b=self.obj("hbbs","h",mode="host",args=["--port=32116"],env=["PORT=31116"])
        r=self.obj("hbbr","r",mode="host",args=["-p","42117"])
        c=self.pairs([b,r])[0]
        self.assertEqual((c["query_host"],c["nat_port"],c["relay_port"]),("192.0.2.20",32115,42117))
        b["Args"]=["-c","custom.ini"]
        self.assertEqual(self.pairs([b,r]),[])

    def test_reject_foreign_images_and_nonlocal_query(self):
        b=self.obj("hbbs","server")
        b["Config"]["Image"]="other/rustdesk-server:latest"
        self.assertIsNone(discovery.role(b))
        with self.assertRaises(ValueError):
            discovery.external("127.0.0.1",21116)
        with self.assertRaises(ValueError):
            discovery.external("bad;command",21116)

    def test_bind_workdir_and_dotenv(self):
        sub=self.root/"service";sub.mkdir()
        (sub/".env").write_text("PORT=32116\nRELAY_SERVERS=rd.example.com:42117\n")
        b=self.obj("hbbs","server")
        b["Mounts"][0]["Type"]="bind"
        b["Mounts"][0]["Destination"]="/data"
        b["Config"]["WorkingDir"]="/data/service"
        self.assertEqual(discovery.workdir(b),sub)
        self.assertEqual(discovery.settings(b,sub)["PORT"],"32116")

if __name__=="__main__":
    unittest.main()
