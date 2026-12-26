"""Read AD-integrated DNS partitions and make changes through Samba DNS RPC."""
import hashlib
from ipaddress import ip_address
import re
import shlex

import ldb
from samba import dnsserver as records
from samba.dcerpc import dnsserver, dnsp
from samba.ndr import ndr_unpack
from samba.netcmd import dns as netdns

from .directory import Problem, val
from .infrastructure import options, version

TYPES = {1:"A", 2:"NS", 5:"CNAME", 6:"SOA", 12:"PTR", 15:"MX", 16:"TXT", 28:"AAAA", 33:"SRV"}
ROOT = "rootdnsservers"


def domain(value, relative=False):
    key = value.lower().removesuffix(".")
    if relative and key in ("@", "*"):
        return key
    if not key or len(key) > 253 or not all(
        re.fullmatch(r"[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?", s)
        for s in key.split(".")
    ):
        raise Problem("invalid")
    return key


def zones(d):
    root = d.read("", ["namingContexts", "rootDomainNamingContext"])
    forest = val(root, "rootDomainNamingContext")
    sources = {"DC=DomainDnsZones," + str(d.base), "DC=ForestDnsZones," + forest}
    result = {}
    for value in root["namingContexts"]:
        base = value.decode()
        if base.lower() not in {s.lower() for s in sources}:
            continue
        for row in d.search(base, "(objectClass=dnsZone)", ["name", "uSNChanged", "whenChanged"]):
            key = val(row, "name").lower()
            if key in result:
                raise Problem("duplicate")
            result[key] = row
    return result


def display(t, data):
    if t == "SRV":
        return f"{data.nameTarget} {data.wPort} {data.wPriority} {data.wWeight}"
    if t == "MX":
        return f"{data.nameTarget} {data.wPriority}"
    if t == "SOA":
        return f"{data.mname} {data.rname} {data.serial} {data.refresh} {data.retry} {data.expire} {data.minimum}"
    if t == "TXT":
        return data.str[0] if data.count == 1 else shlex.join(data.str)
    return data if isinstance(data, str) else "Только чтение"


def read_records(d, zone, name=""):
    match = "(name=" + ldb.binary_encode(name) + ")" if name else ""
    expr = f"(&(objectClass=dnsNode)(!(dNSTombstoned=TRUE)){match})"
    for row in d.search(zone.dn, expr, ["name", "dnsRecord", "whenChanged", "whenCreated", "uSNChanged"], ldb.SCOPE_ONELEVEL):
        owner = val(row, "name")
        for raw in row.get("dnsRecord", []):
            record = ndr_unpack(dnsp.DnssrvRpcRecord, raw)
            if not record.wType:
                continue
            kind = TYPES.get(record.wType, f"TYPE{record.wType}")
            editable = (record.wType in TYPES and kind != "SOA" and
                        not (kind == "NS" and owner == "@") and
                        not (kind == "TXT" and record.data.count != 1) and val(zone, "name").lower() != ROOT)
            digest = hashlib.sha256(str(row.dn).lower().encode() + b"\0" + raw).hexdigest()
            yield dict(id=digest, name=owner, record=kind,
                       value=display(kind, record.data), ttl=int(record.dwTtlSeconds), editable=editable,
                       created=val(row, "whenCreated"), changed=val(row, "whenChanged"), version=int(val(row, "uSNChanged")))


def normalized(t, value):
    if not value or not value.isprintable():
        raise Problem("invalid")
    if t == "TXT":
        if len(value.encode()) > 255:
            raise Problem("invalid")
        return shlex.quote(value)
    try:
        if t in ("A", "AAAA"):
            addr = ip_address(value)
            if "%" in value or addr.version != (4 if t == "A" else 6):
                raise ValueError
            return str(addr)
        host, *parts = value.split()
        if len(parts) != {"MX":1, "SRV":3}.get(t, 0) or any(not 0 <= int(x) <= 65535 for x in parts):
            raise ValueError
        return " ".join([domain(host), *parts])
    except ValueError:
        raise Problem("invalid") from None


