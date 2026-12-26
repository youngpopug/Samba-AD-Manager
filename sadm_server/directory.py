"""Operations performed only on a sealed, user-bound LDAP SamDB connection."""
from datetime import date, datetime, timedelta, timezone
import re
from uuid import UUID

import ldb
from samba import dsdb
from samba.dcerpc import security
from samba.ndr import ndr_unpack
from samba.sd_utils import SDUtils


class Problem(Exception):
    pass


def ldap_problem(exc):
    if "PASSWORD_RESTRICTION" in str(exc).upper() or "0000052D" in str(exc).upper():
        return "password_policy"
    return {20: "duplicate", 32: "missing", 34: "invalid", 50: "forbidden",
            19: "constraint", 53: "constraint", 66: "not_empty", 68: "duplicate",
            16: "stale", 4: "too_large"}.get(exc.args[0], "backend")


def val(row, key, default=""):
    return row[key][0].decode("utf-8", "replace") if key in row else default


def sid(row):
    return str(ndr_unpack(security.dom_sid, row["objectSid"][0])) if "objectSid" in row else ""


def guid(row):
    return str(UUID(bytes_le=row["objectGUID"][0]))


def stamp(value):
    ticks = int(value or 0)
    if 0 < ticks < 2650467744000000000:
        return (datetime(1601, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=ticks//10)).isoformat()
    return ""


def kind_of(row):
    obj = row["objectClass"][-1].decode().lower()
    return {"organizationalunit": "ou", "user": "user", "group": "group",
            "computer": "computer", "grouppolicycontainer": "gpo",
            "container": "container", "builtindomain": "container", "domaindns": "root"}.get(obj)


def check_name(kind, name):
    if not name or not name.isprintable() or name.strip() != name or name.endswith("."):
        raise Problem("invalid")
    if kind == "computer":
        if not re.fullmatch(r"(?!-)(?![0-9]+$)[a-zA-Z0-9-]{1,15}(?<!-)", name):
            raise Problem("invalid")
    if kind in ("user", "group"):
        if (re.search(r'["/\\\[\]:;|=,+*?<>@]', name) or name.endswith("$")
                or (kind == "user" and len(name) > 20)):
            raise Problem("invalid")
    return name


def password_value(text):
    if not text or "\x00" in text:
        raise Problem("invalid")
    return ('"' + text + '"').encode("utf-16-le")


FIELDS = dict(display="displayName", first="givenName", last="sn", mail="mail",
              phone="telephoneNumber", department="department", title="title",
              dns="dNSHostName", os="operatingSystem", os_version="operatingSystemVersion",
              description="description")
ALLOWED = {
    "user": {"display", "first", "last", "mail", "phone", "department", "title",
             "description", "enabled", "must", "never", "expires"},
    "group": {"display", "description", "mail", "scope", "security"},
    "computer": {"description", "dns", "os", "os_version", "enabled"},
    "ou": {"description"},
}
SCOPE = {"global": 2, "local": 4, "universal": 8}
BASE = ["objectGUID", "objectClass", "objectSid", "name", "sAMAccountName", "userPrincipalName",
        "userAccountControl", "isCriticalSystemObject", "groupType", "uSNChanged",
        "msDS-User-Account-Control-Computed", "lastLogonTimestamp", "lastLogon", "pwdLastSet",
        "accountExpires", "whenCreated", "whenChanged", "primaryGroupID", "gPLink",
        "lockoutTime", *FIELDS.values()]
QUERY = ("(|(sAMAccountType=805306368)(objectClass=computer)(objectClass=group)"
         "(objectClass=organizationalUnit)(objectClass=groupPolicyContainer))")
RESET = "OA;CIIO;CR;00299570-246d-11d0-a768-00aa006e0529;bf967aba-0de6-11d0-a285-00aa003049e2;"
PROTECT = "(D;;SDDT;;;WD)"


class Directory:
    def __init__(self, db, info, account, actor, lp, creds):
        self.lp, self.creds = lp, creds
        self.db, self.info, self.account, self.actor = db, info, account, actor
        self.base = db.get_default_basedn()
        self.domain = actor.rsplit("-", 1)[0]
        self.defaults = {kind: db.get_wellknown_dn(self.base, code) for kind, code in (
            ("user", dsdb.DS_GUID_USERS_CONTAINER), ("computer", dsdb.DS_GUID_COMPUTERS_CONTAINER))}
        self.defaults.update(group=self.defaults["user"], ou=self.base)
        self.containers = [self.base, *self.defaults.values(), ldb.Dn(db, "CN=Builtin," + str(self.base))]
        self.sd = SDUtils(db)

    def verify(self):
        # Re-read the current user, including transitive membership, before every operation.
        found = self.db.search(base=self.base, scope=ldb.SCOPE_SUBTREE,
                               expression=f"(objectSid={self.actor})", attrs=["objectGUID"])
        if len(found) != 1:
            raise Problem("revoked")
        user = self.read(found[0].dn, ["userAccountControl", "tokenGroups", "accountExpires",
                                      "msDS-User-Account-Control-Computed"])
        groups = {str(ndr_unpack(security.dom_sid, raw)) for raw in user.get("tokenGroups", [])}
        expires = stamp(val(user, "accountExpires"))
        if (self.domain + "-512" not in groups or int(val(user, "userAccountControl", "2")) & 2
                or int(val(user, "msDS-User-Account-Control-Computed", "0")) & 16
                or expires and datetime.fromisoformat(expires) <= datetime.now(timezone.utc)):
            raise Problem("revoked")

    def read(self, dn, attrs):
        return self.db.search(base=dn, scope=ldb.SCOPE_BASE, attrs=attrs)[0]

    def get(self, uid, kinds):
        if not uid:
            raise Problem("invalid")
        encoded = ldb.binary_encode(UUID(uid).bytes_le)
        rows = self.db.search(base=self.base, scope=ldb.SCOPE_SUBTREE,
                              expression=f"(objectGUID={encoded})", attrs=BASE)
        if len(rows) != 1 or kind_of(rows[0]) not in kinds:
            raise Problem("missing")
        return rows[0]

    def parent(self, uid, kind):
        if not uid:
            return self.defaults[kind]
        row = self.get(uid, {"ou", "root", "container"})
        if kind_of(row) == "container" and row.dn not in self.defaults.values():
            raise Problem("forbidden")
        return row.dn

    def protected(self, row):
        flags = int(val(row, "userAccountControl", "0"))
        key = sid(row)
        return bool(val(row, "isCriticalSystemObject").upper() == "TRUE"
                    or key == self.actor or flags & (0x2000 | 0x4000000 | 0x800)
                    or key.startswith("S-1-5-32-")
                    or key and int(key.rsplit("-", 1)[1]) < 1000
                    or kind_of(row) == "ou" and row.dn in self.containers)

    def item(self, row):
        kind = kind_of(row)
        sam = val(row, "sAMAccountName")
        flags = int(val(row, "userAccountControl", "0"))
        computed = int(val(row, "msDS-User-Account-Control-Computed", "0"))
        group = int(val(row, "groupType", "0"))
        name = sam or val(row, "name")
        if kind == "computer":
            name = name.removesuffix("$")
        if kind == "gpo":
            name = val(row, "displayName", name)
        return dict(id=guid(row), kind=kind, name=name, sam=sam, dn=str(row.dn),
                    parent=str(row.dn.parent()), rdn=val(row, "name"), sid=sid(row),
                    upn=val(row, "userPrincipalName"), version=int(val(row, "uSNChanged", "0")),
                    readonly=self.protected(row), enabled=not flags & 2, locked=bool(computed & 16),
                    never=bool(flags & 65536), must=val(row, "pwdLastSet") == "0",
                    expires=stamp(val(row, "accountExpires"))[:10],
                    login=stamp(max(int(val(row, f, "0")) for f in ("lastLogonTimestamp", "lastLogon"))),
                    created=val(row, "whenCreated"), changed=val(row, "whenChanged"),
                    security=bool(group & 0x80000000), scope={2: "global", 4: "local", 8: "universal"}.get(group & 14),
                    primary=val(row, "primaryGroupID"),
                    links=re.findall(r"\[LDAP://(.*?);\d+\]", val(row, "gPLink"), re.I),
                    **{k: val(row, v) for k, v in FIELDS.items()})

    def search(self, base, expression, attrs, scope=ldb.SCOPE_SUBTREE):
        control = "paged_results:1:500"
        while True:
            rows = self.db.search(base=base, scope=scope, expression=expression,
                                  attrs=attrs, controls=[control])
            yield from rows
            # Samba's cursor can keep the *same* cookie over successive pages.
            cookie = next((str(c).split(":", 2)[2] for c in rows.controls
                           if str(c).startswith("paged_results:0:")), "")
            if not len(rows) or not cookie:
                break
            control = "paged_results:1:500:" + cookie

    def listing(self):
        items = {}
        for row in self.search(self.base, QUERY, BASE):
            if kind_of(row) in (*ALLOWED, "gpo"):
                items[guid(row)] = self.item(row)
        for dn in self.containers:
            row = self.read(dn, BASE)
            items[guid(row)] = self.item(row)
        return {"items": list(items.values()), "base": str(self.base),
                "defaults": {k: str(v) for k, v in self.defaults.items()}}

    def detail(self, row):
        kind = kind_of(row)
        obj = self.item(row)
        extra = self.read(row.dn, ["memberOf", "member"] if kind == "group" else ["memberOf"])
        obj["groups"] = [s.decode() for s in extra.get("memberOf", [])]
        if kind == "group":
            members = []
            while True:
                field = next((k for k in extra.keys() if k.lower().startswith("member;range=")), "member")
                members.extend(s.decode() for s in extra.get(field, []))
                if field == "member" or field.endswith("-*"):
                    break
                extra = self.read(row.dn, [f"member;range={len(members)}-*"])
            obj["members"] = members
        if kind in ("group", "ou"):
            desc = self.sd.read_sd_on_dn(row.dn, controls=["sd_flags:1:4"])
            def has_ace(sddl):
                ace = security.descriptor.from_sddl("D:" + sddl, self.sd.domain_sid).dacl.aces[0]
                return ace in desc.dacl.aces
            obj["protected"] = has_ace(PROTECT)
            if kind == "ou":
                obj["delegates"] = sorted({str(a.trustee) for a in desc.dacl.aces
                                           if a.type == 5 and has_ace(f"({RESET}{a.trustee})")})
        return obj

    def modify(self, dn, attrs, flag=ldb.FLAG_MOD_REPLACE):
        msg = ldb.Message()
        msg.dn = dn
        for key, value in attrs.items():
            msg[key] = ldb.MessageElement(value if value != "" else [], flag, key)
        if attrs:
            self.db.modify(msg)

    def child(self, parent, kind, name):
        dn = parent.copy()
        dn.add_child("CN=object")
        dn.set_component(0, "OU" if kind == "ou" else "CN", name)
        return dn

    def attributes(self, cmd, row=None):
        kind = cmd["kind"]
        changes = {}
        for key, attr in FIELDS.items():
            if key in cmd and key in ALLOWED[kind]:
                value = cmd[key].strip()
                if "\x00" in value:
                    raise Problem("invalid")
                if key == "dns" and value and not re.fullmatch(
                        r"[a-z0-9-]+\." + re.escape(self.info.realm), value, re.I):
                    raise Problem("invalid")
                if value or row is not None and attr in row:
                    changes[attr] = value
        if kind == "group" and (row is None or {"scope", "security"} & cmd.keys()):
            old = int(val(row, "groupType")) if row is not None else -2147483646
            scope = SCOPE[cmd["scope"]] if "scope" in cmd else old & 14
            changes["groupType"] = str(scope - (2147483648 if cmd.get("security", old < 0) else 0))
        if kind in ("user", "computer"):
            flags = int(val(row, "userAccountControl")) if row is not None else (512 if kind == "user" else 4098)
            original = flags
            if "enabled" in cmd:
                flags = flags & ~2 if cmd["enabled"] else flags | 2
            if kind == "user":
                if "never" in cmd:
                    flags = flags | 65536 if cmd["never"] else flags & ~65536
                if cmd.get("must", row is not None and val(row,"pwdLastSet") == "0") and flags & 65536:
                    raise Problem("invalid")
                if cmd.get("must"):
                    changes["pwdLastSet"] = "0"
                elif row is not None and "must" in cmd and val(row, "pwdLastSet") == "0":
                    changes["pwdLastSet"] = "-1"
                if "expires" in cmd:
                    expiration = cmd["expires"]
                    changes["accountExpires"] = str((date.fromisoformat(expiration) - date(1601, 1, 1)).days *
                                                    864000000000) if expiration else "0"
            if row is None or flags != original:
                changes["userAccountControl"] = str(flags)
        return changes

    def create(self, cmd):
        kind = cmd["kind"]
        name = check_name(kind, cmd["name"])
        parent = self.parent(cmd.get("parent"), kind)
        dn = self.child(parent, kind, name)
        attrs = self.attributes(cmd)
        attrs["objectClass"] = "organizationalUnit" if kind == "ou" else kind
        if kind != "ou":
            attrs["sAMAccountName"] = name + ("$" if kind == "computer" else "")
        if kind == "user":
            attrs["userPrincipalName"] = name + "@" + self.info.realm
            attrs["unicodePwd"] = password_value(cmd.get("password"))
        if kind == "computer" and cmd.get("enabled"):
            raise Problem("invalid")
        self.db.add({"dn": dn, **attrs})
        return {"id": guid(self.read(dn, ["objectGUID"]))}

    def execute(self, cmd):
        self.verify()
        op, kind = cmd["op"], cmd["kind"]
        if op in ("inspect", "manage"):
            from .infrastructure import dispatch
            return dispatch(self, cmd)
        if op == "check":
            return {}
        if op == "list":
            return self.listing()
        if op in ("move", "add_member", "remove_member", "link", "unlink", "delegate", "revoke") and not cmd.get("target"):
            raise Problem("invalid")
        if op in ("create", "edit"):
            metadata = {"op", "kind", "id"}
            metadata.update({"name", "parent"} if op == "create" else {"version"})
            if op == "create" and kind == "user":
                metadata.add("password")
            if cmd.keys() - ALLOWED[kind] - metadata:
                raise Problem("invalid")
        if op == "create":
            return self.create(cmd)
        row = self.get(cmd["id"], {kind})
        if op == "detail":
            return self.detail(row)
        if int(val(row, "uSNChanged")) != cmd["version"]:
            raise Problem("stale")
        if self.protected(row) and op not in ("add_member", "remove_member"):
            raise Problem("forbidden")
        dest = cmd.get("target")
        dn = row.dn
        if op == "edit":
            self.modify(dn, self.attributes(cmd, row))
        elif op == "delete":
            if kind in ("group", "ou") and self.detail(row)["protected"]:
                raise Problem("forbidden")
            # Never pass tree_delete, even if an OU looked empty in the client.
            if kind == "ou" and len(self.db.search(base=dn, scope=ldb.SCOPE_ONELEVEL, attrs=["1.1"])):
                raise Problem("not_empty")
            self.db.delete(dn)
        elif op in ("move", "rename"):
            parent = self.parent(dest, kind) if op == "move" else dn.parent()
            if parent == dn or parent.is_child_of(dn):
                raise Problem("cycle")
            name = check_name(kind, cmd["name"]) if op == "rename" else dn.get_rdn_value()
            new = self.child(parent, kind, name)
            self.db.rename(dn, new)
            if op == "rename" and kind != "ou":
                attrs = {"sAMAccountName": name + ("$" if kind == "computer" else "")}
                if kind == "user":
                    attrs["userPrincipalName"] = name + "@" + self.info.realm
                if kind == "computer" and val(row, "dNSHostName"):
                    attrs["dNSHostName"] = name.lower() + "." + self.info.realm.lower()
                try:
                    self.modify(new, attrs)
                except ldb.LdbError:
                    try:
                        self.db.rename(new, dn)
                    except ldb.LdbError:
                        raise Problem("partial") from None
                    raise
        elif op in ("enable", "disable") and kind in ("user", "computer"):
            self.modify(dn, self.attributes({"kind": kind, "enabled": op == "enable"}, row))
        elif op == "unlock" and kind == "user":
            self.modify(dn, {"lockoutTime": "0"})
        elif op == "password" and kind in ("user", "computer"):
            attrs = {"unicodePwd": password_value(cmd.get("password"))}
            if kind == "user" and cmd.get("must"):
                if int(val(row, "userAccountControl")) & 65536:
                    raise Problem("invalid")
                attrs["pwdLastSet"] = "0"
            self.modify(dn, attrs)
        elif op in ("add_member", "remove_member") and kind == "group":
            member = self.get(dest, {"group", "user", "computer"})
            if dn == member.dn:
                raise Problem("cycle")
            if op == "add_member" and kind_of(member) == "group":
                # An added group must not contain its prospective parent.
                if len(self.db.search(base=member.dn, scope=ldb.SCOPE_BASE, attrs=["1.1"],
                    expression=f"(member:1.2.840.113556.1.4.1941:={ldb.binary_encode(str(dn))})")):
                    raise Problem("cycle")
            self.modify(dn, {"member": str(member.dn)},
                        ldb.FLAG_MOD_ADD if op == "add_member" else ldb.FLAG_MOD_DELETE)
        elif op in ("link", "unlink") and kind == "ou":
            gpo = self.get(dest, {"gpo"})
            link = val(row, "gPLink")
            pattern = r"\[LDAP://" + re.escape(str(gpo.dn)) + r";\d+\]"
            stripped = re.sub(pattern, "", link, flags=re.I)
            if op == "link" and stripped != link:
                raise Problem("duplicate")
            self.modify(dn, {"gPLink": stripped if op == "unlink" else f"[LDAP://{gpo.dn};0]" + link.strip()})
        elif op in ("delegate", "revoke") and kind == "ou":
            who = self.get(dest, {"user", "group"})
            if kind_of(who) == "group" and not int(val(who, "groupType")) & 0x80000000:
                raise Problem("invalid")
            ace = f"({RESET}{sid(who)})"
            if op == "delegate":
                self.sd.dacl_append_aces(dn, ace)
            else:
                self.sd.dacl_delete_aces(dn, ace)
        elif op in ("protect", "unprotect") and kind in ("group", "ou"):
            if op == "protect":
                self.sd.dacl_prepend_aces(dn, PROTECT)
            else:
                self.sd.dacl_delete_aces(dn, PROTECT)
        else:
            raise Problem("invalid")
        return {"id": cmd["id"]}
