<p align="center">
  <img src="docs/logo.png" width="170" alt="Apex logo">
</p>

<h1 align="center">Apex — iPhone Chess Coach</h1>

<p align="center">
  <strong>Live iPhone chess coach for Linux: AirPlay mirroring, Stockfish 19 analysis, Maia-3 human moves, and polished board arrows.</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/license-GPL--3.0--or--later-22c55e" alt="License: GPL-3.0-or-later">
  <img src="https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white" alt="Python 3.10+">
  <img src="https://img.shields.io/badge/UI-PyQt6-41CD52" alt="PyQt6">
  <img src="https://img.shields.io/badge/platform-Linux%20X11-38bdf8" alt="Platform: Linux X11">
</p>

Apex turns an iPhone chess game mirrored to a Linux desktop into a live chess
coach. It captures the mirrored board, recognizes the position, tracks moves,
runs Stockfish analysis, draws polished move arrows over the board, and offers
human-like move ideas with Maia-3.

<p align="center">
  <img src="docs/screenshots/login.png" width="34%" alt="Apex sign-in screen">
  <img src="docs/screenshots/main.png" width="62%" alt="Apex main workspace">
</p>

<p align="center">
  <img src="docs/screenshots/arrows.png" width="48%" alt="Apex move arrows">
  <img src="docs/screenshots/loading.png" width="48%" alt="Apex loading screen">
</p>

## Feature highlights

| Area | What Apex does |
| --- | --- |
| **Secure startup** | Sign-in gate before AirPlay, animated loading screen, stale UxPlay cleanup, and a locally scoped workspace. |
| **Live iPhone mirroring** | Bundled UxPlay 1.74 with fixes for timestamp drift, mirror socket cleanup, and RTP sync resets; automatic recovery after short connection drops. |
| **Board vision** | Automatic board detection, orientation detection, starting-position calibration, and resilient move recognition. |
| **Move tracking** | Legal move progression, guessed-move correction, move history, and manual FEN loading. |
| **Stockfish analysis** | Stockfish 19 WASM via Node.js with native Stockfish fallback; Turbo, Balanced, and Strong modes; quick reply plus deeper refinement. |
| **Maia-3 coaching** | Optional human-like move suggestions with selectable Elo from 800 to 2400, move probabilities, and WDL statistics. |
| **Visual coaching overlay** | Glowing gradient move arrows, swept arrowheads, SAN labels, board grid, detection highlight, and live evaluation bar. |
| **Modern interface** | Dark emerald theme, responsive card layout, turn indicator, engine/board/mirror status pills, and scrollable settings. |
| **Local by design** | No telemetry or cloud account; local calibration and settings; network access only for the optional first-time Maia-3 model download. |

### How it works

1. **Unlock** — Apex verifies the local sign-in before constructing the main workspace or starting AirPlay.
2. **Mirror** — UxPlay advertises as `Apex`, the iPhone mirrors to the Linux desktop, and Apex captures the window.
3. **Recognize** — board detection finds the board rectangle, calibrates piece templates from the starting position, and tracks each legal move.
4. **Coach** — Stockfish returns a fast move and then refines it; Apex updates the evaluation bar, move arrow, principal variation, and Maia-3 suggestion.

## Requirements

- Linux x86_64 desktop with an X11 session
- Tested on Ubuntu-based ChromeOS Linux (Crostini) and Linux Mint / Ubuntu;
  Debian-based distributions with apt should work
- Python 3.10+ (tested with 3.12)
- Node.js 18+ for the bundled Stockfish 19 WASM; native Stockfish is used as a
  fallback
- GStreamer runtime libraries and Avahi/mDNS for AirPlay
- An iPhone on the same local network with Screen Mirroring available

The included `install.sh` installs the Python packages, GStreamer/AirPlay runtime
packages, Node.js, and desktop shortcuts on Debian/Ubuntu-based systems.

## Quick start

```bash
git clone https://github.com/apexprojects-ai/Apex.git
cd Apex
chmod +x install.sh run.sh
./install.sh
```

Then launch Apex:

```bash
./run.sh
```

You can also run `apex` after installation. `install.sh` creates an **Apex**
desktop entry, an application-menu entry, and `~/.local/bin/apex`.

### Sign in

Default local credentials:

- **Username:** `Apex`
- **Password:** `barokki`

AirPlay is locked until these credentials succeed. You can change them at the
top of `apex.py`:

```python
AUTH_USER = "Apex"
AUTH_PASSWORD = "barokki"
```

> The login is a local startup gate hard-coded in the client, not disk or
> network encryption. Change the constants before publishing a public fork if
> you want a different gate.

## Usage

1. Start Apex and sign in.
2. Wait for the short loading screen to finish. UxPlay/AirPlay starts only
   after sign-in.
3. On the iPhone open **Control Center → Screen Mirroring → Apex**.
4. Show a chess game in the mirror. Apex detects the board and calibrates
   automatically; keep the starting position visible for instant calibration.
5. Play. Apex recognizes each move, runs the selected engine, updates the
   evaluation bar, and draws the recommended move arrow.
