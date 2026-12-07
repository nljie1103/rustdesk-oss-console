"""Read only explicitly selected OSS database columns; never inspect private keys."""
import base64
import ipaddress
import json
from pathlib import Path
import re
import sqlite3
from contextlib import closing

PAGE_SIZE = 100


def devices(path, page=1):
    if not 1 <= page <= 10000:
        raise ValueError("invalid page")
    # SQLite mode=ro, not immutable: live WAL changes must remain visible.
    uri = Path(path).resolve(strict=True).as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=2)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        total = db.execute("SELECT count(*) FROM peer").fetchone()[0]
        rows = db.execute("SELECT id, created_at, info FROM peer ORDER BY id LIMIT ? OFFSET ?",
                          (PAGE_SIZE, (page-1)*PAGE_SIZE)).fetchall()
    result = []
    for ident, created, raw in rows:
        address = ""
        try:
            # This is the persisted registration address, not a live connection.
            obj = json.loads(raw) if len(raw) <= 8192 else {}
            address = str(ipaddress.ip_address(obj.get("ip", "")))
        except (ValueError, TypeError, AttributeError):
            pass
        result.append({"id": str(ident), "created": str(created), "ip": address})
    return total, result


def endpoint(value):
    # Explicit IPv4 or DNS name with explicit port; no shell interpolation.
    host, sep, port = value.rpartition(":")
    if not sep or not port.isascii() or not port.isdigit() or not 1 <= int(port) <= 65535:
        raise ValueError("address must include a valid port")
    try:
        ip = ipaddress.IPv4Address(host)
    except ValueError:
        if not re.fullmatch(r"(?=.{1,253}$)(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", host):
            raise ValueError("invalid endpoint")
    else:
        if ip.is_unspecified or ip.is_multicast:
            raise ValueError("invalid endpoint")
    return value


def profile(ident, relay, key):
    ident, relay = endpoint(ident), endpoint(relay)
    if len(base64.b64decode(key, validate=True)) != 32:
        raise ValueError("invalid server public key")
    return (f'rendezvous_server = "{ident}"\n\n[options]\n'
            f'custom-rendezvous-server = "{ident}"\nrelay-server = "{relay}"\nkey = "{key}"\n')
