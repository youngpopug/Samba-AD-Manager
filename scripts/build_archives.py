"""Assemble Linux packages or desktop installers and preserve other release hashes."""
import argparse
import hashlib
import os
from pathlib import Path
import re
import time
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "SADM"
VERSION = "0.5.1"
RELEASE = DIST / "releases" / VERSION
TARGETS = {
    "debian-ubuntu": ("Debian 13 / Ubuntu 26.04 LTS", DIST / "Debian-Ubuntu", f"_{VERSION}-1_all.deb"),
    "fedora44": ("Fedora 44", DIST / "Fedora44" / VERSION, f"-{VERSION}-1.fc44.noarch.rpm"),
    "redos8": ("РЕД ОС 8", DIST, f"-{VERSION}-1.red80.noarch.rpm"),
}
DESKTOP = {
    "windows-x64": ("Windows", f"Samba-AD-Manager-{VERSION}-x64.exe"),
    "macos-universal": ("macOS", f"Samba-AD-Manager-{VERSION}-universal.pkg"),
}
IMAGES = [ROOT / "sadm_client/assets/logo.svg"] + [
    DIST / "screenshots" / name for name in ("overview.png", "server.png", "login.png", "settings.png", "settings-light.png", "storage.png")]


def sums(files):
    return "".join(f"{hashlib.sha256(data).hexdigest()}  {name}\n"
                   for name, data in sorted(files.items())).encode()


def guide(system, packages):
    """Keep instructions for just one system and use local images in the ZIP."""
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    top = text[:text.index("## Скачать")].replace('<a href="#скачать">Скачать</a>', system)
    body = text[text.index("## Установка"):text.index("Если сервер уже настроен")]
    desktop = system in ("Windows", "macOS")
    if desktop:
        body += "Получите у администратора DNS-имя контроллера и открытый сертификат службы SADM.\n\n"
        start = text.index(f"### Клиент для {system}")
        body += text[start:text.index("\n##", start) + 1]
    else:
        body += text[text.index("### Подготовка пакетов Linux"):text.index("### Клиент для Windows")]
        for title, _, _ in TARGETS.values():
            if title != system:
                pattern = rf"\*\*{re.escape(title)}\*\*\n\n```bash\n[^`]+```\n\n"
                body, count = re.subn(pattern, "", body)
                if count != 2:
                    raise ValueError(f"Check README installation blocks for {title}")
        body = body.replace("Выполните **один** блок для вашей системы. ", "")
        body = body.replace("Выберите команду для системы с графическим рабочим столом. ", "")
        if "Ubuntu" not in system:
            body = body.replace(" В Ubuntu включите **Universe**.", "")
    connection = text[text.index("## Первое подключение"):text.index("## Документация")]
    platform = system if desktop else "Linux"
    for other in {"Windows", "macOS", "Linux"} - {platform}:
        connection = re.sub(rf"^\| {other} .*?\n", "", connection, flags=re.MULTILINE)
    body += connection
    text = top + body + text[text.rindex("---\n"):]
    for image in IMAGES:
        text = text.replace(image.relative_to(ROOT).as_posix(), "images/" + image.name)
    if any(name not in text for name in packages):
        raise ValueError(f"Check README package names for {system}")
    return text.encode()


def assemble(target, system, directory, suffix):
    packages = {f"samba-ad-manager-{part}{suffix}" for part in ("client", "server")}
    files = {name: (directory / name).read_bytes() for name in packages}
    expected = (directory / "SHA256SUMS").read_bytes()
    if sums(files) != expected:
        raise ValueError(f"Unexpected checksums in {directory}")
    return write_archive(target, system, files, directory / "SHA256SUMS")


def write_archive(target, system, files, source):
    instructions = guide(system, files)
    files["SHA256SUMS"] = sums(files)
    files["README.md"] = instructions
    for image in IMAGES:
        files["images/" + image.name] = image.read_bytes()

    base = f"SADM-{VERSION}-{target}"
    path = RELEASE / (base + ".zip")
    updated = max(p.stat().st_mtime for p in (ROOT / "README.md", source, *IMAGES))
    timestamp = time.gmtime(int(os.environ.get("SOURCE_DATE_EPOCH", updated)))[:6]
    temporary = path.with_suffix(".zip.tmp")
    with ZipFile(temporary, "w") as archive:
        for name, data in sorted(files.items()):
            entry = ZipInfo(f"{base}/{name}", date_time=timestamp)
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, data, compress_type=ZIP_DEFLATED, compresslevel=9)
    with ZipFile(temporary) as archive:
        if archive.testzip() is not None or any(archive.read(f"{base}/{k}") != v for k,v in files.items()):
            raise ValueError(f"ZIP verification failed for {target}")
    temporary.replace(path)
    print(path.name)
    return path


def build(desktop=None):
    RELEASE.mkdir(parents=True, exist_ok=True)
    manifest = RELEASE / "SHA256SUMS"
    hashes = {}
    if manifest.exists():
        for line in manifest.read_text().splitlines():
            checksum, name = line.split("  ", 1)
            if Path(name).name != name or not name.endswith(".zip"):
                raise ValueError(f"Unexpected release file: {name}")
            if hashlib.sha256((RELEASE / name).read_bytes()).hexdigest() != checksum:
                raise ValueError(f"Unexpected checksum for {name}")
            hashes[name] = checksum
    if desktop:
        installers = {target: (desktop / name).read_bytes() for target, (_, name) in DESKTOP.items()}
        if not installers["windows-x64"].startswith(b"MZ") or not installers["macos-universal"].startswith(b"xar!"):
            raise ValueError("Invalid installer format")
        archives = [write_archive(target, system, {name: installers[target]}, desktop / name)
                    for target, (system, name) in DESKTOP.items()]
    else:
        archives = [assemble(target, *params) for target, params in TARGETS.items()]
    hashes.update({p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in archives})
    manifest.write_text("".join(f"{digest}  {name}\n" for name, digest in sorted(hashes.items())))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--desktop", type=Path, help="directory with EXE and PKG instead of Linux packages")
    build(parser.parse_args().desktop)
