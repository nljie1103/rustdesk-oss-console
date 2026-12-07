"""Build a self-contained, inspectable command using the vetted local template."""
import base64
import hashlib
from pathlib import Path
import shlex
import tomllib

from .data import profile

def command(client_toml):
    cfg = tomllib.loads(client_toml)["options"]
    args = [cfg["custom-rendezvous-server"], cfg["relay-server"], cfg["key"]]
    profile(*args)
    script = Path(__file__).with_name("static").joinpath("enroll.sh").read_bytes()
    # Embedding avoids hosting an unauthenticated script endpoint or sharing
    # dashboard credentials. The payload is exact versioned project code.
    payload = base64.b64encode(script).decode("ascii")
    digest = hashlib.sha256(script).hexdigest()
    wrapper = """set -euo pipefail; umask 077; t=$(mktemp); trap 'rm -f -- "$t"' EXIT; printf %s "$1" | base64 -d > "$t"; printf '%s  %s\\n' "$2" "$t" | sha256sum -c -; shift 2; if [ "$(id -u)" -eq 0 ]; then bash "$t" "$@"; else sudo bash "$t" "$@"; fi"""
    return "bash -c " + shlex.quote(wrapper) + " -- " + " ".join(map(shlex.quote, [payload, digest, *args]))
