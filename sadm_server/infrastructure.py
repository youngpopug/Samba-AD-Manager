"""Authenticated domain health, controller inventory and replication."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from datetime import timedelta
import hashlib
import io
import socket
import os
import time
from types import SimpleNamespace
from uuid import UUID

import ldb
from samba import drs_utils
from samba.dcerpc import drsuapi

from .directory import Problem, val, guid, stamp
from .metrics import now, uptime, changed_hours, clock_status, probe


def options(d):
    return dict(sambaopts=SimpleNamespace(get_loadparm=lambda: d.lp),
                credopts=SimpleNamespace(get_credentials=lambda *a, **k: d.creds))


def version(row, expected):
    if int(val(row, "uSNChanged")) != expected:
        raise Problem("stale")


def config(d):
    return str(d.db.get_config_basedn())


def role_dns(d):
    cfg = config(d)
    dns = {"PDC": str(d.base), "RID": "CN=RID Manager$,CN=System," + str(d.base),
           "Infrastructure": "CN=Infrastructure," + str(d.base),
           "Schema": "CN=Schema," + cfg, "Domain Naming": "CN=Partitions," + cfg}
    return dns


def roles(d):
    return {role: val(d.read(dn, ["fSMORoleOwner"]), "fSMORoleOwner") for role, dn in role_dns(d).items()}


def topology(d):
    sites = "CN=Sites," + config(d)
    nodes = {}
    for r in d.search(sites, "(objectClass=nTDSDSA)", ["objectGUID", "options", "msDS-isRODC"]):
        server = d.read(r.dn.parent(), ["name", "dNSHostName", "description", "uSNChanged", "objectGUID"])
        host = val(server, "dNSHostName").lower()
        nodes[guid(r)] = dict(id=guid(server), name=val(server, "name"), host=host,
                              site=r.dn.get_component_value(3), ntds=str(r.dn),
                              local=host == d.info.controller, description=val(server, "description"),
                              version=int(val(server, "uSNChanged")), gc=bool(int(val(r, "options", "0")) & 1),
                              readonly=val(r, "msDS-isRODC") == "TRUE")
    return nodes


def rpc(d):
    return drs_utils.drsuapi_connect(d.info.controller, d.lp, d.creds)[:2]


def neighbors(conn, handle, nodes):
    req = drsuapi.DsReplicaGetInfoRequest1()
    req.info_type = drsuapi.DRSUAPI_DS_REPLICA_INFO_NEIGHBORS
    _, info = conn.DsReplicaGetInfo(handle, 1, req)
    links = []
    for n in info.array:
        uid, nc = str(n.source_dsa_obj_guid).lower(), str(n.naming_context_dn)
        node = nodes.get(uid)
        links.append(dict(id=hashlib.sha256((uid + "\n" + nc).encode()).hexdigest(),
                          uid=uid, name=node["host"] if node else str(n.source_dsa_obj_dn),
                          sync=bool(node and not node["local"]), nc=nc, success=stamp(n.last_success),
                          attempt=stamp(n.last_attempt), failures=int(n.consecutive_sync_failures),
                          code=int(n.result_last_attempt[0]), result=str(n.result_last_attempt[1])))
    return links


def replication(d, nodes):
    try:
        links = neighbors(*rpc(d), nodes)
    except (RuntimeError, drs_utils.drsException, OSError):
        return dict(links=[], status="error", note="Нет ответа DRS RPC. Проверьте Kerberos, RPC и права.")
    failed = sum(bool(x["failures"] or x["code"] or not x["sync"]) for x in links)
    if failed:
        status, note = "error", f"Связей с ошибками — {failed} из {len(links)}"
    elif not links:
        status = "neutral" if len(nodes) == 1 else "warn"
        note = "Единственный контроллер" if status == "neutral" else "Нет входящих связей DRS"
    elif any(not x["success"] for x in links):
        status, note = "warn", "Не все разделы синхронизированы"
    else:
        status, note = "ok", f"Входящих связей без ошибок — {len(links)}"
    return dict(links=links, status=status, note=note)


def site_links(d):
    return d.search("CN=Inter-Site Transports,CN=Sites," + config(d), "(objectClass=siteLink)",
                    ["name", "objectGUID", "replInterval", "uSNChanged", "siteList"])


def manage_replication(d, cmd):
    if cmd["action"] == "interval":
        for row in site_links(d):
            if guid(row) == cmd["site_link"] and cmd["minutes"]:
                version(row, cmd["version"])
                d.modify(row.dn, {"replInterval": str(cmd["minutes"])})
                return {"id": guid(row)}
        raise Problem("missing")
    conn, handle = rpc(d)
    if cmd["action"] == "kcc":
        conn.DsExecuteKCC(handle, 1, drsuapi.DsExecuteKCC1())
        return {"id": d.info.controller}
    # Neither a source address nor an NC can be supplied by a caller.
    for link in neighbors(conn, handle, topology(d)):
        if link["sync"] and link["id"] == cmd["connection"]:
            drs_utils.sendDsReplicaSync(conn, handle, UUID(link["uid"]).bytes_le,
                                        link["nc"], drsuapi.DRSUAPI_DRS_ASYNC_OP)
            return {"id": link["id"]}
    raise Problem("stale")


def manage_controller(d, cmd):
    for item in topology(d).values():
        if item["id"] == cmd["controller"]:
            if cmd["version"] != item["version"]:
                raise Problem("stale")
            d.modify(ldb.Dn(d.db, item["ntds"]).parent(), {"description": cmd["description"]})
            return {"id": item["id"]}
    raise Problem("missing")


def services(d, repl, selected):
    started = time.monotonic()
    root = d.read("", ["defaultNamingContext", "domainFunctionality"])
    elapsed = round(1000 * (time.monotonic() - started), 1)
    data = [dict(name="LDAP", status="ok", note=val(root, "defaultNamingContext"), ms=elapsed)]
    if "ldap" not in selected:
        data.clear()
    ports = {"Kerberos": 88, "SMB": 445} if "service" in selected else {}
    if "dns" in selected:
        ports["DNS"] = 53
    with ThreadPoolExecutor(3) as pool:
        jobs = {k: pool.submit(probe, d.info.controller, v, d.info.realm) for k, v in ports.items()}
        for name, job in jobs.items():
            ms = job.result()
            data.append(dict(name=name, status="ok" if ms is not None else "error", ms=ms,
                             note="Запрос SOA домена · TCP 53" if name == "DNS" else f"TCP {ports[name]}"))
    if "policy" in selected:
        started = time.monotonic()
        try:
            from .policies import sysvol
            sysvol(d).list(d.info.realm.lower() + "\\Policies")
            result = "ok"
        except Exception:
            result = "error"
        data.append(dict(name="SYSVOL", status=result, note="Чтение каталога Policies по SMB",
                         ms=round(1000 * (time.monotonic() - started), 1)))
    if "replica" in selected:
        data.append(dict(name="Репликация", status=repl["status"], note=repl["note"], ms=None))
    return data, val(root, "domainFunctionality")


def address(host):
    try:
        return ", ".join(sorted(set(a[4][0] for a in socket.getaddrinfo(host, 389, type=socket.SOCK_STREAM))))
    except OSError:
        return ""


def reachability(host):
    addresses = address(host) if host else ""
    return addresses, probe(host, 389, "") if addresses else None


def inventory(d, nodes, owners):
    # Only network probes run in parallel. Samba handles stay on the worker thread.
    with ThreadPoolExecutor(8) as pool:
        tests = list(pool.map(reachability, (n["host"] for n in nodes.values())))
    for item, (addresses, latency) in zip(nodes.values(), tests):
        item["roles"] = [k for k, v in owners.items() if v.lower() == item["ntds"].lower()]
        host = item["host"]
        item["ip"], item["ms"] = addresses, latency
        item["software"] = d.info.samba_version if item["local"] else ""
        if host and not item["local"]:
            rows = d.db.search(base=d.base, expression=f"(&(objectClass=computer)(dNSHostName={ldb.binary_encode(host)}))",
                               attrs=["operatingSystem", "operatingSystemVersion"])
            if len(rows):
                item["software"] = " ".join(val(rows[0], k) for k in ("operatingSystem", "operatingSystemVersion"))
    return sorted(nodes.values(), key=lambda c: (not c["local"], c["host"]))


def inspect(d, section, checks=None):
    selected = set(checks or ("dc", "service", "ldap", "dns", "policy", "system", "replica", "fsmo"))
    started, end = time.monotonic(), now()
    nodes = topology(d) if selected & {"dc", "replica", "fsmo"} else {}
    repl = replication(d, nodes) if "replica" in selected else {}
    out = dict(controller=d.info.controller, checked=end.isoformat(), replication=repl,
               uptime=uptime(), count=len(nodes))
    if section == "replication":
        out["sites"] = [dict(id=guid(row), name=val(row, "name"), minutes=int(val(row, "replInterval", "180")),
                             version=int(val(row, "uSNChanged")), sites=[b.decode() for b in row.get("siteList", [])])
                        for row in site_links(d)]
        out["nodes"] = list(nodes.values())
        return out
    out["services"], level = services(d, repl, selected)
    out["level"] = {"0":"2000", "1":"2003 interim", "2":"2003", "3":"2008", "4":"2008 R2",
                    "5":"2012", "6":"2012 R2", "7":"2016", "10":"2025"}.get(level, level)
    if section == "overview":
        since = (end - timedelta(days=1)).strftime("%Y%m%d%H%M%S.0Z")
        rows = d.search(d.base, f"(whenChanged>={since})", ["whenChanged"])
        out["activity"] = changed_hours((val(r, "whenChanged") for r in rows), end)
        return out
    owners = roles(d) if "fsmo" in selected else {}
    if section == "controllers":
        out["items"] = inventory(d, nodes, owners)
        out["roles"] = owners
        return out
    results = [dict(group="Службы", **s) for s in out["services"]]

    def check(group, name, ok, note, failure="warn"):
        results.append(dict(group=group, name=name, status="ok" if ok else failure, note=note, ms=None))

    if "system" in selected:
        sync = clock_status()
        check("Система", "Синхронизация времени", sync, {True:"NTP синхронизирован", False:"Проверьте службу NTP",
              None:"Состояние недоступно. Проверьте timedatectl на сервере."}[sync])
    if "dns" in selected:
        ips = address(d.info.controller)
        check("Сеть", "Разрешение имени DC", ips, ips or "Проверьте DNS и /etc/hosts", "error")
    for item in nodes.values():
        if "dc" in selected and item["host"]:
            ms = probe(item["host"], 389, d.info.realm)
            check("Сеть", "LDAP · " + item["host"], ms is not None, "TCP 389", "error")
    if "fsmo" in selected:
        missing = [k for k, v in owners.items() if v.lower() not in {x["ntds"].lower() for x in nodes.values()}]
        check("Каталог", "Владельцы FSMO", not missing, ", ".join(missing) or "Назначены все 5 ролей", "error")
    if "policy" in selected:
        try:
            from .policies import policies, sysvol, gpt_version
            items = policies(d)
            smb = sysvol(d)
            sample = items[:50]
            bad = sum(gpt_version(d, smb, x["guid"]) != x["number"] for x in sample)
            check("Каталог", "Версии GPO в AD и SYSVOL", sample and not bad,
                  f"Проверено {len(sample)} из {len(items)} · расхождений {bad}")
        except Exception:
            check("Каталог", "Версии GPO в AD и SYSVOL", False, "Проверьте доступ к GPT.INI")
    if "ldap" in selected:
        try:
            base = d.read(d.base, ["objectGUID", "objectSid"])
            check("Каталог", "Чтение базы AD", bool(base.get("objectGUID") and base.get("objectSid")),
                  "Чтение идентификаторов корня домена по LDAP", "error")
        except Exception:
            check("Каталог", "Чтение базы AD", False, "Нет доступа к корню домена", "error")
    if "system" in selected and hasattr(os, "getloadavg"):
        load, cores = os.getloadavg()[0], os.cpu_count() or 1
        check("Система", "Нагрузка CPU", load <= cores, f"За минуту {load:.2f} · логических ядер {cores}")
    out.update(items=results, duration=round(time.monotonic()-started, 2))
    return out


def dispatch(d, cmd):
    # Samba's Python command helpers sometimes print on stdout. Keep IPC exclusively JSON.
    with redirect_stdout(io.StringIO()):
        section = cmd["kind"]
        if section == "fsmo":
            from .fsmo import run
            return run(d, cmd)
        if section == "security":
            from .security import run
            return run(d, cmd)
        if section == "backups":
            from .backup_rpc import run
            return run(d, cmd)
        if section == "policies":
            from .policies import run
            return run(d, cmd)
        if section == "dns":
            from .dns import run
            return run(d, cmd)
        if cmd["op"] == "inspect":
            return inspect(d, section, cmd.get("checks"))
        return {"controllers": manage_controller, "replication": manage_replication}[section](d, cmd)
