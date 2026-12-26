"""Small bounded, read-only probes against controllers from this AD site directory."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import os
import socket
import struct
import subprocess
import time


def now():
    return datetime.now(timezone.utc)


def changed_hours(values, end):
    """Count each object once, in its most recent modification hour in the rolling day."""
    buckets = [0] * 24
    for value in values:
        try:
            changed = datetime.strptime(value[:14], "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        age = int((end - changed).total_seconds() // 3600)
        if 0 <= age < 24:
            buckets[23-age] += 1
    return buckets


def clock_status():
    try:
        result = subprocess.run(["timedatectl", "show", "-p", "NTPSynchronized", "--value"],
                                capture_output=True, timeout=2, text=True, check=True)
        return {"yes": True, "no": False}.get(result.stdout.strip())
    except (OSError, subprocess.SubprocessError):
        return None


def uptime():
    try:
        return int(float(Path("/proc/uptime").read_text().split()[0]))
    except (OSError, ValueError, IndexError):
        return None


def soa_answer(body, question):
    """Check the echoed question and first answer, allowing compressed owner names."""
    if body[:len(question)].lower() != question.lower():
        return False
    pos = len(question)
    while pos < len(body):
        size = body[pos]
        pos += 1
        if not size:
            break
        if size >= 192:
            pos += 1
            break
        if size > 63:
            return False
        pos += size
    if len(body) < pos + 10:
        return False
    kind, cls, _, length = struct.unpack_from("!HHIH", body, pos)
    return kind == 6 and cls == 1 and length >= 22 and len(body) >= pos + 10 + length


def probe(host, port, realm):
    started = time.monotonic()
    try:
        with socket.create_connection((host, port), timeout=1.6) as conn:
            if port == 53:
                # Ask the controller itself for this domain's SOA over TCP.
                name = b"".join(bytes([len(s)]) + s.encode("ascii") for s in realm.split(".")) + b"\0"
                request = os.urandom(2) + struct.pack("!5H", 0x0100, 1, 0, 0, 0) + name + struct.pack("!HH", 6, 1)
                conn.sendall(struct.pack("!H", len(request)) + request)
                with conn.makefile("rb") as stream:
                    header = stream.read(14)
                    if len(header) != 14:
                        return None
                    size, tid, flags, questions, answers, _, _ = struct.unpack("!7H", header)
                    if (size < 12 or tid != int.from_bytes(request[:2], "big") or not flags & 0x8000
                            or flags & 15 or questions != 1 or not answers):
                        return None
                    body = stream.read(size - 12)
                    if len(body) != size - 12 or not soa_answer(body, request[12:]):
                        return None
        return round((time.monotonic() - started) * 1000, 1)
    except (OSError, ValueError, UnicodeError):
        return None
