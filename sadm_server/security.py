"""Read security descriptors, delegate specific OU rights and manage domain rules."""
import hashlib
import ldb

from samba import NTSTATUSError, security as checks
from samba.dcerpc import security as sec
from samba.ndr import ndr_pack, ndr_unpack, ndr_deepcopy

from .directory import Problem, val, guid, sid, kind_of, RESET
from .infrastructure import version
from .metrics import now

# List children, read common properties, write description, reset descendant user passwords.
TEMPLATES = {"list":"A;;LC;;;", "read":"A;;LCRPLORC;;;",
             "describe":"OA;;WP;bf967950-0de6-11d0-a285-00aa003049e2;;", "reset":RESET}
BROAD = {"S-1-1-0", "S-1-5-11", "S-1-5-7"}
RIGHTS = {1:"Создание дочерних объектов", 2:"Удаление дочерних объектов", 4:"Список дочерних объектов",
          8:"Проверяемая запись", 16:"Чтение свойств", 32:"Запись свойств", 64:"Удаление дерева",
          128:"Показ объекта", 256:"Расширенное право", 0x10000:"Удаление",
          0x20000:"Чтение разрешений", 0x40000:"Изменение разрешений", 0x80000:"Смена владельца"}
RULES = {"length":("minPwdLength",1), "history":("pwdHistoryLength",1),
         "min_age":("minPwdAge",-864000000000), "max_age":("maxPwdAge",-864000000000),
         "duration":("lockoutDuration",-600000000), "window":("lockOutObservationWindow",-600000000),
         "threshold":("lockoutThreshold",1)}
NEVER = -9223372036854775808
INHERITED = sec.SEC_ACE_FLAG_INHERITED_ACE
PROTECTED = sec.SEC_DESC_DACL_PROTECTED


def rules(d):
    row = d.read(d.base, ["uSNChanged","pwdProperties", *[name for name, _ in RULES.values()]])
    props = int(val(row, "pwdProperties", "0"))
    settings = dict(complexity=bool(props & 1))
    for key, (name, factor) in RULES.items():
        raw = int(val(row, name, "0"))
        settings[key] = 0 if raw == NEVER else raw // factor
    return dict(values=settings, version=int(val(row, "uSNChanged")), reversible=bool(props & 16)), props


def policy(d, cmd):
    if cmd["confirmation"] != d.info.realm:
        raise Problem("confirm")
    old, flags = rules(d)
    if cmd["version"] != old["version"]:
        raise Problem("stale")
    v = cmd["rules"]
    if (not v or v["max_age"] and v["min_age"] >= v["max_age"]
            or v["duration"] and v["duration"] < v["window"]):
        raise Problem("invalid")
    changes = {}
    for key, (field, factor) in RULES.items():
        if v[key] != old["values"][key]:
            number = v[key] * factor
            if key in ("max_age", "duration") and not number:
                number = NEVER
            changes[field] = str(number)
    if v["complexity"] != old["values"]["complexity"]:
        changes["pwdProperties"] = str(flags ^ 1)
    d.modify(d.base, changes)
    return {"id":"policy"}


def ace_for(d, template, trustee):
    if template not in TEMPLATES:
        raise Problem("invalid")
    return sec.descriptor.from_sddl(f"D:({TEMPLATES[template]}{trustee})", d.sd.domain_sid).dacl.aces[0]


def serialize(d, ace):
    who = str(ace.trustee)
    allow = ace.type in (0, 5)
    inherited = bool(ace.flags & INHERITED)
    template = ""
    if allow and not inherited and who.startswith(d.domain + "-") and int(who.rsplit("-",1)[1]) >= 1000:
        template = next((name for name in TEMPLATES if ace == ace_for(d, name, who)), "")
    mask = ace.access_mask
    rights = [r for key,r in RIGHTS.items() if mask & key]
    if mask & 0xf01ff == 0xf01ff:
        rights = ["Полный доступ"]
    scope = ("Только потомки" if ace.flags & 8 else "Объект и потомки" if ace.flags & 3 else "Этот объект")
    broad = (who in BROAD or who == d.domain + "-513") and allow and bool(mask & 0xD016B)
    return dict(id=hashlib.sha256(ndr_pack(ace)).hexdigest(), sid=who, mask=mask, inherited=inherited,
                effect="allow" if allow else "deny" if ace.type in (1, 6) else "other",
                rights=", ".join(rights) or hex(mask), scope=scope, template=template, broad=broad,
                sddl=ace.as_sddl(d.sd.domain_sid))