6. Optional controls:
   - **Start AirPlay** — start or restart the bundled UxPlay mirror service.
   - **Auto-detect board** — redetect the board rectangle in the current mirror.
   - **Calibrate at start** — calibrate from the visible starting position.
   - **Human-like move (Maia-3)** — enable Maia-3 human move suggestions.
   - **Auto-analyze after each move** — analyze automatically.
   - **Draw arrows on the mirror** — toggle board arrows.
   - **I play** — choose White or Black.
   - **Engine** — Stockfish 19 WASM or native Stockfish.
   - **Analysis** — Turbo, Balanced, or Strong.
   - **Human Elo** — target Maia-3 strength.
   - **Position** — load a FEN, reset to the start position, or analyze manually.

### Analysis modes

| Mode | Quick search | Refinement |
| --- | --- | --- |
| Turbo | 0.16 s | 0.55 s |
| Balanced | 0.25 s | 0.90 s |
| Strong | 0.35 s | 1.50 s |

## Project structure

```text
Apex/
├── apex.py                     Main PyQt6 app: login, loading, UI, X11 capture, engine orchestration
├── vision.py                   Board detection, recognition, calibration, template I/O
├── tracking.py                 Legal move tracking and position recovery
├── maia3.py                    Maia-3 ONNX inference, move vocabulary, model cache/download
├── engines/
│   ├── uxplay/uxplay           Bundled UxPlay 1.74 AirPlay mirror server
│   └── sf19/                   Stockfish 19 WASM, bridge script, and wrapper assets
├── patches/                    Local UxPlay source fixes
├── third_party/                UxPlay corresponding source snapshot and third-party licenses
├── docs/                       Logo and README screenshots
├── templates.npz               Default piece recognition templates
├── test_coach.py               Analyzer and coaching tests
├── test_vision.py              Board vision and recognition tests
├── install.sh                  Debian/Ubuntu/ChromeOS installer and desktop integration
├── run.sh                      Launcher using the project venv
├── requirements.txt            Python dependencies
├── README.md                   Project documentation
├── LICENSE                     GPL-3.0-or-later
└── THIRD_PARTY_NOTICES.md      Third-party sources, patches, and licenses
```

## Configuration and data

- Runtime calibration and preferences are stored in `config.json` beside
  `apex.py`. It is ignored by git because it contains local screen coordinates.
- The Maia-3 model is downloaded to `~/.cache/apex/maia3_5m.onnx` after SHA-256
  verification. Override the location with `APEX_MAIA3_MODEL`.
- UxPlay logs to `/tmp/uxplay.log`.
- The bundled UxPlay binary lives at `engines/uxplay/uxplay`. Apex prefers it
  over any system `uxplay`.
- Apex stops stale UxPlay instances before showing the login screen and keeps
  its own UxPlay child tied to the app lifetime.

## Testing

```bash
./venv/bin/python test_coach.py
./venv/bin/python test_vision.py
```

`test_coach.py` exercises the native and Stockfish 19 analyzers.
`test_vision.py` exercises board detection, calibration, and move recognition.

## Troubleshooting

- **iPhone does not list Apex under Screen Mirroring:** make sure the iPhone and
  Linux desktop are on the same network, Avahi is running
  (`sudo systemctl enable --now avahi-daemon`), and mDNS/AirPlay traffic is not
  blocked by the firewall.
- **No mirror video:** check that UxPlay is running (`pgrep -a uxplay`), inspect
  `/tmp/uxplay.log`, and try **Start AirPlay** to restart it.
- **Board is not recognized:** keep the chessboard fully visible and unobscured
  in the mirror, then use **Auto-detect board**. For calibration, show the
  starting position and press **Calibrate at start**.
- **Stockfish 19 WASM is unavailable:** install Node.js or install native
  Stockfish; Apex falls back to `/usr/games/stockfish` or `/usr/bin/stockfish`.
- **Maia-3 fails to start:** the first use needs network access to download the
  model; check the cache path and `APEX_MAIA3_MODEL`.

## Bundled components and license

Apex is distributed under **GPL-3.0-or-later**. Bundled UxPlay (GPL-3.0-or-later),
Stockfish.js 19 (GPLv3), and corresponding source/patch details are documented
in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). UxPlay's source snapshot for
the bundled binary is included in
`third_party/uxplay/uxplay-026f9ba.tar.gz`, with local changes in
`patches/uxplay-local-fixes.patch`.

## Contributors

| Contributor | Role |
| --- | --- |
| [apexprojects-ai](https://github.com/apexprojects-ai) | Creator, maintainer, and project owner |
| [DeepSeek](https://github.com/deepseek-ai) | AI development contributor — implementation, UI/UX polish, testing, and documentation |

## Acknowledgements

- [UxPlay](https://github.com/FDH2/UxPlay) for AirPlay mirroring
- [Stockfish](https://github.com/official-stockfish/Stockfish) and
  [stockfish.js](https://github.com/nmrugg/stockfish.js) for analysis
- [python-chess](https://github.com/niklasf/python-chess) for chess rules and
  UCI handling
- [Maia-3](https://github.com/CSSLab/maia3) for human-like move modeling
