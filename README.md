# PostScope

Desktop tool for capturing, analysing and manipulating the HTTP and WebSocket traffic of a test browser, built for debugging and reproducing hard-to-catch client/server problems.

Architecture: **Tauri 2** (Rust shell) + **Vue 3** (UI) + **Python core** with **mitmproxy** (proxy, storage, API) as a sidecar. Details: [CLAUDE.md](CLAUDE.md), roadmap: [PLAN.md](PLAN.md).

The UI is in English; German can be switched on under Settings → Display → Language.

## Features

**Capture and analysis**
- Captures only the methods/endpoints you choose (default: POST), plus WebSocket messages (per direction, pings skipped)
- JSON as a collapsible tree; form and multipart bodies are shown structured too
- Unix timestamps (s, ms, µs, ns) are recognised and shown as dates; Base64 images are previewed
- Diff against the previous request of the same endpoint (with Δt), against older sessions, or against a fixed **baseline**
- Repeated requests are highlighted (same content as the previous one; fields like `t`/`ts` and timestamps can be ignored)
- Sessions are stored in SQLite; HAR import (e.g. from browser DevTools) and HAR export
- Time zone (local, UTC or any IANA zone), date format and milliseconds are configurable, also for report exports
- Search with text, glob (`*/find/*/userdata`) or `re:` regular expressions
- Right-click menus: copy value, JSON path, URL, headers, bodies, or the request **as curl**
- Keyboard shortcuts (press `?` or the ⌨ button for the list); the request list stays fast with tens of thousands of entries
- **Resend** a request, or edit it first; send it several times at the same moment or with an interval (double-submit tests)
- Full-text search in bodies and headers (the "Bodies" button next to the search)
- Timing per request: connect (incl. DNS), TLS, upload, waiting for the server, download; reused keep-alive connections are recognised
- GraphQL requests are grouped per operation (`POST host/graphql · mutation CreateOrder`)

**Manipulation and simulation**
- **Rules**: hold (intercept and edit), block, own response, delay, bandwidth limit, failure rate, drop the response (the server still processes the request), truncate, set/remove headers, find & replace (body or URL, text or regex), redirect to another host (e.g. production → staging), cut the upload halfway (the server gets only part of the body, like a dead zone during sending); with "trigger only N times" and per-host outage windows
- **Browser throttling** (Chromium via DevTools): Fast 3G, Slow 3G, offline, custom
- **Packet simulation** (Linux, `tc netem`, needs root once via a password prompt): latency, jitter, loss (also in bursts), duplicates, reordering, bandwidth and random outages, applied only to the test browser
- **Scenario sequence** (⇅ Scenario → Sequence): play several scenario files one after another, each with its own session; by hand ("Next ▸") or automatically with a recorded test script per scenario
- **Scenarios** (⇅ Scenario): export/import rules, portable settings, the packet-simulation profile, the throttling preset and test scripts as one `.postscope.json` file. Examples: [`examples/double-order.postscope.json`](examples/double-order.postscope.json) (order POST processed, response lost, reconnect after an outage) and [`examples/funkloch/`](examples/funkloch/) (dead-zone scenarios P1–P7 around a sale request)

**Test automation** (for testing your own applications only, with permission)
- Record and replay browser actions via DevTools; export as Selenium (Python), TOML or JSON
- Deliberately no imitation of human behaviour and no bypassing of bot detection

**Reports**
- Export selected requests as HTML, Markdown, JSON or HAR, with comments, diffs and header masking

## Requirements

| | all systems | additionally |
|---|---|---|
| Python | **≥ 3.12** (mitmproxy 12); use a current patch release, it is bundled into the core binary. The build scripts warn about versions with known security issues (`core/pycheck.py`) | Linux: `python3-venv` |
| Node.js | ≥ 20 | |
| Rust | stable (rustup) | |
| Linux | | WebKitGTK 4.1 dev packages (`build.sh` checks and prints the apt/dnf/pacman/zypper command); for packet simulation `iproute2` and `nftables` or `iptables` |
| Windows | | WebView2 (included in Windows 10/11), MSVC Build Tools (come with rustup) |
| macOS | | Xcode Command Line Tools |

