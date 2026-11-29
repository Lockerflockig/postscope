# PostScope

Desktop-Tool zum gezielten Mitlesen, Analysieren und (ab Phase 2) Manipulieren von HTTP-Requests aus einem Test-Browser.

- Mitschnitt nur für gewählte Methoden/Endpunkte (Standard: POST)
- JSON als aufklappbarer Baum, Form- und Multipart-Bodies werden ebenfalls strukturiert angezeigt
- Unix-Timestamps (s, ms, µs, ns) werden erkannt und als Datum angezeigt
- Base64-Bilder (PNG, JPEG, GIF, WebP, SVG, BMP, ICO, auch als data:-URI) werden als Vorschau gezeigt
- Diff zum vorherigen Request desselben Endpunkts mit Δt, auch gegen Requests aus älteren Sessions
- Sessions: jede Aufnahme bleibt gespeichert (SQLite)
- Browser-Start (Chromium/Chrome/Edge oder Firefox) mit isoliertem Testprofil, Proxy und Zertifikat vorkonfiguriert

Aufbau: **Tauri 2** (Rust-Hülle) + **Vue 3** (UI) + **Python-Kern** mit **mitmproxy** (Proxy, Speicherung, API) als Sidecar. Details: [CLAUDE.md](CLAUDE.md), Fahrplan: [PLAN.md](PLAN.md).

## Voraussetzungen

| | alle Systeme | zusätzlich |
|---|---|---|
| Python | **≥ 3.12** (mitmproxy 12) | Linux: `python3-venv` |
| Node.js | ≥ 20 | |
| Rust | stable (rustup) | |
| Linux | | WebKitGTK 4.1 Entwicklerpakete (prüft `build.sh` und nennt den Befehl für apt/dnf/pacman/zypper) |
| Windows | | WebView2 (bei Windows 10/11 vorhanden), MSVC Build Tools (kommen mit rustup) |
| macOS | | Xcode Command Line Tools |

## Bauen

Linux / macOS:
```bash
./build.sh                       # alles: Kern + UI + Pakete
./build.sh --bundles deb,appimage
./build.sh --core-only           # nur den Kern (für Entwicklung)
```

Windows (PowerShell):
```powershell
.\build.ps1                      # alles: Kern + UI + Installer (.msi und -setup.exe)
.\build.ps1 -CoreOnly
# falls Skripte gesperrt sind:
powershell -ExecutionPolicy Bypass -File .\build.ps1
```

Ergebnis:
- App ohne Installation: `src-tauri/target/release/postscope(.exe)`
- Pakete/Installer: `src-tauri/target/release/bundle/`
- Kern einzeln (Headless): `core/dist/postscope-core(.exe)`

Der erste Rust-Build dauert einige Minuten, danach geht es deutlich schneller.

## Benutzen

1. App starten. Der Kern startet automatisch: Proxy auf `127.0.0.1:8080`, API/UI auf `127.0.0.1:8081`.
2. **⚙ Einstellungen**: Methoden und Endpunkt-Filter setzen, Browser wählen.
3. **Browser starten**: öffnet den gewählten Browser mit eigenem Testprofil (dein normales Profil bleibt unberührt).
   - Chromium/Chrome/Edge: Das Zertifikat wird per Startparameter (SPKI-Pinning) akzeptiert. Es muss nichts installiert werden. Chrome zeigt dabei einen Hinweis-Balken wegen des Startparameters, das ist normal.
   - Firefox: Unter Linux/macOS wird das Zertifikat automatisch ins Testprofil eingetragen, wenn `certutil` (NSS) vorhanden ist (Debian/Ubuntu: `libnss3-tools`). Sonst öffnet sich `mitm.it`; dort das Zertifikat einmalig für das Testprofil importieren.
4. Seite im Testbrowser benutzen. Passende Requests erscheinen live.

Filter-Syntax (eine Regel pro Zeile):
- `/api/login` – URL enthält den Text
- `*.example.com/api/*` – Glob auf `host/pfad` bzw. die volle URL
- `re:^https://api\.foo\.de/v[12]/` – regulärer Ausdruck

**Lokale Testserver mit selbstsigniertem Zertifikat:** Einstellungen → Netzwerk → „Ungültige/selbstsignierte Zertifikate der Zielserver akzeptieren“.

### Headless-Modus
Der Kern bringt die UI mit und läuft auch ohne Desktop-App, z. B. auf einer anderen Maschine oder in einem Container:
```bash
core/dist/postscope-core            # dann http://127.0.0.1:8081 im Browser öffnen
core/dist/postscope-core --help     # Optionen: --data-dir, --proxy-port, --api-port
```
Proxy und API lauschen nur auf `127.0.0.1`.

## Entwickeln

```bash
./build.sh --core-only               # einmal: legt core/.venv an und baut das Sidecar-Binary
npm run core:unix                    # Kern aus dem Quellcode starten (Windows: npm run core:win)
npm run dev                          # UI mit Hot-Reload im normalen Browser: http://127.0.0.1:5173
# oder die Desktop-Hülle, gegen den selbst gestarteten Kern:
POSTSCOPE_EXTERNAL_CORE=1 npx tauri dev          # Windows: $env:POSTSCOPE_EXTERNAL_CORE=1; npx tauri dev
npm run typecheck
```

## Daten

| System | Ordner |
|---|---|
| Linux | `~/.local/share/de.postscope.app` |
| Windows | `%APPDATA%\de.postscope.app` |
| macOS | `~/Library/Application Support/de.postscope.app` |

Darin: `config.json`, `postscope.sqlite` (Sessions + Requests), `mitmproxy/` (CA-Zertifikat), `profiles/` (Testbrowser-Profile).

⚠️ Die Datenbank enthält echte Requests inklusive Cookies und Tokens. Die Maskierung in der UI betrifft nur die Anzeige.
