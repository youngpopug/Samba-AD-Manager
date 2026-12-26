"""Incremental, aligned blocks of a Samba tar stream. Never unpack files here."""
import bz2
from contextlib import ExitStack
import hashlib
import struct

BLOCK = 16 * 1024
MAGIC = b"SADM-D1\n"
LIMIT = 8


class Refused(Exception):
    pass


def digest(path):
    if path.is_symlink() or not path.is_file():
        raise Refused("archive_missing")
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def filename(item):
    return item["id"] + (".sadm.bz2" if item.get("base") else ".tar.bz2")


def lineage(items, leaf):
    return chain({i["id"]:i for i in items}, leaf)


def chain(by_id, leaf):
    result = [leaf]
    while result[-1].get("base"):
        parent = by_id.get(result[-1]["base"])
        if not parent or len(result) > LIMIT:
            raise Refused("integrity")
        result.append(parent)
    return list(reversed(result))


def blocks(stream):
    while chunk := stream.read(BLOCK):
        yield chunk


def apply_delta(previous, stream, expected):
    if stream.read(len(MAGIC)) != MAGIC:
        raise Refused("integrity")
    h = hashlib.sha256()
    for header in iter(lambda: stream.read(2), b""):
        if len(header) != 2:
            raise Refused("integrity")
        length, = struct.unpack(">H",header)
        if length > BLOCK:
            raise Refused("integrity")
        old = next(previous, None)
        data = stream.read(length) if length else old
        if not data or (length and len(data) != length):
            raise Refused("integrity")
        h.update(data)
        yield data
    # Shorter tar streams truncate the tail. Still validate the entire parent.
    for _ in previous:
        pass
    if h.hexdigest() != expected:
        raise Refused("integrity")


def replay(root, items, leaf):
    with ExitStack() as stack:
        for i, item in enumerate(lineage(items, leaf)):
            archive = root / filename(item)
            if digest(archive) != item["sha256"]:
                raise Refused("integrity")
            stream = stack.enter_context(bz2.open(archive, "rb"))
            data = blocks(stream) if not i else apply_delta(data, stream, item["tar_digest"])
        yield from data


def write_delta(root, items, parent, full, output):
    before = replay(root, items, parent)
    h = hashlib.sha256()
    with bz2.open(full, "rb") as source, bz2.open(output, "wb") as target:
        target.write(MAGIC)
        for block in blocks(source):
            h.update(block)
            if block == next(before, None):
                target.write(b"\0\0")
            else:
                target.write(struct.pack(">H",len(block)))
                target.write(block)
        for _ in before:
            pass
    return dict(sha256=digest(output), size=output.stat().st_size, tar_digest=h.hexdigest())


def materialize(root, items, item, path):
    with bz2.open(path, "wb") as out:
        for block in replay(root, items, item):
            out.write(block)
