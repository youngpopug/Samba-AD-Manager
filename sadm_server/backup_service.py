"""Root-only catalog and local Samba jobs. Network transfers use a separate sandbox."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import tempfile
import json
import logging
import os
from pathlib import Path, PurePosixPath
import shutil
import socketserver
import subprocess
import tarfile
import threading
import time
from uuid import uuid4

from .backup_rpc import ADDRESS
from . import delta, storage
from .delta import Refused
from .models import BackupChange
try:
    from .schedule import next_local  # Installed with the server package.
except ModuleNotFoundError:
    from sadm_client.schedule import next_local  # Source checkout.

ROOT = Path("/var/lib/sadm-backup")
TOOL = "/usr/bin/samba-tool"


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def next_run(settings, current):
    if not settings["enabled"]:
        return ""
    if settings.get("cron"):
        return next_local(settings["cron"], current).isoformat()
    # Construct each candidate in server local time so DST changes are respected.
    today = current.astimezone().date()
    for delta in range(8):
        day = today + timedelta(days=delta)
        if settings["weekday"] not in (-1, day.weekday()):
            continue
        wall = datetime(day.year, day.month, day.day, settings["hour"], settings["minute"])
        candidate = datetime.fromtimestamp(wall.timestamp(), timezone.utc)
        if candidate > current:
            return candidate.isoformat()
    raise ValueError("Invalid schedule")


def inspect_archive(archive, expected=""):
    digest = delta.digest(archive)
    if expected and digest != expected:
        raise Refused("integrity")
    parts = dict(database=0, sysvol=0, configuration=0, other=0)
    needed = {"private/sam.ldb", "etc/smb.conf", "sysvol.tar.gz", "backup.txt"}
    with tarfile.open(archive, mode="r|bz2") as stream:
        for member in stream:
            path = PurePosixPath(member.name)
            if path.is_absolute() or ".." in path.parts or not (member.isfile() or member.isdir()):
                raise Refused("integrity")
            if not member.isfile():
                continue
            name = str(path)
            if member.size:
                needed.discard(name)
            group = ("sysvol" if name == "sysvol.tar.gz" else "configuration" if name.startswith("etc/")
                     else "database" if name.startswith("private/") else "other")
            parts[group] += member.size
    if needed:
        raise Refused("integrity")
    return dict(sha256=digest, parts=parts, size=archive.stat().st_size, verified=timestamp())


def samba_tool(*args):
    # Samba's output may contain sensitive details. It cannot reach the journal or client.
    subprocess.run([TOOL, "domain", "backup", *args], stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=21600,
                   env={"PATH":"/usr/sbin:/usr/bin:/sbin:/bin", "LANG":"C.UTF-8", "HOME":str(ROOT),
                        "RES_OPTIONS":"attempts:1 timeout:1"})


class Vault:
    def __init__(self, root=ROOT, runner=samba_tool):
        self.root, self.runner = root, runner
        self.lock = threading.Lock()
        self.index = root / "catalog.json"
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.index.exists():
            self.state = json.loads(self.index.read_text())
        else:
            settings = dict(enabled=False, hour=2, minute=0, weekday=-1, keep=7, revision=0, next="")
            self.state = dict(settings=settings, items=[], events=[], job=None)
        self.state.setdefault("locations", {"default":dict(kind="local",path=str(root))})
        self.state.setdefault("active","default")
        if self.state["job"]:
            job = self.state["job"]
            self.event(job["action"], job["id"], "interrupted")
            self.state["job"] = None
            self.save()

    def save(self):
        tmp = self.index.with_suffix(".tmp")
        with tmp.open("w") as stream:
            os.fchmod(stream.fileno(), 0o600)
            json.dump(self.state, stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        tmp.replace(self.index)

    def event(self, action, uid, status):
        events = self.state["events"]
        events.insert(0, dict(action=action, id=uid, outcome=status, when=timestamp()))
        del events[300:]

    def tick(self):
        with self.lock:
            cfg = self.state["settings"]
            current = datetime.now(timezone.utc)
            if (not self.state["job"] and cfg["enabled"] and cfg["next"]
                    and datetime.fromisoformat(cfg["next"]) <= current):
                cfg["next"] = next_run(cfg, current)
                self.start(BackupChange(action="create", description="Плановое копирование"), scheduled=True)

    def listing(self):
        state = deepcopy(self.state)
        locations = state.pop("locations")
        active = state.pop("active")
        state["storage"] = storage.public(locations[active])
        by_id = {i["id"]:i for i in state["items"]}
        parents = {item.get("base") for item in state["items"]}
        for item in state["items"]:
            key = item.pop("location", "default")
            target = locations[key]
            item["storage"] = {k:v for k,v in target.items() if k not in ("secret","credential","user","domain","fingerprint")}
            item["dependent"] = item["id"] in parents
            item["can_extend"] = (key == active and not item["scheduled"] and item["status"] == "ok" and
                                  len(delta.chain(by_id, item)) <= delta.LIMIT)
        try:
            space = shutil.disk_usage(self.root if state["storage"]["kind"] in storage.REMOTE
                                     else storage.directory(state["storage"], self.root))
        except (OSError, Refused):
            space = shutil.disk_usage(self.root)
            state["unavailable"] = True
        return dict(state, free=space.free, total=space.total, zone=time.strftime("%Z"), checked=timestamp())

    def handle(self, payload):
        with self.lock:
            if payload == {"action":"list"}:
                return self.listing()
            cmd = BackupChange.model_validate(payload)
            if self.state["job"]:
                raise Refused("backup_busy")
            if cmd.action in ("storage_check","storage_save"):
                if not cmd.storage:
                    raise Refused("invalid")
                cfg = self.state["settings"]
                saving = cmd.action == "storage_save"
                if saving and cmd.revision != cfg["revision"]:
                    raise Refused("stale")
                key, location = storage.target(cmd.storage, self.state["locations"], self.root)
                result = storage.probe(location, self.root)
                if saving:
                    old = deepcopy(self.state)
                    self.state["locations"][key] = storage.protect(location,self.root)
                    self.state["active"] = key
                    used = {i.get("location","default") for i in self.state["items"]} | {key,"default"}
                    self.state["locations"] = {k:v for k,v in self.state["locations"].items() if k in used}
                    cfg["revision"] += 1
                    self.event(cmd.action, "", "ok")
                    try:
                        self.save()
                    except OSError:
                        storage.discard_unused(self.state["locations"],old["locations"],self.root)
                        self.state = old
                        raise Refused("backup_failed") from None
                    storage.discard_unused(old["locations"], self.state["locations"], self.root)
                return dict(id=cmd.action, **result)
            if cmd.storage is not None:
                raise Refused("invalid")
            if cmd.action in ("schedule", "retention"):
                previous = deepcopy(self.state)
                cfg = self.state["settings"]
                if cmd.revision != cfg["revision"]:
                    raise Refused("stale")
                if cmd.action == "schedule":
                    if None in (cmd.enabled, cmd.hour, cmd.minute, cmd.weekday):
                        raise Refused("invalid")
                    proposed = dict(cfg, enabled=cmd.enabled, hour=cmd.hour, minute=cmd.minute,
                                    weekday=cmd.weekday, cron=cmd.cron)
                    if cmd.keep is not None:
                        proposed["keep"] = cmd.keep
                    try:
                        when = next_run(dict(proposed, enabled=True), datetime.now(timezone.utc))
                    except (ValueError, OverflowError):
                        raise Refused("invalid") from None
                    cfg.update(proposed, next=when if cmd.enabled else "")
                else:
                    if cmd.keep is None:
                        raise Refused("invalid")
                    cfg["keep"] = cmd.keep
                cfg["revision"] += 1
                self.event(cmd.action, "", "ok")
                try:
                    self.save()
                except OSError:
                    self.state = previous
                    raise Refused("backup_failed") from None
                return {"id":cmd.action}
            return self.start(cmd)

    def start(self, cmd, scheduled=False):
        action = cmd.action
        uid = str(uuid4()) if action == "create" else str(cmd.backup)
        item = next((i for i in self.state["items"] if i["id"] == uid), None)
        if action != "create" and not item:
            raise Refused("missing")
        if action in ("restore", "delete") and cmd.confirmation != action.upper() + " " + uid:
            raise Refused("confirm")
        if action == "create" and not cmd.description.isprintable():
            raise Refused("invalid")
        if action == "delete" and any(i.get("base") == uid for i in self.state["items"]):
            raise Refused("dependent")
        if cmd.base:
            item = next((i for i in self.state["items"] if i["id"] == str(cmd.base)), None)
            if action != "create" or not item or item["scheduled"] or item["status"] != "ok":
                raise Refused("bad_base")
            if item.get("location","default") != self.state["active"]:
                raise Refused("bad_base")
            if len(delta.lineage(self.state["items"], item)) > delta.LIMIT:
                raise Refused("bad_base")
        job = dict(action=action, id=uid, started=timestamp(), scheduled=scheduled)
        self.state["job"] = job
        try:
            self.save()
            threading.Thread(target=self.process, args=(job, item, cmd.description), daemon=True).start()
        except (OSError, RuntimeError) as exc:
            self.state["job"] = None
            raise Refused("backup_failed") from exc
        return dict(id=uid, queued=True)

    def remove(self, item):
        cfg = self.state["locations"][item.get("location","default")]
        storage.remove(self.root, storage.resolved(cfg,self.root), delta.filename(item))
        self.state["items"].remove(item)

    def process(self, job, item, description):
        action, uid = job["action"], job["id"]
        archive = self.root / (uid + ".tar.bz2")
        key = self.state["active"] if action == "create" else item.get("location","default")
        location = self.state["locations"][key]
        started = time.monotonic()
        result = "ok"
        changes = {}
        try:
            if action != "delete":
                location = storage.resolved(location,self.root)
            if action == "create":
                work = self.root / ("incoming-" + uid)
                work.mkdir(mode=0o700)
                try:
                    self.runner("offline", "--targetdir=" + str(work))
                    files = list(work.glob("samba-backup-*.tar.bz2"))
                    if len(files) != 1:
                        raise Refused("archive_missing")
                    changes = inspect_archive(files[0])
                    ready = files[0]
                    if item:
                        archive = self.root / (uid + ".sadm.bz2")
                        ready = work / "increment.sadm.bz2"
                        with storage.source_chain(self.root, location, self.state["items"], item) as origin:
                            changes.update(delta.write_delta(origin, self.state["items"], item, files[0], ready),
                                           base=item["id"])
                    ready.chmod(0o600)
                    storage.put(self.root, location, ready, archive.name)
                    changes["location"] = key
                finally:
                    shutil.rmtree(work)
            elif action in ("restore", "verify"):
                with (tempfile.TemporaryDirectory(dir=self.root) as tmp,
                      storage.source_chain(self.root, location, self.state["items"], item) as origin):
                    archive = origin / delta.filename(item)
                    if item.get("base"):
                        archive = Path(tmp) / "samba-backup-rebuilt.tar.bz2"
                        delta.materialize(origin, self.state["items"], item, archive)
                        changes["verified"] = inspect_archive(archive)["verified"]
                    else:
                        changes = inspect_archive(archive, item["sha256"])
                    if action == "restore":
                        # Never activate the isolated tree or change a live smb.conf.
                        path = self.root / ("restore-" + str(uuid4()))
                        path.mkdir(mode=0o700)
                        try:
                            self.runner("restore", "--backup-file=" + str(archive), "--targetdir=" + str(path),
                                        "--newservername=SADM" + uid[:8].upper())
                            if not ((path / "private/sam.ldb").is_file() and (path / "etc/smb.conf").is_file()
                                    and (path / "state/sysvol").is_dir()):
                                raise Refused("restore_failed")
                            path.chmod(0o700)
                            changes.update(recovered=str(path), restored=timestamp())
                        except Exception:
                            shutil.rmtree(path)
                            raise
            elif action == "delete":
                cfg = storage.resolved(location,self.root)
                storage.remove(self.root,cfg,delta.filename(item))
                with self.lock:
                    self.state["items"].remove(item)
            else:
                raise Refused("invalid")
        except Refused as exc:
            result = str(exc)
        except (tarfile.TarError, EOFError):
            result = "integrity"
        except Exception as exc:
            result = "backup_failed"
            logging.error("Samba backup operation %s failed (%s)", action, type(exc).__name__)
        with self.lock:
            try:
                if action == "create" and result == "ok":
                    created = dict(id=uid, created=job["started"], scheduled=job["scheduled"],
                                   duration=round(time.monotonic()-started, 1), status="ok",
                                   description=description, **changes)
                    self.state["items"].insert(0, created)
                    if job["scheduled"]:
                        # Never prune older copies until the new archive is in the persistent catalog.
                        self.save()
                        scheduled = [i for i in self.state["items"] if i["scheduled"] and i["status"] == "ok"
                                     and i.get("location","default") == key]
                        for old in scheduled[self.state["settings"]["keep"]:]:
                            try:
                                self.remove(old)
                                self.event("prune", old["id"], "ok")
                            except (OSError, Refused):
                                self.event("prune", old["id"], "backup_failed")
                if action in ("verify", "restore"):
                    if result == "ok":
                        item.update(status="ok", **changes)
                    elif result in ("archive_missing", "integrity") or action == "verify":
                        item["status"] = "error"
            except OSError:
                result = "backup_failed"
            finally:
                self.event(action, uid, result)
                logging.info("SADM backup %s %s %s", action, uid, result)
                self.state["job"] = None
                previous = self.state["locations"]
                used = {i.get("location","default") for i in self.state["items"]} | {self.state["active"],"default"}
                self.state["locations"] = {k:v for k,v in previous.items() if k in used}
                try:
                    self.save()
                    storage.discard_unused(previous,self.state["locations"],self.root)
                except OSError:
                    logging.error("Cannot persist backup outcome")
                    self.state["events"][0]["outcome"] = "backup_failed"


class Handler(socketserver.StreamRequestHandler):
    timeout = 4

    def handle(self):
        try:
            payload = json.loads(self.rfile.readline(32768))
            result = self.server.vault.handle(payload)
        except Refused as exc:
            result = {"error":str(exc)}
        except (ValueError, TypeError):
            result = {"error":"invalid"}
        except OSError:
            result = {"error":"backup_failed"}
        self.wfile.write(json.dumps(result, ensure_ascii=False).encode() + b"\n")


def main():
    os.umask(0o077)
    logging.basicConfig(level=logging.INFO)
    vault = Vault()
    Path(ADDRESS).unlink(missing_ok=True)
    with socketserver.UnixStreamServer(ADDRESS, Handler) as server:
        server.vault = vault
        os.chmod(ADDRESS, 0o660)
        server.timeout = 3
        while True:
            server.handle_request()
            try:
                vault.tick()
            except Refused:
                logging.error("Unable to persist scheduled backup job")


if __name__ == "__main__":
    main()
