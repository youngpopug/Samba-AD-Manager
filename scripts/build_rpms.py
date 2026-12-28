"""Build SADM RPMs for RED OS 8 (default) or Fedora 44."""
import argparse
import hashlib
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "SADM"
NAME = "samba-ad-manager-0.5.1"


def build(fedora=False):
    dest = OUT / "Fedora44" / "0.5.1" if fedora else OUT
    dist = ".fc44" if fedora else ".red80"
    dest.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="sadm-", dir="/tmp") as tmp:
        top = Path(tmp)
        sources = top / "SOURCES"
        sources.mkdir()
        with tarfile.open(sources / (NAME + ".tar.gz"), "w:gz") as tgz:
            for pattern in ("sadm_client/*.py", "sadm_server/*.py", "sadm_client/assets/*.svg",
                            "packaging/samba-ad-manager*", "packaging/server.env"):
                for file in sorted(ROOT.glob(pattern)):
                    if file.name.startswith("."):
                        continue
                    tgz.add(file, NAME + "/" + file.relative_to(ROOT).as_posix(), recursive=False)
        subprocess.run(["rpmbuild", "-bb", "--target", "noarch-linux",
                        "--define", f"dist {dist}", "--define", f"sadm_fedora {int(fedora)}",
                        "--define", "_use_weak_usergroup_deps 1",
                        "--define", f"_topdir {top}", "--define", f"_tmppath {top}", "--define", "_buildhost sadm-builder",
                        "--define", "_rpmformat 4", "--define", "_binary_payload w6.gzdio",
                        str(ROOT / "packaging/sadm.spec")], check=True)
        rpms = sorted(top.glob("RPMS/noarch/*.rpm"))
        if len(rpms) != 2:
            raise RuntimeError(f"Expected client and server packages, found {rpms}")
        with (dest / "SHA256SUMS").open("w") as sums:
            for rpm in rpms:
                subprocess.run(["rpm", "--dbpath", str(top / "db"), "-K", "--nosignature", str(rpm)], check=True)
                shutil.copyfile(rpm, dest / rpm.name)
                print(hashlib.sha256(rpm.read_bytes()).hexdigest(), " " + rpm.name, file=sums)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fedora", action="store_true", help="Target Fedora 44")
    build(parser.parse_args().fedora)
