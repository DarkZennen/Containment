#!/usr/bin/env bash
# Build Containment-x86_64.AppImage.
# Needs: a portable CPython 3.12 with PySide6-Essentials and certifi installed ($PYROOT),
#        a static 7zz ($SEVENZZ) with its source tree ($SEVENSRC), appimagetool and the type-2 runtime.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd); : "${PYROOT:?}" "${SEVENZZ:?}" "${SEVENSRC:?}" "${APPIMAGETOOL:?}" "${RUNTIME:?}"
OUT=${OUT:-$HERE/dist}; A=$(mktemp -d)/AppDir; mkdir -p "$A/usr/bin" "$A/usr/app" "$A/usr/share/licenses" "$OUT"
cp -a "$PYROOT" "$A/usr/python"; P=$A/usr/python; L=$P/lib/python3.12; S=$L/site-packages
rm -rf "$P"/{include,share} "$L"/{test,idlelib,tkinter,ensurepip,turtledemo,lib2to3,pydoc_data} "$P"/lib/{tcl*,tk*,itcl*,thread*,libtcl*,libtk*,pkgconfig} "$L"/lib-dynload/_tkinter* "$S"/pip*
find "$P/bin" -type f,l ! -name 'python3.12' -delete
Q=$S/PySide6; mkdir "$A/keep"
for m in QtCore QtGui QtWidgets; do cp "$Q/$m.abi3.so" "$A/keep/"; done
rm -f "$Q"/*.so "$Q"/*.pyi "$Q"/{lupdate,lrelease,linguist,assistant,designer,rcc,uic,qmllint,qmlls,qmlformat,qmltyperegistrar,qmlimportscanner,qmlcachegen,balsam,balsamui,qsb,svgtoqml} ; cp "$A"/keep/*.so "$Q/"; rm -r "$A/keep"
cp --update=none "$PYROOT"/lib/python3.12/site-packages/PySide6/libpyside6.abi3* "$Q/"
rm -rf "$Q"/Qt/{qml,translations,metatypes,libexec,resources} "$Q"/{scripts,support,typesystems,glue,include,doc,QtAsyncio}
cd "$Q/Qt/plugins"; for d in *; do case $d in platforms|platformthemes|xcbglintegrations|imageformats|iconengines|platforminputcontexts|wayland-*) ;; *) rm -rf "$d";; esac; done
find platforms -type f ! -name '*xcb*' ! -name '*wayland*' ! -name '*offscreen*' -delete
rm -f platforminputcontexts/*virtualkeyboard* imageformats/*pdf*; cd - >/dev/null
for l in libxcb-cursor.so.0 libxcb-icccm.so.4 libxcb-image.so.0 libxcb-keysyms.so.1 libxcb-render-util.so.0 libxcb-util.so.1 libxcb-xkb.so.1 libxkbcommon-x11.so.0; do
  f=$(ldconfig -p | awk -v l=$l '$1==l{print $NF;exit}'); [ -n "$f" ] || { echo "missing $l" >&2; exit 1; }; cp -L "$f" "$Q/Qt/lib/"; done
# Keep only the Qt libraries something left in the tree links to.
while :; do n=0; need=$(find "$S" -name '*.so*' -type f -exec objdump -p {} + 2>/dev/null | awk '/NEEDED/{print $2}' | sort -u)
  for f in "$Q"/Qt/lib/libQt6*; do grep -qxF "$(basename "$f")" <<<"$need" || { rm "$f"; n=1; }; done; [ $n = 0 ] && break; done
find "$A" -name __pycache__ -prune -exec rm -rf {} +
cp -r "$HERE/containment" "$A/usr/app/"; find "$A/usr/app" -name __pycache__ -prune -exec rm -rf {} +
install -m755 "$SEVENZZ" "$A/usr/bin/7zz"; strip "$A/usr/bin/7zz"
cp "$SEVENSRC/DOC/License.txt" "$A/usr/share/licenses/7-Zip.txt"; cp "$SEVENSRC/DOC/unRarLicense.txt" "$A/usr/share/licenses/" 2>/dev/null || true
cp "$HERE/LICENSE" "$A/usr/share/licenses/Containment.txt"
echo "Qt and PySide6 are used under the LGPL v3 as unmodified, replaceable shared libraries: https://code.qt.io" > "$A/usr/share/licenses/Qt.txt"
"$P/bin/python3.12" -m compileall -q -j2 --invalidation-mode unchecked-hash -s "$A" "$A/usr/app" "$L" || true
cat > "$A/containment.desktop" <<'D'
[Desktop Entry]
Type=Application
Name=Containment
Comment=Mod manager for Abiotic Factor
Exec=containment %U
Icon=containment
Categories=Game;Utility;
StartupWMClass=containment
Terminal=false
D
cat > "$A/AppRun" <<'R'
#!/bin/sh
D=${APPDIR:-$(dirname "$(readlink -f "$0")")}
export CONTAINMENT_7ZZ="$D/usr/bin/7zz"
[ -n "$LD_LIBRARY_PATH" ] && export CONTAINMENT_HOST_LD="$LD_LIBRARY_PATH"
unset LD_LIBRARY_PATH PYTHONHOME PYTHONPATH QT_PLUGIN_PATH QT_QPA_PLATFORM_PLUGIN_PATH QT_STYLE_OVERRIDE
exec "$D/usr/python/bin/python3.12" -I -c 'import sys; sys.path.insert(0, sys.argv.pop(1)); from containment.ui import main; sys.exit(main())' "$D/usr/app" "$@"
R
chmod +x "$A/AppRun"
(cd "$HERE" && QT_QPA_PLATFORM=offscreen "$P/bin/python3.12" -c "
from PySide6.QtWidgets import QApplication; a=QApplication([]); from containment.ui import app_icon; app_icon().pixmap(256,256).save('$A/containment.png')")
find "$HERE/containment" -name __pycache__ -prune -exec rm -rf {} +
ln -s containment.png "$A/.DirIcon"
ARCH=x86_64 "$APPIMAGETOOL" --appimage-extract-and-run --no-appstream --runtime-file "$RUNTIME" "$A" "$OUT/Containment-x86_64.AppImage"
