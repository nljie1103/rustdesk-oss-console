"""Separate operator metadata and bounded observation history, never OSS writes."""
import time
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
            CREATE TABLE IF NOT EXISTS inventory(id TEXT PRIMARY KEY, created TEXT NOT NULL, ip TEXT NOT NULL, online INTEGER);
            CREATE TABLE IF NOT EXISTS monitor_status(singleton INTEGER PRIMARY KEY CHECK(singleton=1), completed REAL NOT NULL, error TEXT NOT NULL, source_ok INTEGER NOT NULL);
            """)
        self.path.chmod(0o600)

    def connect(self):
        return sqlite3.connect(self.path, timeout=3)

    def annotate(self, ident, name, note):
        if not 0 < len(ident) <= 100 or len(name)>100 or len(note)>500:
            raise ValueError("invalid metadata")
        with closing(self.connect()) as db, db:
            db.execute("INSERT INTO metadata VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name,note=excluded.note",(ident,name,note))

    @staticmethod
    def observe(db, rows, stamp):
        for row in rows:
            ident = row["id"]
            state = row["online"]
            old = db.execute("SELECT state,checked FROM observed WHERE id=?", (ident,)).fetchone()
            if state is not None:
                if old is None or old[0] != int(state):
                    db.execute("INSERT INTO history(id,state,checked) VALUES(?,?,?)",(ident,int(state),stamp))
                db.execute("INSERT INTO observed VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET state=excluded.state,checked=excluded.checked",(ident,int(state),stamp))
            row["checked"] = stamp if state is not None else (old[1] if old else "")
        db.execute("DELETE FROM history WHERE seq <= (SELECT coalesce(max(seq),0)-10000 FROM history)")

    def decorate(self, rows):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            for row in rows:
                meta = db.execute("SELECT name,note FROM metadata WHERE id=?", (row["id"],)).fetchone()
                row["name"],row["note"] = meta or ("","")
            self.observe(db,rows,now())

    def publish(self, rows, error=""):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            self.observe(db,rows,now())
            db.execute("DELETE FROM inventory")
            db.executemany("INSERT INTO inventory VALUES(?,?,?,?)",
                           ((r["id"],r["created"],r["ip"],r["online"]) for r in rows))
            db.execute("INSERT INTO monitor_status VALUES(1,?,?,1) ON CONFLICT(singleton) DO UPDATE SET completed=excluded.completed,error=excluded.error,source_ok=1",(time.time(),error))

    def monitor_error(self, message):
        with closing(self.connect()) as db, db:
            db.execute("INSERT INTO monitor_status VALUES(1,0,?,0) ON CONFLICT(singleton) DO UPDATE SET error=excluded.error,source_ok=0",(message,))

    def view(self, page=1, query="", status="all", page_size=100, max_age=60):
        if not 1<=page<=10000 or not 1<=page_size<=20000 or len(query)>200 or status not in ("all","online","offline","unknown"):
            raise ValueError("invalid search")
        with closing(self.connect()) as db:
            db.execute("BEGIN")
            info=db.execute("SELECT completed,error,source_ok FROM monitor_status WHERE singleton=1").fetchone()
            completed,error,source_ok=info or (0,"等待首次后台检查",0)
            age=time.time()-completed
            stale=not source_ok or not -2<=age<=max_age
            if stale and not error:
                error="监控数据已过期，当前状态未知"
            total,up,down=db.execute("SELECT count(*),coalesce(sum(online=1),0),coalesce(sum(online=0),0) FROM inventory").fetchone()
            if stale:
                up=down=0
            counts={"total":total,"online":up,"offline":down,"unknown":total-up-down}
            value="NULL" if stale else "i.online"
            sql=" FROM inventory i LEFT JOIN metadata m ON i.id=m.id LEFT JOIN observed o ON i.id=o.id"
            criteria=[]; params=[]
            if query:
                criteria.append("(instr(lower(i.id),lower(?))>0 OR instr(lower(coalesce(m.name,'')),lower(?))>0 OR instr(lower(coalesce(m.note,'')),lower(?))>0 OR instr(i.ip,?)>0)")
                params.extend([query]*4)
            if status!="all":
                criteria.append(value+{"online":"=1","offline":"=0","unknown":" IS NULL"}[status])
            if criteria:
                sql+=" WHERE "+" AND ".join(criteria)
            filtered=db.execute("SELECT count(*)"+sql,params).fetchone()[0]
            raw=db.execute("SELECT i.id,i.created,i.ip,"+value+",coalesce(m.name,''),coalesce(m.note,''),coalesce(o.checked,'')"+sql+" ORDER BY i.id LIMIT ? OFFSET ?",params+[page_size,(page-1)*page_size]).fetchall()
            rows=[dict(zip(("id","created","ip","online","name","note","checked"),r)) for r in raw]
            for row in rows:
                if row["online"] is not None:
                    row["online"]=bool(row["online"])
        return {"counts":counts,"filtered":filtered,"rows":rows,"error":error,"stale":stale,"completed":datetime.fromtimestamp(completed,timezone.utc).isoformat(timespec="seconds") if completed else ""}

    def contains(self, ident):
        with closing(self.connect()) as db:
            return db.execute("SELECT 1 FROM inventory WHERE id=?",(ident,)).fetchone() is not None

    def history(self):
        with closing(self.connect()) as db:
            return db.execute("SELECT id,state,checked FROM history ORDER BY seq DESC LIMIT 100").fetchall()
