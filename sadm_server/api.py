from collections import Counter, deque
from dataclasses import asdict
from html import escape
from contextlib import asynccontextmanager
from uuid import UUID
import json
import logging
import secrets
from threading import BoundedSemaphore, Lock, Timer
import time
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from . import audit
from .backend import BackendUnavailable, DirectoryError
from .models import (Kind, Create, Edit, Action, fields, Section, Policy, DnsChange,
                     ControllerChange, ReplicationChange, RoleChange, SecurityChange, BackupChange)
from .samba_auth import Denied, InvalidCredentials

TTL = 1800


class Login(BaseModel):
    model_config = ConfigDict(extra="forbid")
    domain: str = Field(min_length=1, max_length=255)
    username: str = Field(min_length=1, max_length=256, description="sAMAccountName")
    password: SecretStr = Field(min_length=1, max_length=512)


class ServerInfo(BaseModel):
    service: str = "SADM"
    api: int = 1
    realm: str
    controller: str


class Identity(BaseModel):
    realm: str
    netbios: str
    controller: str
    samba_version: str
    username: str


class Session(Identity):
    access_token: str
    token_type: str = "bearer"
    expires_in: int


class Access:
    def __init__(self, clock):
        self.clock = clock
        self.lock = Lock()
        self.slots = BoundedSemaphore(4)
        self.tokens = {}
        self.attempts = deque()

    def throttle(self, source):
        with self.lock:
            now = self.clock()
            while self.attempts and self.attempts[0][0] <= now - 60:
                self.attempts.popleft()
            if len(self.attempts) >= 60 or Counter(ip for _, ip in self.attempts)[source] >= 8:
                raise HTTPException(429, "too_many_requests", headers={"Retry-After": "60"})
            self.attempts.append((now, source))

    def issue(self, user, worker):
        with self.lock:
            if len(self.tokens) < 24:
                token = secrets.token_urlsafe(32)
                timer = Timer(TTL, self.revoke, args=(token,))
                timer.daemon = True
                self.tokens[token] = (self.clock() + TTL, user, worker, timer)
                timer.start()
                return token
        worker.close()
        raise HTTPException(429, "busy")

    def revoke(self, token):
        with self.lock:
            entry = self.tokens.pop(token, None)
        if entry:
            entry[3].cancel()
            entry[2].close()

    def current(self, auth: Annotated[HTTPAuthorizationCredentials | None, Depends(HTTPBearer(auto_error=False))]):
        token = auth.credentials if auth else ""
        with self.lock:
            entry = self.tokens.get(token)
            if entry and entry[0] > self.clock():
                return token, entry[1], entry[2]
        self.revoke(token)
        raise HTTPException(401, "session_expired", headers={"WWW-Authenticate": "Bearer"})


