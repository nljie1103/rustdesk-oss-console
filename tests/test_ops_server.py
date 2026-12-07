import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from console import ops, server

class ServerOpsTests(unittest.TestCase):
    def test_port_collision_and_range(self):
        for p,r in ((21116,21116),(21116,21115),(0,21117),(65533,21117)):
            with self.assertRaises(ValueError):server.validate_ports(p,r)
        server.validate_ports(33116,44117)

    def test_existing_docker_even_stopped_refused(self):
        obj='[{"Config":{"Image":"rustdesk/rustdesk-server:latest"},"State":{"Running":false}}]'
        with patch.object(server,"docker",side_effect=["old-id",obj]):
            with self.assertRaises(ValueError):server.no_existing()

    def test_console_unit_port(self):
        unit="ExecStart=/usr/bin/python3 -m console.web --db /tmp/peer --port 8088 --password-file /tmp/password\n"
        self.assertEqual(ops.web_port(unit),8088)
        for bad in ("ExecStart=/bin/bash -c test",unit+unit,unit.replace("8088","0")):
            with self.assertRaises(ValueError):ops.web_port(bad)

if __name__=="__main__":
    unittest.main()
