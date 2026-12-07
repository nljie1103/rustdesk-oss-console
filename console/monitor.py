"""Background inventory and presence sampler. No browser or client reporting required."""
import logging
from pathlib import Path
import sqlite3
import threading
import time
from contextlib import closing

from .data import parse_peer
from .protocol import online, MAX_IDS

MAX_DEVICES = 20000
MAX_SCAN_SECONDS = 20
LOG = logging.getLogger(__name__)


def inventory(database, snapshot_max_age=0):
    path = Path(database).resolve(strict=True)
    if snapshot_max_age and time.time() - path.stat().st_mtime > snapshot_max_age:
        raise ValueError("设备数据桥快照已过期")
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True,timeout=2)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        rows=db.execute("SELECT id,created_at,info FROM peer ORDER BY id LIMIT ?",(MAX_DEVICES+1,)).fetchall()
    if len(rows)>MAX_DEVICES:
        raise ValueError("设备数量超过当前监控上限")
    return [parse_peer(*row) for row in rows]


class Monitor:
    def __init__(self, database, state, query_host="127.0.0.1", hbbs_port=21116,
                 nat_port=None, snapshot_max_age=0, interval=15):
        self.database=database
        self.state=state
        self.host=query_host
        self.port=hbbs_port
        self.nat_port=nat_port
        self.snapshot_max_age=snapshot_max_age
        self.interval=interval
        self.stopping=threading.Event()
        self.thread=None

    def scan(self):
        try:
            rows=inventory(self.database,self.snapshot_max_age)
        except (OSError,ValueError,sqlite3.Error):
            self.state.monitor_error("设备数据源不可用或超出监控上限")
            return
        # Publish one complete generation. Unknown is neither offline nor a
        # state transition; unqueried batches must never inherit stale online.
        end=time.monotonic()+MAX_SCAN_SECONDS
        error=""
        for row in rows:
            row["online"]=None
        for i in range(0,len(rows),MAX_IDS):
            if self.stopping.is_set() or time.monotonic()>=end:
                error="本轮在线查询未全部完成"
                break
            batch=rows[i:i+MAX_IDS]
            try:
                result=online([r["id"] for r in batch],host=self.host,port=self.port,nat_port=self.nat_port)
                if len(result)!=len(batch):
                    raise ValueError("incomplete bitmap")
            except (OSError,ValueError):
                error="在线查询失败，未确认设备显示未知"
                break
            for r,value in zip(batch,result):
                r["online"]=value
        # When no devices have registered, still verify the server responds.
        if not rows:
            try:
                online(["000000000"],host=self.host,port=self.port,nat_port=self.nat_port)
            except (OSError,ValueError):
                error="在线查询服务不可用"
        self.state.publish(rows,error)

    def loop(self):
        while not self.stopping.is_set():
            try:
                self.scan()
            except Exception:
                # Do not silently terminate monitoring due to one SQLite or
                # unexpected runtime error. A stale generation is shown unknown.
                LOG.exception("background presence sampling failed")
            self.stopping.wait(self.interval)

    def start(self):
        if self.thread is not None:
            raise RuntimeError("monitor already started")
        self.thread=threading.Thread(target=self.loop,name="rustdesk-presence",daemon=True)
        self.thread.start()

    def stop(self):
        self.stopping.set()
        if self.thread:
            self.thread.join(timeout=30)