def update(d, zone, row, cmd):
    name, kind, action = domain(cmd["name"], True), cmd["record"], cmd["action"]
    if len(zone + "." + name) > 253 or (kind == "NS" and name == "@"):
        raise Problem("invalid")
    existing = list(read_records(d, row, name))
    old = new = None
    host = d.info.controller
    conn = dnsserver.dnsserver("ncacn_ip_tcp:" + host + "[seal]", d.lp, d.creds)
    if action != "add":
        prev = next((r for r in existing if r["id"] == cmd["previous"] and r["record"] == kind), None)
        if not prev or prev["version"] != cmd["version"]:
            raise Problem("stale")
        if not prev["editable"]:
            raise Problem("forbidden")
        match = records.dns_record_match(conn, host, zone, name, records.flag_from_string(kind),
                                         normalized(kind, prev["value"]))
        if not match or match.dwTtlSeconds != prev["ttl"]:
            raise Problem("stale")
        old = dnsserver.DNS_RPC_RECORD_BUF()
        old.rec = match
    if action != "delete":
        value = normalized(kind, cmd["value"])
        if any(x["record"] == kind and x["value"] == cmd["value"] and
               (not old or x["id"] != cmd["previous"]) for x in existing):
            raise Problem("duplicate")
        new = dnsserver.DNS_RPC_RECORD_BUF()
        obj = records.record_from_string(kind, value)
        if old:
            obj.dwFlags, obj.dwSerial, obj.dwTimeStamp = match.dwFlags, match.dwSerial, match.dwTimeStamp
        obj.dwTtlSeconds = cmd["ttl"]
        new.rec = obj
    conn.DnssrvUpdateRecord2(dnsserver.DNS_CLIENT_VERSION_LONGHORN, 0, host, zone, name, new, old)


def conditional(d):
    """Only DNS zones actually reported by the authenticated server."""
    host = d.info.controller
    try:
        rpc = dnsserver.dnsserver("ncacn_ip_tcp:" + host + "[seal]", d.lp, d.creds)
        client = dnsserver.DNS_CLIENT_VERSION_LONGHORN
        _, result = rpc.DnssrvComplexOperation2(client, 0, host, None, "EnumZones",
                                               dnsserver.DNSSRV_TYPEID_DWORD, dnsserver.DNS_ZONE_REQUEST_DS)
        data = []
        for zone in result.ZoneArray:
            if zone.ZoneType == dnsp.DNS_ZONE_TYPE_FORWARDER:
                _, info = rpc.DnssrvQuery2(client, 0, host, zone.pszZoneName, "ZoneInfo")
                data.append(dict(zone=zone.pszZoneName, servers=netdns.dns_addr_array_string(info.aipMasters)))
        return data
    except (RuntimeError, AttributeError, TypeError):
        return None


def run(d, cmd):
    lookup = zones(d)
    zone = domain(cmd["zone"]) if cmd["zone"] else d.info.realm.lower()
    row = lookup.get(zone)
    if cmd["op"] == "inspect":
        if row is None and cmd["zone"]:
            raise Problem("missing")
        items = [dict(name=k, partition=r.dn.parent().parent().get_rdn_value(),
                      version=int(val(r, "uSNChanged")), changed=val(r, "whenChanged"),
                      protected=k in (ROOT, d.info.realm.lower()) or k.startswith("_msdcs."))
                 for k, r in sorted(lookup.items())]
        return dict(zone=zone if row is not None else "", zones=items,
                    items=list(read_records(d, row)) if row is not None else [],
                    forwarders=d.lp.get("dns forwarder") or "", controller=d.info.controller,
                    conditional=conditional(d))
    action = cmd["action"]
    if zone == ROOT:
        raise Problem("forbidden")
    if action == "zone_create":
        if row is not None:
            raise Problem("duplicate")
        netdns.cmd_zonecreate().run(d.info.controller, zone, "LONGHORN", "domain", **options(d))
    elif row is None:
        raise Problem("missing")
    elif action == "zone_delete":
        if zone == d.info.realm.lower() or zone.startswith("_msdcs."):
            raise Problem("forbidden")
        version(row, cmd["version"])
        if any(x["name"] != "@" or x["record"] not in ("SOA", "NS") for x in read_records(d, row)):
            raise Problem("zone_not_empty")
        netdns.cmd_zonedelete().run(d.info.controller, zone, **options(d))
    else:
        update(d, zone, row, cmd)
    return {"id": zone}
