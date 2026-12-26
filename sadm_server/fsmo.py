"""One FSMO operation on an authenticated writable DC selected from this partition."""
from concurrent.futures import ThreadPoolExecutor
import io
import re

import ldb
from samba.dcerpc import drsblobs
from samba.ndr import ndr_unpack
from samba.netcmd import CommandError, fsmo
from samba.samdb import SamDB

from .directory import Problem, stamp, val
from .infrastructure import role_dns, topology, version
from .metrics import now, probe

NAMES = {"PDC":"pdc", "RID":"rid", "Infrastructure":"infrastructure",
         "Schema":"schema", "Domain Naming":"naming"}


def assigned(row):
    # fSMORoleOwner, 1.2.840.113556.1.4.369 (AD prefix 9).
    if "replPropertyMetaData" in row:
        blob = ndr_unpack(drsblobs.replPropertyMetaDataBlob, row["replPropertyMetaData"][0])
        for attr in blob.ctr.array:
            if attr.attid == 0x90171:
                return stamp(attr.originating_change_time)
    return ""


def inventory(d):
    nodes = list(topology(d).values())
    suffix = "." + d.info.realm.lower()
    def reachable(item):
        host = item["host"]
        if not re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+", host):
            return None
        return probe(host, 389, d.info.realm)

    with ThreadPoolExecutor(8) as pool:
        for node, ms in zip(nodes, pool.map(reachable, nodes)):
            node["ms"] = ms
            node["writable"] = (not node["readonly"] and node["host"].endswith(suffix)
                                and "." not in node["host"][:-len(suffix)])
    items = []
    for key, dn in role_dns(d).items():
        row = d.read(dn, ["fSMORoleOwner", "uSNChanged", "replPropertyMetaData"])
        owner = val(row, "fSMORoleOwner")
        node = next((x for x in nodes if x["ntds"].casefold() == owner.casefold()), None)
        items.append(dict(id=key, owner=node["id"] if node else "", host=node["host"] if node else "",
                          site=node["site"] if node else "", dn=owner, assigned=assigned(row),
                          version=int(val(row, "uSNChanged")),
                          status="error" if not node or node["readonly"] else
                          "warn" if node["ms"] is None else "ok"))
    return dict(items=items, nodes=nodes, checked=now().isoformat())


def run(d, cmd):
    data = inventory(d)
    if cmd["op"] == "inspect":
        return data
    key = cmd["role"]
    role = next(x for x in data["items"] if x["id"] == key)
    if role["owner"] != cmd["owner"] or role["version"] != cmd["version"]:
        raise Problem("stale")
    dest = next((n for n in data["nodes"] if n["id"] == cmd["target"]), None)
    if not dest or not dest["writable"] or dest["ms"] is None or dest["id"] == role["owner"]:
        raise Problem("bad_target")
    seize = cmd["action"] == "seize"
    expected = ("SEIZE" if seize else "TRANSFER") + " " + key + " " + dest["host"]
    if cmd["confirmation"] != expected:
        raise Problem("confirm")
    if seize and (not cmd["retired"] or role["status"] != "warn" or not dest["local"]):
        raise Problem("seize_blocked")
    if not seize and role["status"] != "ok":
        raise Problem("offline")
    db = d.db if dest["local"] else SamDB(url="ldap://" + dest["host"], lp=d.lp, credentials=d.creds)
    if (str(db.get_dsServiceName()).casefold() != dest["ntds"].casefold()
            or str(db.get_default_basedn()).casefold() != str(d.base).casefold()):
        raise Problem("bad_target")
    dn = role_dns(d)[key]
    def owner():
        res = db.search(base=dn, scope=ldb.SCOPE_BASE, attrs=["fSMORoleOwner"])
        return val(res[0], "fSMORoleOwner").casefold()
    if owner() != role["dn"].casefold():
        raise Problem("stale")
    version(d.read(dn, ["uSNChanged"]), cmd["version"])
    try:
        if seize:
            # Never fall back to seizure after an unsuccessful transfer.
            ok = fsmo.cmd_fsmo_seize(outf=io.StringIO()).seize_role(NAMES[key], db, force=True)
        else:
            ok = fsmo.transfer_role(io.StringIO(), NAMES[key], db)
    except CommandError:
        raise Problem("role_failed") from None
    if not ok or owner() != dest["ntds"].casefold():
        raise Problem("role_failed")
    return {"id":key, "host":dest["host"]}
