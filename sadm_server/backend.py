"""One private LDAP process per authenticated session, never a shared service identity."""
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
import threading

from .samba_auth import Domain, Denied, InvalidCredentials


class BackendUnavailable(Exception):
    pass


class DirectoryError(Exception):
    def __init__(self, code):
        self.code = code


class Worker:
    def __init__(self):
        # Isolated Python deliberately ignores PYTHONPATH. Import only our installed package.
        self.lock = threading.Lock()
        try:
            self.proc = subprocess.Popen(
                [sys.executable, "-IBu", "-c",
                 "import sys; sys.path.insert(0,sys.argv[1]); from sadm_server.worker import run; run()",
                 str(Path(__file__).resolve().parent.parent)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                env={**os.environ, "KRB5CCNAME": "MEMORY:sadm"},
            )
        except OSError:
            raise BackendUnavailable from None

    def close(self):
        with self.lock:
            self._stop()

    def _stop(self):
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait()
        self.proc.stdin.close()
        self.proc.stdout.close()

    def call(self, cmd, timeout=30):
        with self.lock:
            if self.proc.poll() is not None:
                raise DirectoryError("expired")
            watchdog = threading.Timer(timeout, self.proc.kill)
            watchdog.daemon = True
            watchdog.start()
            try:
                self.proc.stdin.write(json.dumps(cmd).encode() + b"\n")
                self.proc.stdin.flush()
                msg = json.loads(self.proc.stdout.readline(32 * 1024 * 1024))
            except (OSError, ValueError):
                self._stop()
                logging.warning("Samba worker failed or timed out")
                raise BackendUnavailable from None
            finally:
                watchdog.cancel()
            if "error" in msg:
                code = msg["error"]
                if code == "credentials":
                    raise InvalidCredentials
                if code == "denied":
                    raise Denied
                if code == "backend":
                    raise BackendUnavailable
                raise DirectoryError(code)
            return msg["data"]


class SambaBackend:
    def __init__(self):
        worker = Worker()
        try:
            self.domain = Domain(**worker.call(None, 12))
        finally:
            worker.close()

    def login(self, username, password):
        worker = Worker()
        try:
            identity = worker.call(dict(domain=self.domain.realm, username=username, password=password), 12)
            worker.username = identity["username"]
            worker.samba_version = identity.get("samba_version", self.domain.samba_version)
            return worker
        except Exception:
            worker.close()
            raise