def create_app(backend, clock=time.monotonic):
    access = Access(clock)

    @asynccontextmanager
    async def lifespan(app):
        yield
        for token in list(access.tokens):
            access.revoke(token)

    app = FastAPI(title="Samba AD Manager", version="0.5.1", docs_url=None, redoc_url=None,
                  lifespan=lifespan)
    domain = backend.domain

    @app.middleware("http")
    async def enforce_limits(request: Request, call_next):
        if request.method in {"POST", "PATCH"}:
            length = request.headers.get("content-length", "")
            if not length.isdecimal() or len(length) > 5 or int(length) > (8192 if request.url.path == "/api/v1/session" else 24576):
                return JSONResponse({"detail": "body_size"}, 413)
            if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
                return JSONResponse({"detail": "json_required"}, 415)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid_input(request, exc):
        # The default 422 response can echo the original input, including a password.
        return JSONResponse({"detail": "invalid_input"}, 422)

    @app.get("/docs", include_in_schema=False, response_class=HTMLResponse)
    def documentation():
        # Domain controllers can be offline. Never load scripts from an external CDN.
        schema = app.openapi()
        rows = []
        for path, methods in schema["paths"].items():
            for method, operation in methods.items():
                details = json.dumps(operation, indent=2, ensure_ascii=False)
                rows.append(f"<details><summary><code>{method.upper()} {escape(path)}</code>"
                            f" {escape(operation['summary'])}</summary><pre>{escape(details)}</pre></details>")
        models = json.dumps(schema["components"], indent=2, ensure_ascii=False)
        return f"""<!doctype html><html lang="ru"><meta charset="utf-8">
            <title>Samba AD Manager · API</title><style>
            body{{max-width:960px;margin:6vh auto;background:#111217;color:#eee;font:16px system-ui}}
            code,a{{color:#ff6773}} summary{{cursor:pointer;padding:18px 0}}
            details{{border-bottom:1px solid #444}} pre{{overflow:auto}}</style>
            <h1>Samba AD Manager · API {app.version}</h1>
            <p>HTTPS · Порт 8443 · <a href="/openapi.json">OpenAPI JSON</a></p>
            <p>Для входа передайте JSON с полями domain, username и password.
            Используйте короткое имя пользователя без домена.</p>
            <p>Проверка и завершение сеанса требуют заголовка Authorization с типом Bearer.</p>
            {''.join(rows)}<details><summary>Схемы данных</summary>
            <pre>{escape(models)}</pre></details></html>"""

    @app.get("/api/v1/server", summary="Сведения о сервере для подключения")
    def server() -> ServerInfo:
        return ServerInfo(realm=domain.realm, controller=domain.controller)

    @app.post("/api/v1/session", summary="Вход администратора домена",
              responses={401: {"description": "Ошибка входа"}, 403: {"description": "Нет прав"},
                         429: {"description": "Лимит попыток"}, 503: {"description": "Samba недоступна"}})
    def login(data: Login, request: Request) -> Session:
        source = request.client.host if request.client else "unknown"
        access.throttle(source)
        name = data.username.strip()
        password = data.password.get_secret_value()
        if (not name or not name.isprintable() or any(c in name for c in "\\/@")
                or "\0" in password or data.domain.upper() != domain.realm):
            raise HTTPException(401, "invalid_credentials")
        if not access.slots.acquire(blocking=False):
            raise HTTPException(429, "busy")
        try:
            worker = backend.login(name, password)
        except InvalidCredentials:
            logging.warning("Authentication failed from %s", source)
            raise HTTPException(401, "invalid_credentials") from None
        except Denied:
            logging.warning("Access denied from %s", source)
            raise HTTPException(403, "domain_admins_required") from None
        except BackendUnavailable:
            raise HTTPException(503, "directory_unavailable") from None
        finally:
            access.slots.release()
        info = asdict(domain)
        info["samba_version"] = getattr(worker, "samba_version", domain.samba_version)
        user = Identity(**info, username=worker.username)
        token = access.issue(user, worker)
        logging.info("Admin session opened from %s", source)
        return Session(**user.model_dump(), access_token=token, expires_in=TTL)

    @app.get("/api/v1/session", summary="Проверка текущего сеанса")
    def session(current=Depends(access.current)) -> Identity:
        execute(current, "check")
        return current[1]

    @app.delete("/api/v1/session", status_code=204, summary="Завершение сеанса")
    def logout(current=Depends(access.current)):
        access.revoke(current[0])

    def execute(current, op, kind="", uid=None, **data):
        token, user, worker = current
        if not access.slots.acquire(blocking=False):
            raise HTTPException(429, "busy")
        changed = op not in ("list", "detail", "check", "inspect")
        operation = data.get("action", op)
        target = data.get("role") or data.get("object_id") or data.get("backup") or uid
        outcome = "error"
        try:
            result = worker.call(dict(op=op, kind=kind, id=str(uid) if uid else "", **data))
            if op == "inspect" and kind in ("security", "fsmo"):
                result["events"] = audit.recent("fsmo" if kind == "fsmo" else None)
            if changed:
                outcome = "accepted" if result.get("queued") else "ok"
                target = target or result.get("id")
                logging.info("Directory operation %s %s by %s on %s", data.get("action", op), kind, user.username,
                             result.get("id", uid))
            return result
        except DirectoryError as exc:
            outcome = exc.code
            if exc.code in ("expired", "revoked"):
                access.revoke(token)
                raise HTTPException(401, "session_expired") from None
            status = {"missing": 404, "forbidden": 403, "invalid": 422,
                      "backend": 503, "too_large": 413}.get(exc.code, 409)
            raise HTTPException(status, exc.code) from None
        except BackendUnavailable:
            access.revoke(token)
            raise HTTPException(503, "directory_unavailable") from None
        finally:
            access.slots.release()
            if changed:
                audit.record(user.username, kind, operation, target, outcome)

    @app.get("/api/v1/directory", summary="Список объектов, контейнеры и доступные политики")
    def directory(current=Depends(access.current)):
        return execute(current, "list")

    @app.get("/api/v1/directory/{kind}/{uid}", summary="Свойства и членство")
    def detail(kind: Kind, uid: UUID, current=Depends(access.current)):
        return execute(current, "detail", kind, uid)

    @app.post("/api/v1/directory/{kind}", summary="Создать объект")
    def create(kind: Kind, item: Create, current=Depends(access.current)):
        return execute(current, "create", kind, **fields(item))

    @app.patch("/api/v1/directory/{kind}/{uid}", summary="Изменить свойства")
    def edit(kind: Kind, uid: UUID, item: Edit, current=Depends(access.current)):
        return execute(current, "edit", kind, uid, **fields(item))

    @app.post("/api/v1/directory/{kind}/{uid}/actions", summary="Операция с объектом")
    def action(kind: Kind, uid: UUID, item: Action, current=Depends(access.current)):
        data = fields(item)
        return execute(current, data.pop("action"), kind, uid, **data)

    @app.delete("/api/v1/directory/{kind}/{uid}", summary="Удалить один объект")
    def delete(kind: Kind, uid: UUID, version: int, current=Depends(access.current)):
        return execute(current, "delete", kind, uid, version=version)

    @app.get("/api/v1/infra/{section}", summary="Службы, GPO, DNS, DC, репликация, FSMO, безопасность, архивы и диагностика")
    def inspect(section: Section, zone: str = "", policy: UUID | None = None,
                object_id: UUID | None = None, subject: UUID | None = None, checks: str = "",
                current=Depends(access.current)):
        if len(zone) > 253:
            raise HTTPException(422, "invalid")
        selected = checks.split(",") if checks else []
        if selected and (section != "diagnostics" or len(selected) != len(set(selected)) or
                         set(selected) - {"dc", "service", "ldap", "dns", "policy", "system", "replica", "fsmo"}):
            raise HTTPException(422, "invalid")
        return execute(current, "inspect", section, zone=zone, checks=selected, policy=str(policy) if policy else "",
                       object_id=str(object_id) if object_id else "", subject=str(subject) if subject else "")

    @app.post("/api/v1/infra/policies", summary="Свойства, параметры и связи GPO")
    def policies(item: Policy, current=Depends(access.current)):
        return execute(current, "manage", "policies", **item.model_dump(mode="json"))

    @app.post("/api/v1/infra/dns", summary="Управление зонами и ресурсными записями DNS")
    def dns(item: DnsChange, current=Depends(access.current)):
        return execute(current, "manage", "dns", **item.model_dump(mode="json"))

    @app.post("/api/v1/infra/controllers", summary="Описание контроллера в каталоге")
    def controller(item: ControllerChange, current=Depends(access.current)):
        return execute(current, "manage", "controllers", **item.model_dump(mode="json"))

    @app.post("/api/v1/infra/replication", summary="Синхронизация, KCC и интервал межсайтовой связи")
    def replication(item: ReplicationChange, current=Depends(access.current)):
        return execute(current, "manage", "replication", **item.model_dump(mode="json"))

    @app.post("/api/v1/infra/fsmo", summary="Перенос или аварийный захват одной роли FSMO")
    def fsmo(item: RoleChange, current=Depends(access.current)):
        return execute(current, "manage", "fsmo", **item.model_dump(mode="json"))

    @app.post("/api/v1/infra/security", summary="Изменить делегирование, наследование OU или политику паролей")
    def security(item: SecurityChange, current=Depends(access.current)):
        return execute(current, "manage", "security", **item.model_dump(mode="json"))

    @app.post("/api/v1/infra/backups", summary="Операции с резервными копиями на контроллере")
    def backups(item: BackupChange, current=Depends(access.current)):
        data = item.model_dump(mode="json")
        if item.storage and item.storage.secret:
            data["storage"]["secret"] = item.storage.secret.get_secret_value()
        return execute(current, "manage", "backups", **data)

    return app
