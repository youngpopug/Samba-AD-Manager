#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
source_dir=$PWD
cd "$1/win"
cp "$source_dir"/{launcher.c,launcher.manifest,launcher.rc,installer.nsi} .
x86_64-w64-mingw32-windres launcher.rc -o resources.o
x86_64-w64-mingw32-gcc -municode -mwindows -O2 -s -static -o "app/Samba AD Manager.exe" \
  launcher.c resources.o -luser32
x86_64-w64-mingw32-objdump -p "app/Samba AD Manager.exe" | grep 'DLL Name'
makensis -V2 installer.nsi
installer=Samba-AD-Manager-0.5.1-x64.exe
7z t "$installer" | tail -6
check=$(mktemp -d)
7z x -o"$check" "$installer" > /dev/null
(cd app && find . -type f -print0 | xargs -0 sha256sum) > payload.sha256
(cd "$check" && sha256sum --quiet -c "$OLDPWD/payload.sha256")
mkdir -p ../out
cp "$installer" ../out/
sha256sum "$installer"
