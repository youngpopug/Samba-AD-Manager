"""Build the architecture-independent client and server for Debian and Ubuntu."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "SADM" / "Debian-Ubuntu"
PACKAGING = ROOT / "packaging"
VERSION = "0.5.1-1"
DEPENDS = {
    "client": ("python3 (>= 3.11), python3-pyside6.qtcore (>= 6.6.3.1), "
               "python3-pyside6.qtgui, python3-pyside6.qtwidgets, python3-pyside6.qtsvg, "
               "qt6-qpa-plugins, qt6-svg-plugins, ca-certificates"),
    "server": ("python3 (>= 3.11), python3-samba, python3-ldb, samba-ad-dc, samba-common-bin, "
               "samba-ad-provision, tdb-tools, "
               "python3-fastapi (>= 0.114), python3-pydantic (>= 2), python3-pydantic (<< 3), "
               "python3-uvicorn (>= 0.29), openssl (>= 3), iproute2, systemd (>= 247), "
               "adduser, init-system-helpers"),
}


def install(src, dst, mode=0o644):
    dst.parent.mkdir(exist_ok=True, parents=True)
    shutil.copyfile(src, dst)
    dst.chmod(mode)


def build(part, base):
    package = "samba-ad-manager-" + part
    control = base / "DEBIAN"
    control.mkdir(parents=True)
    module = "sadm_" + part
    lib = base / "usr/lib/samba-ad-manager" / module
    for src in (ROOT / module).glob("[!.]*.py"):
        install(src, lib / src.name)
    if part == "server":
        install(ROOT / "sadm_client/schedule.py", lib / "schedule.py")
        for unit in [*PACKAGING.glob("samba-ad-manager*.service"), *PACKAGING.glob("samba-ad-manager*.socket")]:
            dst = base / "usr/lib/systemd/system" / unit.name
            install(unit, dst)
            dst.write_text(unit.read_text().replace("samba.service", "samba-ad-dc.service"))
        install(PACKAGING / "server.env", base / "etc/samba-ad-manager/server.env")
        (control / "conffiles").write_text("/etc/samba-ad-manager/server.env\n")
        for script in ("postinst", "prerm", "postrm"):
            install(PACKAGING / "debian" / script, control / script, 0o755)
        description = "Samba AD Manager HTTPS service for an existing Samba AD domain controller"
    else:
        for src in (ROOT / module / "assets").glob("[!.]*.svg"):
            install(src, lib / "assets" / src.name)
        install(ROOT / module / "assets/logo.svg", base / "usr/share/icons/hicolor/scalable/apps/samba-ad-manager.svg")
        install(PACKAGING / "samba-ad-manager.desktop", base / "usr/share/applications/samba-ad-manager.desktop")
        install(PACKAGING / "samba-ad-manager", base / "usr/bin/samba-ad-manager", 0o755)
        description = "Samba AD Manager graphical desktop client"
    files = sorted(p for p in base.rglob("*") if p.is_file() and control not in p.parents)
    size = sum((p.stat().st_size + 1023) // 1024 for p in files)
    (control / "control").write_text(
        f"Package: {package}\nVersion: {VERSION}\nArchitecture: all\nSection: admin\nPriority: optional\n"
        "Maintainer: Samba AD Manager <sadm@localhost>\n"
        f"Installed-Size: {size}\nDepends: {DEPENDS[part]}\n"
        + ("Recommends: python3-paramiko, python3-boto3\n" if part=="server" else "")
        + f"Description: {description}\n")
    (control / "md5sums").write_text("".join(
        f"{hashlib.md5(p.read_bytes(), usedforsecurity=False).hexdigest()}  {p.relative_to(base)}\n"
        for p in files if "etc" not in p.relative_to(base).parts))
    target = OUT / f"{package}_{VERSION}_all.deb"
    subprocess.run(["dpkg-deb", "--root-owner-group", "-Zxz", "--build", base, target], check=True)
    subprocess.run(["dpkg-deb", "--info", target], check=True)
    return target


if __name__ == "__main__":
    os.umask(0o022)
    OUT.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory() as work:
        packages = [build(part, Path(work) / part) for part in ("client", "server")]
    (OUT / "SHA256SUMS").write_text("".join(
        f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n" for p in packages))
