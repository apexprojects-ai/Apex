# Third-party notices

Apex is licensed under **GPL-3.0-or-later**. See [LICENSE](LICENSE).

## UxPlay 1.74

- Upstream project: <https://github.com/FDH2/UxPlay>
- Upstream commit: `026f9ba0a59d41002958e32f594c50d4be12c687`
- License: GPL-3.0-or-later (see `uxplay-026f9ba/LICENSE` in the source archive below)
- Bundled executable: `engines/uxplay/uxplay`
- Corresponding source snapshot: `third_party/uxplay/uxplay-026f9ba.tar.gz`
- Local changes: `patches/uxplay-local-fixes.patch`
- Build option used: `-DUSE_DNS_SD=1`

The local patch adds:
- RTP sync state reset on start/stop (UxPlay PR #668)
- Mirror data socket cleanup when the mirror thread ends (UxPlay PR #647)
- Repeated NTP timestamp adjustment against the original remote timestamp (UxPlay PR #654)

The executable is a separate-process dependency invoked by Apex, not linked into
the Python application. The source snapshot plus patch allow rebuilding the
bundled binary under the GPL.

## Stockfish 19 WASM and stockfish.js

- `engines/sf19/stockfish-19-lite-single.js`
- `engines/sf19/stockfish-19-lite-single.wasm`
- `engines/sf19/sf19_uci_bridge.js` (Apex wrapper, GPL-3.0-or-later)
- Stockfish.js project: <https://github.com/nmrugg/stockfish.js>
- Stockfish project: <https://github.com/official-stockfish/Stockfish>
- License: GPL-3.0 (see the header of `stockfish-19-lite-single.js` and the project LICENSE)

Source for these components is available from the upstream repositories above.
The bundled JS/WASM files are distributed under GPLv3. The wrapper exposes the
WASM engine as a normal UCI subprocess for Apex.

## Maia-3

- Maia-3 research project: <https://github.com/CSSLab/maia3>
- JavaScript runtime/model package: `maia3-js@0.2.0` (npm; MIT license)
- Model file: `maia3_5m.onnx`, not bundled with Apex
- Downloaded on first use from the URLs in `maia3.py` and stored under `~/.cache/apex/`
- The maia3-js package license text is included as `third_party/maia3-js-LICENSE.txt`

## Python dependencies

Installed from `requirements.txt`:

| Package | License |
| --- | --- |
| PyQt6 | GPL-3.0 / commercial Qt license |
| chess (python-chess) | GPL-3.0-or-later |
| mss | MIT |
| numpy | BSD-3-Clause |
| opencv-python-headless | Apache-2.0 |
| onnxruntime | MIT |

Each package's license text is included in its installed distribution or upstream repository.

## Apex assets

`apex.png`, `templates.npz`, `docs/screenshots/`, and Apex source code are part
of this repository and distributed under GPL-3.0-or-later.
