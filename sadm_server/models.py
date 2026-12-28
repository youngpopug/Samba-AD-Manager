"""Public directory contract. No raw DN, LDAP filter or attribute map in write requests."""
from datetime import date
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr

Kind = Literal["user", "group", "computer", "ou"]


class Properties(BaseModel):
    model_config = ConfigDict(extra="forbid")
    description: str = Field(default="", max_length=1024)
    display: str = Field(default="", max_length=256)
    mail: str = Field(default="", max_length=256)
    phone: str = Field(default="", max_length=64)
    first: str = Field(default="", max_length=64)
    last: str = Field(default="", max_length=64)
    department: str = Field(default="", max_length=64)
    title: str = Field(default="", max_length=64)
    dns: str = Field(default="", max_length=255)
    os: str = Field(default="", max_length=128)
    os_version: str = Field(default="", max_length=128)
    security: bool = True
    scope: Literal["global", "local", "universal"] = "global"
    never: bool = False
    must: bool = False
    expires: date | None = None
    enabled: bool = True


class Create(Properties):
    name: str = Field(min_length=1, max_length=64)
    parent: UUID | None = None
    password: SecretStr | None = Field(default=None, min_length=1, max_length=256)


class Edit(Properties):
    version: int = Field(gt=0)


class Action(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(gt=0)
    action: Literal["move", "rename", "password", "unlock", "enable", "disable",
                    "add_member", "remove_member", "link", "unlink", "delegate", "revoke",
                    "protect", "unprotect"]
    target: UUID | None = None
    name: str = Field(default="", max_length=64)
    password: SecretStr | None = Field(default=None, min_length=1, max_length=256)
    must: bool = False


def fields(model):
    data = model.model_dump(mode="json", exclude_unset=True)
    if getattr(model, "password", None) is not None:
        data["password"] = model.password.get_secret_value()
    return data


Section = Literal["overview", "policies", "dns", "controllers", "replication", "diagnostics",
                  "fsmo", "security", "backups"]


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Policy(Command):
    action: Literal["create", "edit", "copy", "delete", "link", "unlink", "inherit", "delegate", "revoke"]
    policy: UUID | None = None
    version: int | None = Field(default=None, gt=0)
    name: str = Field(default="", max_length=128)
    description: str = Field(default="", max_length=1024)
    flags: int = Field(default=0, ge=0, le=3)
    target: UUID | None = None
    target_version: int | None = Field(default=None, gt=0)
    options: int = Field(default=0, ge=0, le=3)
    settings: dict[str, int | None] | None = Field(default=None, max_length=20)


class DnsChange(Command):
    action: Literal["zone_create", "zone_delete", "add", "edit", "delete"]
    zone: str = Field(min_length=1, max_length=253)
    name: str = Field(default="@", min_length=1, max_length=253)
    record: Literal["A", "AAAA", "CNAME", "PTR", "MX", "SRV", "TXT", "NS"] = "A"
    value: str = Field(default="", max_length=1024)
    ttl: int = Field(default=3600, ge=1, le=2147483647)
    previous: str = Field(default="", max_length=64)
    version: int | None = Field(default=None, gt=0)


class ControllerChange(Command):
    controller: UUID
    version: int = Field(gt=0)
    description: str = Field(max_length=1024)


class ReplicationChange(Command):
    action: Literal["sync", "kcc", "interval"]
    connection: str = Field(default="", max_length=64)
    site_link: UUID | None = None
    version: int | None = Field(default=None, gt=0)
    minutes: int | None = Field(default=None, ge=15, le=10080, multiple_of=15)


class RoleChange(Command):
    action: Literal["transfer", "seize"]
    role: Literal["PDC", "RID", "Infrastructure", "Schema", "Domain Naming"]
    target: UUID
    version: int = Field(gt=0)
    owner: UUID
    confirmation: str = Field(min_length=1, max_length=320)
    retired: bool = False


class Rules(Command):
    length: int = Field(ge=1, le=128)
    history: int = Field(ge=0, le=24)
    min_age: int = Field(ge=0, le=998)
    max_age: int = Field(ge=0, le=999)
    complexity: bool
    threshold: int = Field(ge=0, le=999)
    duration: int = Field(ge=0, le=99999)
    window: int = Field(ge=1, le=99999)


class SecurityChange(Command):
    action: Literal["grant", "change", "remove", "inherit", "policy"]
    version: int = Field(gt=0)
    object_id: UUID | None = None
    subject: UUID | None = None
    entry: str = Field(default="", max_length=64)
    permission: Literal["read", "list", "describe", "reset"] | None = None
    inheriting: bool | None = None
    rules: Rules | None = None
    confirmation: str = Field(default="", max_length=255)


class Destination(Command):
    kind: Literal["local", "external", "smb", "nas", "sftp", "s3"]
    path: str = Field(default="", max_length=512)
    host: str = Field(default="", max_length=253)
    port: int = Field(default=0, ge=0, le=65535)
    share: str = Field(default="", max_length=128)
    domain: str = Field(default="", max_length=128)
    user: str = Field(default="", max_length=192)
    secret: SecretStr | None = Field(default=None, max_length=1024)
    fingerprint: str = Field(default="", max_length=64)
    bucket: str = Field(default="", max_length=63)
    region: str = Field(default="", max_length=64)


class BackupChange(Command):
    action: Literal["create", "verify", "restore", "delete", "schedule", "retention", "storage_check", "storage_save"]
    storage: Destination | None = None
    backup: UUID | None = None
    base: UUID | None = None
    description: str = Field(default="", max_length=180)
    confirmation: str = Field(default="", max_length=64)
    enabled: bool | None = None
    hour: int | None = Field(default=None, ge=0, le=23)
    minute: int | None = Field(default=None, ge=0, le=59)
    cron: str = Field(default="", max_length=96)
    weekday: int | None = Field(default=None, ge=-1, le=6)
    keep: int | None = Field(default=None, ge=1, le=365)
    revision: int | None = Field(default=None, ge=0)
