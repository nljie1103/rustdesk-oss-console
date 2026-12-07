"""Separate operator metadata and bounded observation history, never OSS writes."""
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

class State:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.path.is_symlink():
            raise ValueError("state symlink")
        with closing(self.connect()) as db, db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS metadata(id TEXT PRIMARY KEY, name TEXT NOT NULL, note TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS observed(id TEXT PRIMARY KEY, state INTEGER NOT NULL, checked TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS history(seq INTEGER PRIMARY KEY, id TEXT NOT NULL, state INTEGER NOT NULL, checked TEXT NOT NULL);
            """)
        self.path.chmod(0o600)

    def connect(self):
        return sqlite3.connect(self.path, timeout=3)

    def annotate(self, ident, name, note):
        if not 0 < len(ident) <= 100 or len(name)>100 or len(note)>500:
            raise ValueError("invalid metadata")
        with closing(self.connect()) as db, db:
            db.execute("INSERT INTO metadata VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name,note=excluded.note",(ident,name,note))

    def decorate(self, rows):
        stamp = now()
        with closing(self.connect()) as db, db:
            for row in rows:
                ident = row["id"]
                meta = db.execute("SELECT name,note FROM metadata WHERE id=?", (ident,)).fetchone()
                row["name"],row["note"] = meta or ("","")
                state = row["online"]
                old = db.execute("SELECT state,checked FROM observed WHERE id=?", (ident,)).fetchone()
                if state is not None:
                    if old is None or old[0] != int(state):
                        db.execute("INSERT INTO history(id,state,checked) VALUES(?,?,?)",(ident,int(state),stamp))
                    db.execute("INSERT INTO observed VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET state=excluded.state,checked=excluded.checked",(ident,int(state),stamp))
                row["checked"] = stamp if state is not None else (old[1] if old else "")
            db.execute("DELETE FROM history WHERE seq <= (SELECT coalesce(max(seq),0)-10000 FROM history)")

    def history(self):
        with closing(self.connect()) as db:
            return db.execute("SELECT id,state,checked FROM history ORDER BY seq DESC LIMIT 100").fetchall()
