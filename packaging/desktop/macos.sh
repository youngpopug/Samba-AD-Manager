#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/../.."
work=$(cd "$1" && pwd)
py=$2
name="Samba AD Manager"
version=0.5.1
app="$work/dist/$name.app"
pkg="$work/out/Samba-AD-Manager-$version-universal.pkg"
mkdir -p "$work/out" "$work/mac-licenses"
cp "$work"/licenses/{LGPL-3,GPL-3} packaging/desktop/NOTICE.txt "$work/mac-licenses/"
"$py" - "$work/mac-licenses" <<'PY'
from importlib.metadata import distribution
from pathlib import Path
from shutil import copyfile
import sys, sysconfig
out = Path(sys.argv[1])
copyfile(Path(sysconfig.get_path("stdlib")) / "LICENSE.txt", out / "Python.txt")
p = distribution("pyinstaller")
license = next(x for x in p.files if x.name == "COPYING.txt")
copyfile(p.locate_file(license), out / "PyInstaller.txt")
PY
iconutil -c icns "$work/SADM.iconset"
"$py" -m PyInstaller --target-arch universal2 --noconfirm --clean --windowed --onedir \
  --name "$name" --osx-bundle-identifier org.sadm.client --icon "$work/SADM.icns" \
  --add-data "$PWD/sadm_client/assets:sadm_client/assets" --exclude-module PIL \
  --add-data "$work/mac-licenses:licenses" --distpath "$work/dist" \
  --workpath "$work/work" --specpath "$work" --paths "$PWD" packaging/desktop/entry.py
"$py" - "$app/Contents/Info.plist" "$version" <<'PY'
import plistlib, sys
from pathlib import Path
path = Path(sys.argv[1])
data = plistlib.loads(path.read_bytes())
data.update(CFBundleShortVersionString=sys.argv[2], CFBundleVersion=sys.argv[2],
            LSMinimumSystemVersion="15.0", NSHighResolutionCapable=True,
            NSLocalNetworkUsageDescription="Для подключения к службе SADM на контроллере домена.")
path.write_bytes(plistlib.dumps(data))
PY
codesign --force --deep --sign - --timestamp=none "$app"
codesign --verify --deep --strict "$app"
stage=$(mktemp -d "$work/stage.XXXXXX")
ditto --noextattr --norsrc "$app" "$stage/$name.app"
"$py" - "$name" "$work/components.plist" <<'PY'
import plistlib, sys
from pathlib import Path
component = dict(RootRelativeBundlePath=sys.argv[1]+".app", BundleIsRelocatable=False,
                 BundleIsVersionChecked=True, BundleHasStrictIdentifier=True,
                 BundleOverwriteAction="upgrade")
Path(sys.argv[2]).write_bytes(plistlib.dumps([component]))
PY
pkgbuild --root "$stage" --install-location /Applications --ownership recommended \
  --component-plist "$work/components.plist" --identifier org.sadm.client.pkg --version "$version" "$work/client.pkg"
cat > "$work/requirements.plist" <<'PLIST'
<plist version="1.0"><dict>
<key>arch</key><array><string>arm64</string><string>x86_64</string></array>
<key>os</key><array><string>15.0</string></array>
</dict></plist>
PLIST
productbuild --product "$work/requirements.plist" --package "$work/client.pkg" "$pkg"
pkgutil --payload-files "$work/client.pkg" > "$work/payload.list"
grep -F "$name.app/Contents/MacOS/$name" "$work/payload.list"
