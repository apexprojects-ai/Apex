#!/usr/bin/env bash
# Apex installer for Debian/Ubuntu/Linux Mint and ChromeOS Linux (Crostini).
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
SUDO=""
if [ "$(id -u)" -ne 0 ]; then SUDO="sudo"; fi

have() { command -v "$1" >/dev/null 2>&1; }
PACKAGES=()
add_pkg() {
  local pkg
  for pkg in "${PACKAGES[@]}"; do
    [ "$pkg" = "$1" ] && return 0
  done
  PACKAGES+=("$1")
}

have xwininfo || add_pkg x11-utils
have xprop || add_pkg x11-utils
have wmctrl || add_pkg wmctrl
have xdotool || add_pkg xdotool
have pgrep || add_pkg procps
have avahi-daemon || add_pkg avahi-daemon
have python3 || add_pkg python3
[ -d "$DIR/venv" ] || add_pkg python3-venv
have node || add_pkg nodejs
if ! have stockfish && [ ! -x /usr/games/stockfish ]; then add_pkg stockfish; fi

for pkg in \
  libdbus-1-3 libx11-6 libplist-2.0-4 libplist-2.0-3 \
  libavahi-client3 libavahi-compat-libdnssd1 \
  libgstreamer1.0-0 libgstreamer-plugins-base1.0-0 libgstreamer-plugins-bad1.0-0 \
  gstreamer1.0-plugins-base gstreamer1.0-plugins-good \
  gstreamer1.0-plugins-bad gstreamer1.0-plugins-ugly \
  gstreamer1.0-libav gstreamer1.0-x gstreamer1.0-alsa \
  libssl3 libssl3t64 \
  libegl1 libgl1 libxkbcommon-x11-0 libxcb-cursor0 libxcb-xinerama0 \
  libgomp1 libglib2.0-0; do
  add_pkg "$pkg"
done

# Optional extra UCI engines (skipped automatically if unavailable in apt).
for pkg in fairy-stockfish fruit glaurung toga2 gnuchess; do
  add_pkg "$pkg"
done

if ((${#PACKAGES[@]})); then
  if have apt-get; then
    available=()
    missing=()
    for p in "${PACKAGES[@]}"; do
      if apt-cache show "$p" >/dev/null 2>&1; then available+=("$p"); else missing+=("$p"); fi
    done
    if ((${#available[@]})); then
      $SUDO apt-get update -qq || true
      $SUDO apt-get install -y "${available[@]}"
    fi
    if ((${#missing[@]})); then
      echo "Note: not in apt repo: ${missing[*]} (see fallbacks below)"
    fi
  else
    echo "No apt-get found; install manually: ${PACKAGES[*]}"
  fi
fi

if [ ! -x "$DIR/venv/bin/python" ]; then
  python3 -m venv "$DIR/venv"
fi
"$DIR/venv/bin/python" -m pip install --upgrade pip
"$DIR/venv/bin/python" -m pip install -r "$DIR/requirements.txt"

chmod +x "$DIR/run.sh" "$DIR/install.sh" "$DIR/engines/uxplay/uxplay"

if have ldd && [ -x "$DIR/engines/uxplay/uxplay" ]; then
  MISSING_LIBS="$(ldd "$DIR/engines/uxplay/uxplay" 2>/dev/null | grep '=> not found' || true)"
  if [ -n "$MISSING_LIBS" ]; then
    echo "WARNING: bundled UxPlay is missing runtime libraries:"
    echo "$MISSING_LIBS"
    echo "Install the matching GStreamer/Avahi/plist packages or rebuild UxPlay."
  fi
fi

if ! have node; then
  echo "WARNING: Node.js not found; Stockfish 19 WASM stays off and native Stockfish is used."
fi
if ! have stockfish && [ ! -x /usr/games/stockfish ]; then
  echo "WARNING: native Stockfish not found; install stockfish or Node.js for Stockfish 19 WASM."
fi

APPS="$HOME/.local/share/applications"
mkdir -p "$APPS"
if have xdg-user-dir; then DESK="$(xdg-user-dir DESKTOP)"; else DESK="$HOME/Desktop"; fi
mkdir -p "$DESK"
write_desktop() {
  cat > "$1" <<DESKTOP
[Desktop Entry]
Version=1.0
Type=Application
Name=Apex
GenericName=Chess Coach
Comment=Live chess coach for iPhone Screen Mirroring
Exec=$DIR/run.sh
Icon=$DIR/apex.png
Terminal=false
Categories=Game;BoardGame;Utility;
StartupNotify=true
StartupWMClass=apex
DESKTOP
  chmod +x "$1"
}
write_desktop "$APPS/apex.desktop"
write_desktop "$DESK/Apex.desktop"
mkdir -p "$HOME/.local/bin"
printf '#!/bin/sh\nexec "%s/run.sh" "$@"\n' "$DIR" > "$HOME/.local/bin/apex"
chmod +x "$HOME/.local/bin/apex"
if have update-desktop-database; then update-desktop-database "$APPS" >/dev/null 2>&1 || true; fi
if have systemctl; then
  systemctl is-active --quiet avahi-daemon 2>/dev/null || \
    $SUDO systemctl enable --now avahi-daemon 2>/dev/null || true
fi
echo "Apex installed. Open it from the app menu or desktop icon, or run: apex"
