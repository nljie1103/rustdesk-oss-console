"""Restore only console-owned metadata and historical observations, as rdconsole."""
import contextlib
from datetime import datetime
import os
from pathlib import Path
import sqlite3
import sys
import tempfile

from .state import State

MAX_BYTES=64*1024*1024
MAX_META=20000
MAX_HISTORY=10000


def read_backup(source):
    with contextlib.closing(sqlite3.connect(Path(source).resolve().as_uri()+"?mode=ro",uri=True,timeout=3)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        if db.execute("PRAGMA quick_check").fetchall()!=[("ok",)]:
            raise ValueError("备份数据库完整性检查失败")
        for name in ("metadata","history"):
            if db.execute("SELECT type FROM sqlite_master WHERE name=?",(name,)).fetchone()!=("table",):
                raise ValueError("备份结构不兼容")
        meta=db.execute("SELECT id,name,note FROM metadata LIMIT ?",(MAX_META+1,)).fetchall()
        history=db.execute("SELECT id,state,checked FROM history ORDER BY seq DESC LIMIT ?",(MAX_HISTORY+1,)).fetchall()
        if len(meta)>MAX_META or len(history)>MAX_HISTORY:
            raise ValueError("备份超出恢复上限")
        def valid_id(value):
            return isinstance(value,str) and 0<len(value)<=100
        for ident,name,note in meta:
            if not valid_id(ident) or not isinstance(name,str) or not isinstance(note,str) or len(name)>100 or len(note)>500:
                raise ValueError("备份备注字段无效")
        for ident,state,checked in history:
            if not valid_id(ident) or type(state)!=int or state not in (0,1) or not isinstance(checked,str) or len(checked)>40:
                raise ValueError("备份历史字段无效")
            stamp=datetime.fromisoformat(checked)
            if stamp.tzinfo is None:
                raise ValueError("备份历史缺少时区")
        return meta,list(reversed(history))


def restore(source,destination):
    meta,history=read_backup(source)
    state=State(destination)
    with contextlib.closing(state.connect()) as db,db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN IMMEDIATE")
        for table in ("metadata","history","observed","inventory","monitor_status"):
            db.execute("DELETE FROM "+table)
        db.executemany("INSERT INTO metadata VALUES(?,?,?)",meta)
        db.executemany("INSERT INTO history(id,state,checked) VALUES(?,?,?)",history)
        # Reconstruct only the last historical state, not live inventory.
        for ident,value,checked in history:
            db.execute("INSERT INTO observed VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET state=excluded.state,checked=excluded.checked",(ident,value,checked))
    state.monitor_error("数据恢复完成，等待重新检查")
    return len(meta),len(history)


def main():
    if os.geteuid()==0:
        raise ValueError("恢复必须以非 root 控制台账号运行")
    with tempfile.TemporaryDirectory(prefix="rd-console-restore-") as temp:
        source=Path(temp)/"input.sqlite3"
        with source.open("wb") as stream:
            remaining=MAX_BYTES
            while True:
                data=sys.stdin.buffer.read(min(65536,remaining+1))
                if not data:break
                remaining-=len(data)
                if remaining<0:raise ValueError("备份文件过大")
                stream.write(data)
        counts=restore(source,Path("/var/lib/rustdesk-oss-console/state/state.sqlite3"))
        print(f"恢复 {counts[0]} 条设备备注、{counts[1]} 条状态历史；实时状态重新检测。")

if __name__=="__main__":
    main()
