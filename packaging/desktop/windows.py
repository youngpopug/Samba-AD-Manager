"""Stage the x64 embeddable Python distribution and only the Qt modules SADM uses."""
from hashlib import sha256
from pathlib import Path
import shutil
import sys
from zipfile import ZipFile

import pefile

HERE = Path(__file__).resolve().parent
CLIENT = HERE.parents[1] / "sadm_client"
WORK = Path(sys.argv[1]).resolve()
BUILD = WORK / "win"
APP = BUILD / "app"
RUNTIME = {
    "python-3.14.11-embed-amd64.zip": "52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964",
    "pyside6_essentials-6.10.3-cp39-abi3-win_amd64.whl": "051a70e2df79cf1c012a208ad82a98e8de23ca7fe3b0f3344d07152d15705b59",
    "shiboken6-6.10.3-cp39-abi3-win_amd64.whl": "38261c88e87a1c32d1302b642b755470d2369c78af3c7d7d9e95d631f79b556c",
}


def vendor(name):
    path = WORK / "vendor" / name
    if sha256(path.read_bytes()).hexdigest() != RUNTIME[name]:
        raise ValueError(f"Unexpected SHA-256 for {path.name}")
    return ZipFile(path)


def prepare():
    APP.mkdir(parents=True)
    python, qt, shiboken = RUNTIME
    with vendor(python) as archive:
        for name in archive.namelist():
            if name not in ("python.exe", "pythonw.exe", "python.cat"):
                archive.extract(name, APP)
    with vendor(qt) as archive:
        modules = ["Core", "Gui", "Widgets", "Svg"]
        for filename in ["__init__.py", "_config.py", "pyside6.abi3.dll",
                         "plugins/platforms/qwindows.dll", "plugins/platforms/qoffscreen.dll",
                         "plugins/imageformats/qsvg.dll", "plugins/imageformats/qjpeg.dll",
                         "plugins/iconengines/qsvgicon.dll", "plugins/styles/qmodernwindowsstyle.dll",
                         "translations/qtbase_ru.qm",
                         *(f"Qt{m}.pyd" for m in modules), *(f"Qt6{m}.dll" for m in modules)]:
            archive.extract("PySide6/" + filename, APP)
        for name in archive.namelist():
            if name.startswith(("PySide6/msvcp140", "PySide6/concrt140")) and name.endswith(".dll"):
                (APP / Path(name).name).write_bytes(archive.read(name))
    with vendor(shiboken) as archive:
        for filename in ["__init__.py", "_config.py", "Shiboken.pyd", "shiboken6.abi3.dll"]:
            archive.extract("shiboken6/" + filename, APP)
    (APP / "qt.conf").write_text("[Paths]\nPrefix=PySide6\nPlugins=plugins\nTranslations=translations\n")
    for path in [*CLIENT.glob("*.py"), *CLIENT.glob("assets/*.svg")]:
        dest = APP / path.relative_to(CLIENT.parent)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, dest)
    shutil.copyfile(HERE / "entry.py", APP / "entry.py")
    shutil.copyfile(WORK / "SADM.ico", BUILD / "SADM.ico")
    (APP / "licenses").mkdir()
    for path in [WORK / "licenses/GPL-3", WORK / "licenses/LGPL-3", HERE / "NOTICE.txt"]:
        shutil.copyfile(path, APP / "licenses" / path.name)
    (APP / "LICENSE.txt").rename(APP / "licenses/Python.txt")


def verify_imports():
    binaries = {p.name.lower(): p for p in APP.rglob("*") if p.suffix in (".dll", ".pyd")}
    imports = set()
    for path in binaries.values():
        with pefile.PE(str(path), fast_load=True) as pe:
            if pe.FILE_HEADER.Machine != 0x8664:
                raise ValueError(f"Not x64: {path}")
            pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"]])
            imports.update(d.dll.decode().lower() for d in getattr(pe, "DIRECTORY_ENTRY_IMPORT", []))
    os_libs = {n for n in imports - binaries.keys() if not n.startswith(("api-ms-", "ext-ms-"))}
    windows = set("""advapi32 bcrypt cfgmgr32 comctl32 comdlg32 crypt32 cryptui d3d11 d3d12
                     dcomp dhcpcsvc dnsapi dwmapi dwrite dxgi gdi32 imm32 iphlpapi kernel32
                     mpr msvcrt netapi32 normaliz ntdll ole32 oleaut32 opengl32 powrprof propsys
                     psapi rpcrt4 secur32 setupapi shell32 shlwapi user32 userenv uxtheme
                     version winhttp winmm winspool wintrust ws2_32 wtsapi32 shcore runtimeobject
                     dbghelp dxva2 d2d1 hid ncrypt wldap32 authz wlanapi wininet
                     d3d9 icuuc uiautomationcore""".split())
    missing = os_libs - {s + ".dll" for s in windows} - {"winspool.drv"}
    if missing:
        raise ValueError(f"Check unresolved imports: {sorted(missing)}")
    print(f"Verified imports of {len(binaries)} x64 libraries")


def uninstall_list():
    # Delete only installed files. Never recursively remove a user-writable directory.
    paths = sorted(APP.rglob("*"), reverse=True)
    with (BUILD / "files.nsh").open("w", encoding="utf-8") as script:
        for path in paths:
            verb = "RMDir" if path.is_dir() else "Delete"
            script.write(f'{verb} "$INSTDIR\\{path.relative_to(APP).as_posix().replace("/", chr(92))}"\n')


if __name__ == "__main__":
    prepare()
    verify_imports()
    uninstall_list()
