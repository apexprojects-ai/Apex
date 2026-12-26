#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
VERSION="${VERSION:-1.0.0}"
PYTHON="${PYTHON:-$ROOT/venv/bin/python}"
OUT="${1:-$ROOT/dist-packages}"
BUILD="${BUILD_DIR:-/tmp/apex-package-build}"
TOOLS="${APEX_TOOLS_DIR:-$HOME/.cache/apex-packaging}"
APPIMAGETOOL_URL="https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage"

mkdir -p "$OUT" "$BUILD" "$TOOLS"
OUT="$(cd "$OUT" && pwd)"
BUILD="$(cd "$BUILD" && pwd)"

rm -rf "$BUILD/AppDir" "$BUILD/debroot" "$BUILD/dist" "$BUILD/build"
mkdir -p "$BUILD/dist" "$BUILD/build"

(cd "$ROOT" && "$PYTHON" -m PyInstaller \
  --noconfirm --clean \
  --distpath "$BUILD/dist" \
  --workpath "$BUILD/build" \
  "$ROOT/packaging/apex-linux.spec")

test -x "$BUILD/dist/apex/apex"
test -x "$BUILD/dist/apex/_internal/engines/uxplay/uxplay"

DEBROOT="$BUILD/debroot"
mkdir -p \
  "$DEBROOT/DEBIAN" \
  "$DEBROOT/opt/apex" \
  "$DEBROOT/usr/bin" \
  "$DEBROOT/usr/share/applications" \
  "$DEBROOT/usr/share/icons/hicolor/512x512/apps" \
  "$DEBROOT/usr/share/doc/apex"

cp -a "$BUILD/dist/apex/." "$DEBROOT/opt/apex/"
ln -s /opt/apex/apex "$DEBROOT/usr/bin/apex"
install -m 644 "$ROOT/packaging/apex.desktop" "$DEBROOT/usr/share/applications/apex.desktop"
install -m 644 "$ROOT/apex.png" "$DEBROOT/usr/share/icons/hicolor/512x512/apps/apex.png"
install -m 644 "$ROOT/LICENSE" "$DEBROOT/usr/share/doc/apex/copyright"
install -m 644 "$ROOT/THIRD_PARTY_NOTICES.md" "$DEBROOT/usr/share/doc/apex/THIRD_PARTY_NOTICES.md"
chmod +x "$DEBROOT/opt/apex/apex" "$DEBROOT/opt/apex/_internal/engines/uxplay/uxplay"

SIZE="$(du -sk "$DEBROOT/opt" | cut -f1)"
cat > "$DEBROOT/DEBIAN/control" <<EOF
Package: apex
Version: $VERSION
Section: games
Priority: optional
Architecture: amd64
Installed-Size: $SIZE
Depends: libc6, libstdc++6, libgcc-s1, x11-utils, wmctrl, xdotool, procps, nodejs, stockfish, libdbus-1-3, libx11-6, libavahi-client3, libavahi-compat-libdnssd1, libgstreamer1.0-0, libgstreamer-plugins-base1.0-0, libgstreamer-plugins-bad1.0-0, gstreamer1.0-plugins-base, gstreamer1.0-plugins-good, gstreamer1.0-plugins-bad, gstreamer1.0-x, libegl1, libgl1, libxkbcommon-x11-0, libxcb-cursor0, libplist-2.0-4 | libplist-2.0-3
Maintainer: Apex Projects <b3sek@proton.me>
Homepage: https://github.com/apexprojects-ai/Apex
Description: Live chess coach for iPhone Screen Mirroring
 Apex reads an iPhone screen mirrored with UxPlay, recognizes the chess
 board, tracks moves and premoves, and provides Stockfish analysis,
 Maia-3 human-like insights and opening guidance.
EOF

(cd "$DEBROOT" && find . -type f ! -path './DEBIAN/*' -print0 \
  | sort -z | xargs -0 md5sum | sed 's#  \./#  #') > "$DEBROOT/DEBIAN/md5sums"

dpkg-deb --root-owner-group --build "$DEBROOT" "$OUT/apex_${VERSION}_amd64.deb"

APPDIR="$BUILD/AppDir"
mkdir -p \
  "$APPDIR/usr/bin" \
  "$APPDIR/usr/lib/apex" \
  "$APPDIR/usr/share/applications" \
  "$APPDIR/usr/share/icons/hicolor/512x512/apps" \
  "$APPDIR/usr/share/doc/apex"

cp -a "$BUILD/dist/apex/." "$APPDIR/usr/lib/apex/"
install -m 755 "$ROOT/packaging/AppRun" "$APPDIR/AppRun"
install -m 644 "$ROOT/packaging/apex.desktop" "$APPDIR/apex.desktop"
install -m 644 "$ROOT/packaging/apex.desktop" "$APPDIR/usr/share/applications/apex.desktop"
install -m 644 "$ROOT/apex.png" "$APPDIR/apex.png"
install -m 644 "$ROOT/apex.png" "$APPDIR/.DirIcon"
install -m 644 "$ROOT/apex.png" "$APPDIR/usr/share/icons/hicolor/512x512/apps/apex.png"
install -m 644 "$ROOT/LICENSE" "$APPDIR/usr/share/doc/apex/copyright"
install -m 644 "$ROOT/THIRD_PARTY_NOTICES.md" "$APPDIR/usr/share/doc/apex/THIRD_PARTY_NOTICES.md"
chmod +x "$APPDIR/usr/lib/apex/apex" "$APPDIR/usr/lib/apex/_internal/engines/uxplay/uxplay"

if [ ! -x "$TOOLS/squashfs-root/AppRun" ]; then
  curl -fL --retry 3 -o "$TOOLS/appimagetool.AppImage" "$APPIMAGETOOL_URL"
  chmod +x "$TOOLS/appimagetool.AppImage"
  (cd "$TOOLS" && rm -rf squashfs-root && ./appimagetool.AppImage --appimage-extract >/dev/null)
fi

ARCH=x86_64 "$TOOLS/squashfs-root/AppRun" "$APPDIR" "$OUT/Apex-${VERSION}-x86_64.AppImage"
chmod +x "$OUT/Apex-${VERSION}-x86_64.AppImage"

echo "Built:"
echo "  $OUT/apex_${VERSION}_amd64.deb"
echo "  $OUT/Apex-${VERSION}-x86_64.AppImage"