## Building

Linux / macOS:
```bash
./build.sh                       # everything: core + UI + packages
./build.sh --bundles deb,appimage
./build.sh --core-only           # core only (for development)
```

Windows (PowerShell):
```powershell
.\build.ps1                      # everything: core + UI + installers (.msi and -setup.exe)
.\build.ps1 -CoreOnly
# if scripts are blocked:
powershell -ExecutionPolicy Bypass -File .\build.ps1
```

Output:
- App without installing: `src-tauri/target/release/postscope(.exe)`
- Packages/installers: `src-tauri/target/release/bundle/`
- Core on its own (headless): `core/dist/postscope-core(.exe)`

The first Rust build takes a few minutes, later builds are much faster.

## Usage

1. Start the app. The core starts automatically: proxy on `127.0.0.1:8080`, API/UI on `127.0.0.1:8081`.
2. **⚙ Settings**: choose methods and endpoint filters, pick the browser.
3. **Launch browser**: opens the chosen browser with its own test profile (your normal profile is not touched).
   - Chromium/Chrome/Edge: the certificate is accepted via a start parameter (SPKI pinning), nothing to install. Chrome shows an info bar because of that parameter; that's expected.
   - Firefox: on Linux/macOS the certificate is added to the test profile automatically if `certutil` (NSS) is installed (Debian/Ubuntu: `libnss3-tools`). Otherwise `mitm.it` opens; import the certificate there once for the test profile.
   - Snap browsers (Ubuntu): the test profile is placed in `~/snap/<name>/common/` automatically, because snaps can't read hidden folders.
4. Use the site in the test browser. Matching requests appear live.

Filter syntax (one pattern per line):
- `/api/login`: URL contains the text
- `*.example.com/api/*`: glob on `host/path` or the full URL
- `re:^https://api\.foo\.de/v[12]/`: regular expression

**Upstream proxy:** Settings → Network → "Upstream proxy" (e.g. `http://proxy.example.com:3128`, optional `user:password`). Everything, including resends, then goes through it.

**Other devices (phone, tablet, another PC):** Settings → Network → "Allow devices in the local network". Set the device's Wi-Fi proxy to the address shown there, open `http://mitm.it` on the device and install the certificate. Only clients from private networks may connect, devices can't reach this PC's local services through the proxy, and the API/UI stays local. Turn it off when you're done.

**Local test servers with self-signed certificates:** Settings → Network → "Accept invalid/self-signed certificates of upstream servers".

### Headless mode
The core ships the UI and also runs without the desktop app, e.g. on another machine or in a container:
```bash
core/dist/postscope-core            # then open http://127.0.0.1:8081 in a browser
core/dist/postscope-core --help     # options: --data-dir, --proxy-port, --api-port
```
Proxy and API only listen on `127.0.0.1`.

## Development

```bash
./build.sh --core-only               # once: creates core/.venv and builds the sidecar binary
npm run core:unix                    # run the core from source (Windows: npm run core:win)
npm run dev                          # UI with hot reload in a normal browser: http://127.0.0.1:5173
# or the desktop shell against the core you started yourself:
POSTSCOPE_EXTERNAL_CORE=1 npx tauri dev          # Windows: $env:POSTSCOPE_EXTERNAL_CORE=1; npx tauri dev
npm run typecheck
```

Packet simulation without root (prints the commands only): `POSTSCOPE_NETSIM_DRYRUN=1`. It only replaces the kernel's default qdiscs; if an interface has its own traffic-control setup (cake, htb, clsact, …), the simulation refuses to start instead of touching it.

## Data

| System | Folder |
|---|---|
| Linux | `~/.local/share/de.postscope.app` |
| Windows | `%APPDATA%\de.postscope.app` |
| macOS | `~/Library/Application Support/de.postscope.app` |

Contents: `config.json`, `postscope.sqlite` (sessions, requests, rules, tests), `mitmproxy/` (CA certificate), `profiles/` (test browser profiles).

⚠️ The database contains real requests including cookies and tokens. Masking in the UI and in exports only affects what is shown or exported.
