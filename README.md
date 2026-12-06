# PostScope

Desktop tool for capturing, analysing and manipulating the HTTP and WebSocket traffic of a test browser, built for debugging and reproducing hard-to-catch client/server problems.

Architecture: **Tauri 2** (Rust shell) + **Vue 3** (UI) + **Python core** with **mitmproxy** (proxy, storage, API) as a sidecar, see [Architecture](#architecture).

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
- **Direct mode** (Settings → Browser → Connection, Chromium only): the test browser connects to the servers itself, without the proxy, and is recorded through DevTools. QUIC/HTTP3, DNS, connection pooling, retries and timeouts then behave like for real users, no certificate is needed, and the timing shows the browser's own phases (queue, DNS, connect, TLS, …). Cache and service-worker answers are marked. On Linux the packet simulation acts directly on the browser's packets (the browser is moved into the shaped group after the start). Rules work here too, through DevTools (the request is paused, run through the same rules, then continued, answered or failed), including holding, outages and flight mode. Not possible this way: WebSocket messages (held or cut), cutting open connections (network switch and outages only hit new requests), headers Chrome adds after the pause (cookies, `Accept-Language`), keeping the `Host` header on a redirect, and the first part of an aborted download (the browser gets the connection error at once). Requests are only paused while a rule or an outage is active. Resending goes through the proxy

**Manipulation and simulation**
- **Rules**: hold (intercept and edit), block, own response, delay, bandwidth limit, failure rate (each request on its own or in bad phases of several requests in a row), drop the response (the server still processes the request), truncate, set/remove headers, find & replace (body or URL, text or regex), redirect to another host (e.g. production → staging), cut the upload halfway (the server gets only part of the body, like a dead zone during sending), network switch (like Wi-Fi → mobile data: the response is lost, every open connection incl. keep-alive and WebSockets is cut, a short gap without network, optionally another latency afterwards); with "trigger only N times" and outage windows (silent like a dead zone, where requests, responses and WebSocket messages hang until it is over (running streams such as server-sent events, big downloads and streamed uploads stall and get the backlog afterwards; with connection errors or flight mode they break off), with immediate connection errors, or as flight mode, where the Chromium test browser also goes offline via DevTools so `navigator.onLine` turns false and the page gets the `offline`/`online` events; for one host or all hosts). Browser retries are recognized: when a request fails on a connection that was already used before, Chromium resends it silently (also a POST, at most twice in a row), so the app sees success; such retries are marked on the request, and per rule they are either let through or cut as well so the error reaches the app; only that silent resend is caught, the app's own retries afterwards reach the server like in a real network (default for "drop the response" and "cut the upload")
- **Network presets**: Fast 3G, Slow 3G, offline, custom. On Linux they run as packet simulation by default (Settings → Network simulation): works with every browser and acts on real packets. Elsewhere, or when the packet level is not possible (password prompt cancelled), they run as Chromium throttling via DevTools
- **Packet simulation** (Linux, `tc netem`, needs root once via a password prompt): latency, jitter (keeping the packet order unless switched off), loss (also in bursts), duplicates, reordering, separate download/upload bandwidth with a realistic buffer (bufferbloat), Wi-Fi/LTE-like packet bursts, bandwidth/latency drift, replay of recorded network traces (CSV or Mahimahi cellular traces), random outages (durations evenly or long-tailed: mostly short, now and then long) the radio wake-up of mobile networks (after a few idle seconds the first packets wait 0.1–2 s) up to 4 single hosts with their own latency, loss and bandwidth (e.g. only the API server is slow), and DNS faults (slow name resolution, NXDOMAIN, SERVFAIL or no answer, for all names or only some, and a TTL cap so the browser's DNS cache expires sooner; the browser shows real `ERR_NAME_NOT_RESOLVED` errors), applied only to the test browser.
- **Streaming**: responses and uploads are passed through while they arrive (progressive loading, live server-sent events, real upload progress); flows a rule has to see completely stay buffered
- **Scenario sequence** (⇅ Scenario → Sequence): play several scenario files one after another, each with its own session; by hand ("Next ▸") or automatically with a recorded test script per scenario
- **Scenarios** (⇅ Scenario): export/import rules, portable settings, the packet-simulation profile, the throttling preset and test scripts as one `.postscope.json` file. Examples: [`examples/double-order.postscope.json`](examples/double-order.postscope.json) (order POST processed, response lost, reconnect after an outage), [`examples/double-click.postscope.json`](examples/double-click.postscope.json) (a test script double-clicks the order button in the real browser while the response is slow: tests whether the app itself prevents the second order) and [`examples/funkloch/`](examples/funkloch/) (dead-zone scenarios P1–P7 around a sale request)

**Test automation** (for testing your own applications only, with permission)
- Record and replay browser actions via DevTools; export as Selenium (Python), TOML or JSON
- Deliberately no imitation of human behaviour and no bypassing of bot detection

**Reports**
- Export selected requests as HTML, Markdown, JSON or HAR, with comments, diffs and header masking

## Download

Linux builds (`.deb`, `.rpm`, `.AppImage` and the standalone core for headless mode) are attached to each [release](https://github.com/Lockerflockig/postscope/releases). Windows and macOS: build it yourself, see below.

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

**Proxy or direct:** by default the browser goes through the proxy, so everything works with every browser and with LAN devices, but the browser always speaks HTTP/1.1 or HTTP/2 over TCP to PostScope and that leg is perfect. For the most realistic network behaviour switch to "direct" (Settings → Browser → Connection; needs the DevTools port and a Chromium browser) and combine it with the packet simulation on Linux. Rules act through DevTools there, with the limits listed under Features; for rules on WebSocket messages use the proxy mode.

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
Proxy and API only listen on `127.0.0.1` (the proxy listens on all interfaces only while LAN mode is on).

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
Netem details: the interfaces' qdisc shapes the upload, the ifb device's the download. Jitter without reordering works through netem's rate mode (a packet is never sent before the previous one; without a bandwidth limit a non-limiting `rate 10gbit` is added). The queue `limit` is the packets on their way plus `buffer_ms` of data at the rate. Trace replay and drift change the qdiscs with `tc qdisc change` (one `tc -batch` per step) from the root helper. Only connections the core opens are marked (`ct direction original`), so the browser/LAN device ↔ PostScope leg stays unshaped. Local test servers on `lo` are shaped through a 5-band prio qdisc on `lo` (band 4 upload, band 5 download, the reply packets get mark `0x5054`) — only with nftables cgroup matching, the status then shows `lo: yes`. Bridges that are up (`docker0`, `br-*`, `virbr*`) are shaped like normal interfaces, so containers count too; a bridge that already has a foreign root qdisc is skipped and listed as `skipped:`. PostScope's own proxy, API and DevTools ports on `lo` are never shaped (nft set `own_ports`), so a browser started while the simulation runs still talks to PostScope at full speed. In direct mode the core moves the launched browser's process tree (only its own child processes) into the shaped cgroup (`adopt`), so the browser's own connections are marked like the core's. DNS faults: the root helper runs a small forwarding resolver on a free local port (UDP and TCP, `127.0.0.1` and `::1`) and a nat rule (nft chain `dns`, or iptables `REDIRECT` with the cgroup match) sends port 53 of the cgroup's processes to it; the helper itself is outside the cgroup, so it forwards to the system resolver from `/etc/resolv.conf` (e.g. systemd-resolved on `127.0.0.53`) unredirected. The status then shows `dns: yes`. In direct mode Chromium is started with its own DNS client (`AsyncDns`, DNS-over-HTTPS off), so it sends real DNS packets; glibc lookups on systems with `resolve` before `dns` in `/etc/nsswitch.conf` (e.g. Fedora) go to systemd-resolved over its socket and bypass the faults, which the dialog points out.

Texts: English is the source language. UI texts go through `t("English text")` (`src/i18n.ts`) with the German table in `src/i18n/de.ts`; core messages through `tr("English text")` with the table `DE` in `core/postscope/i18n.py`.

### Releases

The version number lives in `package.json`, `src-tauri/tauri.conf.json`, `src-tauri/Cargo.toml` and `core/postscope/config.py` (keep them equal). Pushing a tag `vX.Y.Z` runs [`.github/workflows/release-linux.yml`](.github/workflows/release-linux.yml), which builds the Linux packages and publishes them as a GitHub release. The workflow can also be started by hand (Actions tab); it then only builds and keeps the packages as workflow artifacts.

```bash
git tag v0.2.0 && git push origin v0.2.0
```

## Architecture

```
Tauri (src-tauri/, Rust)        starts the core as a sidecar, saves files, opens the "Held" window
 └─ postscope-core              Python, one PyInstaller binary built from core/
     ├─ mitmproxy               proxy 127.0.0.1:8080; addons: LanGuard → Rules → Capture
     ├─ FastAPI + WebSocket     API 127.0.0.1:8081 (core/postscope/api.py), live updates to the UI
     ├─ SQLite                  sessions, requests, rules, tests (core/postscope/store.py)
     └─ UI as static files      headless mode (the built dist/ is packed into the binary)
Vue UI (src/)                   talks to the core over HTTP/WebSocket only
```

- Proxy and API share one asyncio event loop. API routes that touch shared state are `async def`; held (intercepted) requests wait inside the Rules addon until the UI decides.
- The core exits when the desktop app closes its stdin (`--watch-stdin`), even if the app crashes.
- The API only answers to `Host: 127.0.0.1/localhost` (no DNS rebinding), mutating calls need the header `X-PostScope: 1` (websites in the test browser can reach 127.0.0.1), the WebSocket checks the origin.
- The desktop app reads only `api_port` from `config.json`; `--proxy-port`/`--api-port` on the command line apply to that run only.

Things to know:
- mitmproxy 12 needs Python ≥ 3.12. A new proxy port is applied through the mode string (`regular@PORT`, `upstream:URL@…`), not `listen_port`.
- Chromium bypasses the proxy for localhost unless started with `--proxy-bypass-list=<-loopback>`; Firefox needs `network.proxy.allow_hijacking_localhost`.
- mitmproxy signs leaf certificates with the CA key pair, so the leaf SPKI equals the CA SPKI; Chromium's `--ignore-certificate-errors-spki-list` relies on that.
- Windows ships an unrelated `certutil.exe`; NSS `certutil` is only used on Linux/macOS.
- Tauri sidecars need the target triple in the file name (`src-tauri/binaries/postscope-core-<triple>`); the build scripts do that.
- The Rust crate `tauri` and npm `@tauri-apps/api` must have the same minor version (pinned to 2.12 because of the 2.x plugins); upgrade both together.
- Browser throttling and test automation need a Chromium started through PostScope (DevTools port).
- Packet simulation only shapes the PostScope ↔ server leg (in direct mode: the browser ↔ server leg). Servers on localhost are only included with nftables cgroup matching (`lo: yes` in the status); with the iptables fallback they stay unshaped.
- mitmproxy buffers every body by default. `Rules.requestheaders` / `Rules.responseheaders` set `flow.request.stream` / `flow.response.stream` (setting `streaming`) unless a rule of that phase matches, so the browser loads progressively, server-sent events arrive live and uploads reach the server piece by piece; `store_streamed_bodies` keeps the bodies for the capture. A streamed request reaches the server before the `request` hook runs, so uploads are only streamed above 64 KB (setting), for local clients and never during an outage or right after a cut connection (possible browser retry). Small uploads stay buffered on purpose: they go out in one piece anyway, and a streamed body is only stored once it went through completely (an upload to an unreachable server would be recorded without body).
- FastAPI: fixed paths like `/api/flows/search` must be declared before `/api/flows/{fid}`.
- Radio wake-up: the root helper polls the packet counters of the netem bands every 100 ms (`tc -s -j qdisc show`, sent + queued + dropped, so a packet counts as soon as it is queued). After `wake_idle_s` without new packets the bands get `wake_ms` extra latency per direction; with the next packet it stays for `wake_ms` more, then the normal values apply. Packets already queued keep their delay. Because it works on real packets, it also catches server pushes, WebSocket frames and keep-alives (and will work the same without the proxy).
- Single hosts: the prio qdisc of the interfaces and the ifb has one extra band per host entry (band 5+i, netem `(5+i)0:`). Before the core connects to a matching host (`server_connect` hook, `NetSim.route_host`) it resolves the name and sends the addresses to the root helper, which adds u32 filters `mark 0x5053 + ip dst/src <address>` (prio 2/3, before the mark filter at prio 5); so the TCP handshake already goes through the host band. The address actually used is reported again in `server_connected`. Needs the connection marks on both directions (nft-cgroup + connmark, status `hosts: yes`); patterns are matched against the host name the core connects to, so it does not work through an upstream proxy. Everything else on the same server address is shaped too.
- Failures in phases (`burst_len` for `fail`/`drop_response`): Gilbert-Elliott per rule, a bad state that fails every request and a good one that fails none; the share stays `percent`, the mean phase length is `burst_len` requests. Long-tailed outage durations: bounded Pareto (α 1.2) between min and max.
- Flight mode (`outage_mode: "offline"`, also the network switch with "browser offline") switches the test browser offline via `Network.emulateNetworkConditions` before the connections are cut, on top of a running network preset, which comes back afterwards (`Throttle.offline_for`). It needs the Chromium started by PostScope (debug port). The network switch's new latency changes the running packet simulation profile, otherwise the Chromium throttling.
- Chromium's silent retry after a cut connection only happens when the request went over a reused connection; whether Chromium reuses one depends on its socket pool, so in tests the retry came in roughly 1 of 5 runs up to every run; `Rules._browser_retry` recognizes it by method + URL + body within 2 s of the cut.
- mitmproxy reads a request completely before forwarding it; the `cut_upload` rule therefore opens its own connection to the server (`core/postscope/partial.py`).
- mitmproxy opens HTTPS server connections at CONNECT time, so connect/TLS times are assigned to the first request per server connection.
- Testing with curl: an environment `NO_PROXY` may exclude 127.0.0.1, use `curl --noproxy '' -x http://127.0.0.1:8080 …`.

## Data

| System | Folder |
|---|---|
| Linux | `~/.local/share/de.postscope.app` |
| Windows | `%APPDATA%\de.postscope.app` |
| macOS | `~/Library/Application Support/de.postscope.app` |

Contents: `config.json`, `postscope.sqlite` (sessions, requests, rules, tests), `mitmproxy/` (CA certificate), `profiles/` (test browser profiles).

⚠️ The database contains real requests including cookies and tokens. Masking in the UI and in exports only affects what is shown or exported.
