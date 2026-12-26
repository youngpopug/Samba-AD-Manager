"""GPO metadata, links and a small transferable profile of registry policies."""
import re
from tempfile import TemporaryDirectory

import ldb
from samba import NTSTATUSError, ntstatus
from samba.dcerpc import preg, security
from samba.ndr import ndr_unpack
from samba.netcmd import gpo

from .directory import Problem, val, guid, sid, kind_of, check_name
from .infrastructure import options, version, config

DEFAULTS = {"{31B2F340-016D-11D2-945F-00C04FB984F9}", "{6AC1786C-016F-11D2-945F-00C04FB984F9}"}
EXPLORER = r"Software\Microsoft\Windows\CurrentVersion\Policies\Explorer"
TEMPLATES = {
    "NoControlPanel": ("USER", EXPLORER),
    "NoRun": ("USER", EXPLORER),
    "NoChangingWallPaper": ("USER", r"Software\Microsoft\Windows\CurrentVersion\Policies\ActiveDesktop"),
    "DisableWindowsConsumerFeatures": ("MACHINE", r"Software\Policies\Microsoft\Windows\CloudContent"),
}
APPLY = "OA;;CR;edacfd8f-ffb3-11d1-b41d-00a0c968f939;;"
LINK = re.compile(r"\[LDAP://(.*?);([0-3])\]", re.I)


def sysvol(d):
    return gpo.smb_connection(d.info.controller, "sysvol", lp=d.lp, creds=d.creds)


def path(d, name):
    return d.info.realm.lower() + "\\Policies\\" + name


def gpt_version(d, smb, name):
    try:
        data = smb.loadfile(path(d, name) + "\\GPT.INI")
        encoding = "utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
        m = re.search(r"^Version\s*=\s*(\d+)", data.decode(encoding), re.I | re.M)
        return int(m[1]) if m else None
    except (NTSTATUSError, UnicodeError):
        return None


def policies(d):
    result = []
    for row in d.search("CN=Policies,CN=System," + str(d.base), "(objectClass=groupPolicyContainer)",
                        ["name", "displayName", "description", "uSNChanged", "objectGUID", "whenChanged",
                         "whenCreated", "versionNumber", "flags", "gPCFileSysPath"], ldb.SCOPE_ONELEVEL):
        name = val(row, "name").upper()
        if not re.fullmatch(r"\{[0-9A-F]{8}(?:-[0-9A-F]{4}){3}-[0-9A-F]{12}\}", name):
            continue
        unc = val(row, "gPCFileSysPath")
        expected = "\\\\" + d.info.realm + "\\sysvol\\" + path(d, name)
        protected = name in DEFAULTS or expected.lower() != unc.lower()
        result.append(dict(id=guid(row), guid=name, name=val(row, "displayName", name),
                           dn=str(row.dn), description=val(row, "description"), path=unc,
                           number=int(val(row, "versionNumber", "0")), flags=int(val(row, "flags", "0")),
                           created=val(row, "whenCreated"), changed=val(row, "whenChanged"),
                           version=int(val(row, "uSNChanged")), protected=protected))
    return sorted(result, key=lambda x: x["name"].casefold())


def containers(d):
    attrs = ["objectGUID", "name", "gPLink", "gPOptions", "uSNChanged"]
    rows = [d.read(d.base, attrs), *d.search(d.base, "(objectClass=organizationalUnit)", attrs),
            *d.search("CN=Sites," + config(d), "(objectClass=site)", attrs)]
    return [dict(id=guid(r), dn=str(r.dn), name=val(r, "name"), blocked=bool(int(val(r, "gPOptions", "0")) & 1),
                 version=int(val(r, "uSNChanged")), links={dn.lower(): int(flag)
                 for dn, flag in LINK.findall(val(r, "gPLink"))}) for r in rows]


def registry(d, smb, name):
    settings = {}
    for kind in ("USER", "MACHINE"):
        try:
            contents = smb.loadfile(path(d, name) + "\\" + kind + "\\Registry.pol")
        except NTSTATUSError as e:
            if e.args[0] in (ntstatus.NT_STATUS_OBJECT_NAME_NOT_FOUND, ntstatus.NT_STATUS_OBJECT_PATH_NOT_FOUND):
                continue
            raise
        for entry in ndr_unpack(preg.file, contents).entries:
            for field, (scope, key) in TEMPLATES.items():
                if (kind == scope and key.lower() == entry.keyname.lower() and
                        field.lower() == entry.valuename.lower() and entry.type == 4 and entry.data in (0, 1)):
                    settings[field] = entry.data
    return settings


def read_settings(d, item):
    smb = sysvol(d)
    current = gpt_version(d, smb, item["guid"])
    if current is None or current != item["number"]:
        raise Problem("gpt")
    return registry(d, smb, item["guid"])


