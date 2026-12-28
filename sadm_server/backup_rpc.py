"""Metadata-only interface to the separate, local Samba backup service."""
import json
import socket

ADDRESS = "/run/sadm-backup/control.sock"


def run(d, cmd):
    from .directory import Problem
    data = {"action":"list"} if cmd["op"] == "inspect" else {
        k:v for k,v in cmd.items() if k not in ("op", "kind", "id")}
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            conn.settimeout(24 if data["action"].startswith("storage_") else 8)
            conn.connect(ADDRESS)
            conn.sendall(json.dumps(data).encode() + b"\n")
            with conn.makefile("rb") as stream:
                result = json.loads(stream.readline(8 * 1024 * 1024))
    except (OSError, ValueError):
        raise Problem("vault_offline") from None
    if "error" in result:
        raise Problem(result["error"])
    return result
