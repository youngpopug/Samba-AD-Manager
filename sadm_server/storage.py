"""Backup locations. The local catalog is authoritative even when a target is offline."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import socket
import stat
import tempfile
from uuid import uuid4

from . import delta
from .delta import Refused

SOCKET = "/run/sadm-transfer.sock"
REMOTE = {"smb", "nas", "sftp", "s3"}
FIELDS = {
    "local": {"path"}, "external": {"path"},
    "smb": {"host", "share", "domain", "user", "path"},
    "nas": {"host", "share", "domain", "user", "path"},
    "sftp": {"host", "port", "fingerprint", "user", "path"},
    "s3": {"host", "port", "bucket", "region", "user", "path"},
}


def public(cfg):
    return {k:v for k,v in cfg.items() if k not in ("secret","credential")}


def resolved(cfg, root):
    if "credential" not in cfg:
        return cfg
    ref = cfg["credential"]
    if not re.fullmatch(r"[a-f0-9]{32}",ref):
        raise Refused("storage_credentials")
    try:
        secret = (root / "credentials" / ref).read_text(encoding="utf-8")
    except OSError:
        raise Refused("storage_credentials") from None
    return dict(public(cfg),secret=secret)


def protect(cfg, root):
    """The catalog contains a reference only. New credentials precede the atomic catalog replace."""
    if not cfg.get("secret"):
        return cfg
    folder = root / "credentials"
    folder.mkdir(mode=0o700, exist_ok=True)
    ref = uuid4().hex
    with os.fdopen(os.open(folder/ref,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),"w",encoding="utf-8") as f:
        f.write(cfg["secret"])
        f.flush()
        os.fsync(f.fileno())
    return dict(public(cfg), credential=ref)


def discard_unused(old, new, root):
    used = {c.get("credential") for c in new.values()}
    for cfg in old.values():
        ref = cfg.get("credential")
        if ref and ref not in used and re.fullmatch(r"[a-f0-9]{32}",ref):
            try:
                (root/"credentials"/ref).unlink(missing_ok=True)
            except OSError:
                import logging
                logging.warning("Could not remove a retired storage credential")


def target(model, saved, root):
    kind = model.kind
    cfg = model.model_dump(exclude={"secret"})
    for key in list(cfg):
        if key != "kind" and key not in FIELDS[kind]:
            if cfg.pop(key):
                raise Refused("invalid")
    if any(isinstance(v, str) and (v.strip() != v or (v and not v.isprintable())) for v in cfg.values()):
        raise Refused("invalid")
    path = model.path
    if "\\" in path or ".." in path.split("/") or "//" in path or "." in path.split("/"):
        raise Refused("invalid")
    if kind in {"local", "external", "sftp"}:
        if not path.startswith("/"):
            raise Refused("invalid")
        cfg["path"] = str(PurePosixPath(path))
    elif path.startswith("/"):
        raise Refused("invalid")
    else:
        cfg["path"] = path.rstrip("/")
    if kind not in REMOTE:
        if model.secret:
            raise Refused("invalid")
        if kind == "local" and Path(cfg["path"]) == root:
            return "default", cfg
    else:
        if not model.user or not all(re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", part)
                                     for part in model.host.split(".")):
            raise Refused("invalid")
        cfg["host"] = model.host.lower()
        if kind in ("smb","nas"):
            if (not model.share or re.search(r'[\\/:*?"<>|;]',model.share + path)
                    or model.share in (".","..") or any(c in model.user + model.domain for c in "/\\")):
                raise Refused("invalid")
        if kind == "sftp":
            if not re.fullmatch(r"SHA256:[A-Za-z0-9+/]{43}",model.fingerprint):
                raise Refused("storage_pin")
            cfg["port"] = model.port or 22
        if kind == "s3":
            if not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]",model.bucket) or not re.fullmatch(
                    r"[a-z0-9-]+",model.region):
                raise Refused("invalid")
            cfg["port"] = model.port or 443
    key = hashlib.sha256(json.dumps(cfg,sort_keys=True).encode()).hexdigest()
    if kind in REMOTE:
        # Never forward an existing secret to a changed address, account or host key.
        secret = model.secret.get_secret_value() if model.secret else resolved(saved.get(key,{}),root).get("secret")
        if not secret or not secret.isprintable():
            raise Refused("storage_credentials")
        cfg["secret"] = secret
    return key, cfg


def directory(cfg, root):
    """Only existing, private folders. Never fall back to the underlying disk on unmount."""
    path = Path(cfg["path"])
    if path == root and cfg["kind"] == "local":
        return path
    if not any(path.is_relative_to(base) and path != base for base in
               (Path("/srv"), Path("/var/backups"), Path("/mnt"), Path("/media"), root)):
        raise Refused("storage_path")
    mounted = False
    try:
        for folder in [*reversed(path.parents), path]:
            meta = folder.lstat()
            if not stat.S_ISDIR(meta.st_mode) or meta.st_uid != 0 or meta.st_mode & 0o022:
                raise Refused("storage_path")
            if folder not in (Path("/"),Path("/var"),Path("/var/lib")) and folder.is_mount():
                mounted = True
        if stat.S_IMODE(meta.st_mode) != 0o700:
            raise Refused("storage_path")
        if cfg["kind"] == "external" and not mounted:
            raise Refused("storage_mount")
    except OSError:
        raise Refused("storage_path") from None
    return path


def remote(cfg, action, name, file=None, limit=0):
    """Only an already-open file descriptor is shared with the unprivileged network process."""
    request = json.dumps(dict(config=cfg, action=action, name=name, limit=limit)).encode() + b"\n"
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            conn.settimeout(19 if action == "probe" else 21600)
            conn.connect(SOCKET)
            sent = socket.send_fds(conn, [request], [file.fileno()] if file else [])
            conn.sendall(request[sent:])
            with conn.makefile("rb") as stream:
                status = stream.readline(100).strip()
    except OSError:
        raise Refused("storage_offline") from None
    if status != b"ok":
        if status in (b"storage_pin", b"storage_dependency", b"storage_write", b"integrity", b"storage_cleanup"):
            raise Refused(status.decode())
        raise Refused("storage_offline")


def probe(cfg, root):
    if cfg["kind"] in REMOTE:
        remote(cfg, "probe", "sadm-probe-"+uuid4().hex)
        return {"writable": True}
    folder = directory(cfg, root)
    try:
        value = os.urandom(48)
        with tempfile.NamedTemporaryFile(dir=folder, prefix=".sadm-check-") as tmp:
            tmp.write(value)
            tmp.flush()
            os.fsync(tmp.fileno())
            if Path(tmp.name).read_bytes() != value:
                raise Refused("storage_write")
        space = shutil.disk_usage(folder)
        return dict(writable=True, free=space.free, total=space.total)
    except OSError:
        raise Refused("storage_write") from None


def put(root, cfg, source, name):
    if cfg["kind"] in REMOTE:
        with source.open("rb") as f:
            remote(cfg, "put", name, f, source.stat().st_size)
        return
    folder = directory(cfg, root)
    dest = folder / name
    if dest.exists() or dest.is_symlink():
        raise Refused("storage_write")
    if folder == root:
        source.rename(dest)
        return
    try:
        with tempfile.NamedTemporaryFile(dir=folder, delete=False, prefix=".incoming-") as tmp:
            stage = Path(tmp.name)
            with source.open("rb") as f:
                shutil.copyfileobj(f, tmp, 1024*1024)
            tmp.flush()
            os.fsync(tmp.fileno())
        if delta.digest(stage) != delta.digest(source):
            raise Refused("integrity")
        stage.rename(dest)
    finally:
        if "stage" in locals():
            stage.unlink(missing_ok=True)


def remove(root, cfg, name):
    if cfg["kind"] in REMOTE:
        remote(cfg, "delete", name)
    else:
        (directory(cfg, root) / name).unlink(missing_ok=True)


@contextmanager
def source_chain(root, cfg, items, item):
    if cfg["kind"] not in REMOTE:
        yield directory(cfg, root)
        return
    with tempfile.TemporaryDirectory(dir=root) as work:
        for part in delta.lineage(items,item):
            name = delta.filename(part)
            with (Path(work) / name).open("xb") as out:
                remote(cfg, "get", name, out, part["size"])
        yield Path(work)