def access(d, sd, subject):
    """DACL estimate for generic object rights, never a substitute for server enforcement."""
    user = d.get(subject, {"user"})
    groups = d.read(user.dn, ["tokenGroups"])
    if "tokenGroups" not in groups:
        raise Problem("missing")
    sids = [sec.dom_sid(sid(user)), sec.dom_sid("S-1-1-0"), sec.dom_sid("S-1-5-11")]
    sids += [ndr_unpack(sec.dom_sid, raw) for raw in groups["tokenGroups"]]
    token = sec.token()
    token.num_sids = len(sids)
    token.sids = sids
    result = {}
    for mask, label in RIGHTS.items():
        if mask in (8, 256):
            continue
        try:
            checks.access_check(sd, token, mask)
            result[label] = True
        except NTSTATUSError as e:
            if e.args[0] != 0xc0000022:
                raise
            result[label] = False
    return dict(name=val(user, "sAMAccountName"), rights=result)


def privileged(d):
    ids = [f"S-1-5-32-{rid}" for rid in (544, 548, 549, 550, 551)]
    ids.extend(f"{d.domain}-{rid}" for rid in (512, 518, 519, 520, 526, 527))
    filters = "".join(f"(objectSid={x})" for x in ids)
    rows = d.search(d.base, f"(&(objectClass=group)(|{filters}(sAMAccountName=DnsAdmins)))",
                    ["name", "objectGUID", "objectSid", "member","description"])
    items = []
    for r in rows:
        key = next((k for k in r.keys() if k.lower().startswith("member;range=")), "member")
        members = [x.decode() for x in r.get(key, [])]
        items.append(dict(id=guid(r), sid=sid(r), name=val(r, "name"), members=members,
                          count=str(len(members)) + ("+" if key != "member" and not key.endswith("-*") else ""),
                          description=val(r, "description")))
    return sorted(items, key=lambda x:x["name"].casefold())


def inheritance(d, row, sd, cmd):
    if cmd["confirmation"] != val(row, "name") or cmd["inheriting"] is None:
        raise Problem("confirm")
    enable = cmd["inheriting"]
    if enable == (not bool(sd.type & PROTECTED)):
        raise Problem("stale")
    if enable:
        sd.type &= ~PROTECTED
    else:
        # Preserve current grants and denials as explicit ACEs, including administrative access.
        for ace in ndr_deepcopy(sd.dacl).aces:
            if ace.flags & INHERITED:
                sd.dacl_del_ace(ace)
                ace.flags &= ~INHERITED
                if ace not in sd.dacl.aces:
                    sd.dacl_add(ace)
        sd.type |= PROTECTED
    version(d.read(row.dn, ["uSNChanged"]), cmd["version"])
    d.sd.modify_sd_on_dn(row.dn, sd, controls=["sd_flags:1:4"])


def run(d, cmd):
    manage = cmd["op"] == "manage"
    if manage and cmd["action"] == "policy":
        return policy(d, cmd)
    uid = cmd["object_id"]
    if not uid and manage:
        raise Problem("invalid")
    row = (d.get(uid, {"ou","root","container","user","group","computer"})
           if uid else d.read(d.base, ["objectGUID","objectClass","name","uSNChanged","whenCreated","whenChanged"]))
    sd = d.sd.read_sd_on_dn(row.dn, controls=["sd_flags:1:7"])
    if not sd.dacl:
        raise Problem("forbidden")
    entries = [serialize(d, a) for a in sd.dacl.aces]
    mutable = kind_of(row) == "ou" and not d.protected(row)
    if not manage:
        if cmd.get("subject"):
            return access(d, sd, cmd["subject"])
        info = dict(id=guid(row), name=val(row, "name"), dn=str(row.dn), parent=str(row.dn.parent()),
                    created=val(row, "whenCreated"), changed=val(row, "whenChanged"), kind=kind_of(row),
                    owner=str(sd.owner_sid), group=str(sd.group_sid), version=int(val(row, "uSNChanged")),
                    inheriting=not bool(sd.type & PROTECTED), editable=mutable)
        return dict(object=info, items=entries, groups=privileged(d), policy=rules(d)[0], checked=now().isoformat())
    if not mutable:
        raise Problem("forbidden")
    version(row, cmd["version"])
    action = cmd["action"]
    if action == "inherit":
        inheritance(d, row, sd, cmd)
    else:
        remove, add = [], []
        if action in ("change", "remove"):
            pair = next(((a, item) for a,item in zip(sd.dacl.aces, entries) if item["id"] == cmd["entry"]), None)
            if not pair or not pair[1]["template"]:
                raise Problem("forbidden")
            remove = [pair[0]]
        if action in ("grant", "change"):
            target = d.get(cmd["subject"], {"user","group"})
            if (not sid(target).startswith(d.domain + "-") or d.protected(target) or
                    kind_of(target) == "group" and not int(val(target,"groupType")) & 0x80000000):
                raise Problem("forbidden")
            ace = ace_for(d, cmd["permission"], sid(target))
            if ace in sd.dacl.aces:
                raise Problem("duplicate")
            add = [ace]
        version(d.read(row.dn, ["uSNChanged"]), cmd["version"])
        ignored = d.sd.update_aces_in_dacl(row.dn, del_aces=remove, add_aces=add)
        if ignored and any(ignored):
            raise Problem("partial")
    return {"id":guid(row)}