def set_settings(d, item, settings):
    current = read_settings(d, item)
    reg = gpo.RegistryGroupPolicies(item["guid"], d.lp, d.creds, d.db, "ldap://" + d.info.controller)
    add, remove = [], []
    for field, value in settings.items():
        if current.get(field) == value:
            continue
        scope, key = TEMPLATES[field]
        entry = {"class": scope, "keyname": key, "valuename": field}
        if value is None:
            remove.append(entry)
        else:
            reg.register_extension_name("{35378EAC-683F-11D2-A89A-00C04FBBCFA2}",
                                        "gPC" + scope.title() + "ExtensionNames")
            add.append(dict(entry, type="REG_DWORD", data=value))
    if add:
        reg.merge_s(add)
    if remove:
        reg.remove_s(remove)


def delegation(d, item):
    desc = d.sd.read_sd_on_dn(item["dn"], controls=["sd_flags:1:4"])
    explicit = set()
    for a in desc.dacl.aces:
        if a.type == 5:
            ace = security.descriptor.from_sddl(f"D:({APPLY}{a.trustee})", d.sd.domain_sid).dacl.aces[0]
            if a == ace:
                explicit.add(str(a.trustee))
    return sorted(explicit)


def bind(d, item, cmd, targets):
    dest = next((r for r in targets if r["id"] == cmd["target"]), None)
    if not dest:
        raise Problem("missing")
    row = d.read(dest["dn"], ["gPLink", "gPOptions", "uSNChanged"])
    version(row, cmd["target_version"])
    if cmd["action"] == "inherit":
        if row.dn.get_rdn_name().lower() != "ou":
            raise Problem("invalid")
        initial = int(val(row, "gPOptions", "0"))
        d.modify(row.dn, {"gPOptions": str(initial ^ 1)})
    else:
        raw = val(row, "gPLink").strip()
        match = re.compile(r"\[LDAP://" + re.escape(item["dn"]) + r";[0-3]\]", re.I)
        if cmd["action"] == "link":
            link = "[LDAP://" + item["dn"] + ";" + str(cmd["options"]) + "]"
            new = match.sub(lambda _: link, raw) if match.search(raw) else link + raw
        else:
            if not match.search(raw):
                raise Problem("stale")
            new = match.sub("", raw)
        d.modify(row.dn, {"gPLink": new})


def run(d, cmd):
    items = policies(d)
    targets = containers(d)
    item = next((r for r in items if r["id"] == cmd["policy"]), None)
    if cmd["op"] == "inspect":
        if not cmd["policy"]:
            return dict(items=items, targets=targets)
        if not item:
            raise Problem("missing")
        try:
            smb = sysvol(d)
            number = gpt_version(d, smb, item["guid"])
            settings = registry(d, smb, item["guid"])
        except Exception:
            number, settings = None, {}
        return dict(item=item, settings=settings, gpt=number, delegates=delegation(d, item))
    action = cmd["action"]
    settings = cmd.get("settings") or {}
    if any(k not in TEMPLATES or v not in (0, 1, None) for k, v in settings.items()):
        raise Problem("invalid")
    if action != "create":
        if not item:
            raise Problem("missing")
        if item["version"] != cmd["version"]:
            raise Problem("stale")
        if item["protected"] and action not in ("copy", "inherit"):
            raise Problem("forbidden")
    url = "ldap://" + d.info.controller
    if action in ("create", "edit", "copy"):
        name = check_name("gpo", cmd["name"])
        if any(p["name"].casefold() == name.casefold() and (action != "edit" or p != item) for p in items):
            raise Problem("duplicate")
        if action == "copy":
            settings = read_settings(d, item)
            cmd.update(flags=item["flags"], description=item["description"])
        if action != "edit":
            create = gpo.cmd_create()
            with TemporaryDirectory() as work:
                create.run(name, H=url, tmpdir=work, **options(d))
            item = next(p for p in policies(d) if p["guid"] == create.gpo_name.upper())
        try:
            if settings:
                set_settings(d, item, settings)
            d.modify(ldb.Dn(d.db, item["dn"]), {"displayName":name, "flags":str(cmd["flags"]),
                                                "description":cmd["description"]})
        except Exception as exc:
            if action != "edit":
                try:
                    gpo.cmd_del().run(item["guid"], H=url, **options(d))
                except Exception:
                    raise Problem("partial") from None
            if isinstance(exc, Problem):
                raise
            raise Problem("partial") from None
    elif action == "delete":
        if any(item["dn"].lower() in r["links"] for r in targets):
            raise Problem("linked")
        gpo.cmd_del().run(item["guid"], H=url, **options(d))
    elif action in ("link", "unlink", "inherit"):
        bind(d, item, cmd, targets)
    else:
        who = d.get(cmd["target"], {"user", "group"})
        if kind_of(who) == "group" and not int(val(who, "groupType")) & 0x80000000:
            raise Problem("invalid")
        ace = f"({APPLY}{sid(who)})"
        if action == "delegate":
            d.sd.dacl_append_aces(item["dn"], ace)
        elif sid(who) in delegation(d, item):
            d.sd.dacl_delete_aces(item["dn"], ace)
        else:
            raise Problem("missing")
    return {"id":item["id"]}
