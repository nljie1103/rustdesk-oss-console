"""Export only the public device columns from a live OSS database."""
import argparse
import contextlib
import json
import os
from pathlib import Path
import sqlite3
import stat
import tempfile

def export(source, destination, gid=None):
    destination = Path(destination)
    parent = destination.parent
    info = parent.stat()
    if not stat.S_ISDIR(info.st_mode) or parent.is_symlink() or info.st_uid != os.geteuid() or info.st_mode & 0o022:
        raise ValueError("export directory must be owned by exporter and not writable by other users")
    if destination.is_symlink():
        raise ValueError("refusing symlink destination")
    source = Path(source)
    if source.is_symlink() or not stat.S_ISREG(source.stat().st_mode):
        raise ValueError("source database must be a regular file")
    source = source.resolve(strict=True)
    if source == destination.resolve():
        raise ValueError("source and destination must differ")
    fd, tmp = tempfile.mkstemp(prefix=".peers-",dir=parent)
    os.close(fd)
    try:
        with contextlib.closing(sqlite3.connect(source.as_uri()+"?mode=ro",uri=True,timeout=3)) as src, \
             contextlib.closing(sqlite3.connect(tmp)) as dst, dst:
            src.execute("PRAGMA query_only=ON")
            src.execute("PRAGMA trusted_schema=OFF")
            dst.execute("CREATE TABLE peer(id TEXT PRIMARY KEY, created_at TEXT, info TEXT)")
            import json, ipaddress
            cursor=src.execute("SELECT id,created_at,info FROM peer")
            for ident, created, raw in cursor:
                address=""
                try:
                    obj=json.loads(raw) if raw and len(raw)<=8192 else {}
                    address=str(ipaddress.ip_address(obj.get("ip","")))
                except (ValueError,TypeError,AttributeError):
                    pass
                dst.execute("INSERT INTO peer VALUES(?,?,?)",(str(ident),str(created),json.dumps({"ip":address})))
        if gid is not None:
            os.chown(tmp,-1,gid)
        os.chmod(tmp,0o640 if gid is not None else 0o600)
        os.replace(tmp,destination)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)

def main():
    parser=argparse.ArgumentParser()
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--source")
    source.add_argument("--source-config")
    parser.add_argument("--output",required=True)
    parser.add_argument("--group")
    args=parser.parse_args()
    gid=None
    if args.group:
        import grp
        gid=grp.getgrnam(args.group).gr_gid
    path=args.source
    if args.source_config:
        config=Path(args.source_config)
        st=config.lstat()
        if not stat.S_ISREG(st.st_mode) or st.st_uid!=os.geteuid() or st.st_mode & 0o077:
            parser.error("source config must be a private regular file owned by exporter")
        path=json.loads(config.read_text())["db"]
        if not Path(path).is_absolute() or Path(path).resolve(strict=True)!=Path(path):
            parser.error("database path changed; rerun discovery")
    export(path,args.output,gid)

if __name__=="__main__":
    main()
