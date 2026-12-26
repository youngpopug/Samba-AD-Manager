"""Manage only SADM's private, self-signed certificate. Never alter a supplied chain."""
from ipaddress import ip_address
import json
import logging
import os
from pathlib import Path
import re
import shutil
import socket
import ssl
import subprocess
import tempfile


def local_ips(host):
    bind = os.getenv("SADM_BIND", "0.0.0.0")
    try:
        addr = ip_address(bind)
        if not addr.is_unspecified:
            return {str(addr)}
    except ValueError:
        pass
    ip = shutil.which("ip", path="/usr/sbin:/usr/bin:/sbin:/bin")
    if ip:
        data = subprocess.check_output([ip, "-j", "address", "show", "up"], timeout=8)
        candidates = [a["local"] for interface in json.loads(data)
                      for a in interface.get("addr_info", [])
                      if a.get("scope") == "global" and not a.get("temporary")
                      and not a.get("tentative") and not a.get("deprecated")]
    else:
        candidates = []
        for name in (socket.gethostname(), host):
            try:
                candidates.extend(r[4][0] for r in socket.getaddrinfo(name, None))
            except socket.gaierror:
                continue
    return {str(a) for a in map(ip_address, candidates)
            if not (a.is_loopback or a.is_link_local or a.is_unspecified or a.is_multicast)}


def tls_files(host):
    cert, key = os.getenv("SADM_CERT"), os.getenv("SADM_KEY")
    if cert or key:
        if not (cert and key):
            raise RuntimeError("Set both SADM_CERT and SADM_KEY")
        return cert, key
    path = Path(os.environ["STATE_DIRECTORY"])
    crt, pem = path / "server.crt", path / "server.key"
    if not re.fullmatch(r"[a-zA-Z0-9._-]{1,253}", host):
        raise ValueError("Invalid DNS name")
    ips = local_ips(host)
    if not ips:
        logging.warning("No routable IP addresses found, check the network and restart SADM")
    if crt.exists():
        if not pem.exists():
            raise RuntimeError("Missing server.key")
        old = subprocess.check_output(["openssl", "x509", "-in", str(crt), "-noout",
                                       "-ext", "subjectAltName"], text=True)
        old_ips = {str(ip_address(v)) for v in re.findall(r"IP Address:([0-9a-fA-F.:]+)", old)}
        valid = subprocess.run(["openssl", "x509", "-in", str(crt), "-noout", "-checkend", "0"],
                               capture_output=True).returncode == 0
        if valid and host in re.findall(r"DNS:([^,\s]+)", old) and (not ips or ips == old_ips):
            return str(crt), str(pem)
    names = ",".join(["DNS:" + host] + ["IP:" + v for v in sorted(ips)])
    with tempfile.TemporaryDirectory(dir=path) as temp:
        new, private = Path(temp) / "server.crt", Path(temp) / "server.key"
        key_args = (["-key", str(pem)] if pem.exists() else
                    ["-newkey", "rsa:3072", "-noenc", "-keyout", str(private)])
        subprocess.run(["openssl", "req", "-new", "-x509", *key_args, "-days", "365",
                        "-sha256", "-subj", f"/CN={host}", "-addext", "subjectAltName=" + names,
                        "-addext", "basicConstraints=critical,CA:FALSE",
                        "-addext", "keyUsage=critical,digitalSignature,keyEncipherment",
                        "-addext", "extendedKeyUsage=serverAuth", "-out", str(new)],
                       check=True, stderr=subprocess.PIPE, timeout=45)
        ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER).load_cert_chain(new, pem if pem.exists() else private)
        if private.exists():
            private.chmod(0o600)
            private.replace(pem)
        new.replace(crt)
    logging.warning("Issued TLS certificate for %s. Verify and distribute the new server.crt", names)
    return str(crt), str(pem)
