# CLAUDE.md – Kontext für Claude Code

Sprache mit dem Nutzer: **Deutsch** (Englisch ist auch ok). Code/Kommentare Englisch.
UI und Kern-Meldungen: **Englisch als Quelle**, Deutsch umschaltbar (Einstellungen → Anzeige → Sprache, `ui.language`).
- UI: Texte immer über `t("English text", {params})` aus `src/i18n.ts`; deutsche Übersetzung in `src/i18n/de.ts` (Schlüssel = englischer Text). Neue Texte dort mit eintragen.
- Kern: `tr("English text", name=...)` aus `core/postscope/i18n.py`, deutsche Tabelle `DE` in derselben Datei. ⚑-Notizen werden in der Sprache gespeichert, die beim Mitschnitt aktiv war.
- Generierte Testskripte (Selenium/TOML) sind Code: Kommentare nur Englisch.
Fahrplan und Status: **PLAN.md** (immer aktualisieren, wenn Punkte erledigt werden). Bauen/Benutzen: README.md (auf **Englisch**, bei neuen Features mitpflegen).

## Arbeitsweise (Wunsch des Nutzers)
- Erst besprechen, dann bauen, bei größeren Änderungen.
- Zuerst Funktion und Basics, Polishing später.
- Der Nutzer baut und testet selbst auf Linux (verschiedene Distros), Windows und macOS. Kein CI/GitHub-Workflow gewünscht.

## Architektur

```
Tauri (src-tauri/, Rust)            startet Sidecar, Befehle: api_base, core_log, save_file, open_intercept_window
  └─ Sidecar postscope-core         PyInstaller-Onefile aus core/
       ├─ mitmproxy DumpMaster      Proxy 127.0.0.1:<proxy_port> (Standard 8080)
       │    └─ Addon Capture        core/postscope/capture.py
       ├─ FastAPI + WebSocket       127.0.0.1:<api_port> (Standard 8081)   core/postscope/api.py
       ├─ SQLite                    core/postscope/store.py
       └─ (optional) UI statisch    Headless-Modus, dist/ wird ins Binary gepackt
Vue-UI (src/)                       spricht nur HTTP/WS mit dem Kern
```

- **Ein Prozess, ein asyncio-Loop** für Proxy und API (`core/postscope/main.py`). Wichtig für Phase-2-Intercept: Flows in mitmproxy anhalten (`flow.intercept()` / `flow.resume()`) und per API steuern.
- Kern-Ende: Tauri killt den Child bei `RunEvent::Exit`; zusätzlich beendet sich der Kern bei stdin-EOF (`--watch-stdin`), auch wenn die App abstürzt.
- UI-Basis-URL: in Tauri über `invoke("api_base")`, im Vite-Dev-Server fest `http://127.0.0.1:8081`, im Headless-Modus `location.origin` (`src/api.ts`).
- **CSRF-Schutz:** Alle nicht-GET-Aufrufe an `/api/` brauchen den Header `X-PostScope: 1` (Websites im Testbrowser erreichen 127.0.0.1). WebSocket prüft Origin. CORS-Liste in `api.py`.
- Datenordner: Tauri `app_data_dir()` (Identifier `de.postscope.app`) = Python `default_data_dir()`; Tauri liest daraus nur `api_port` aus `config.json`.

## Dateien

| Pfad | Inhalt |
|---|---|
| `core/postscope/config.py` | Defaults + config.json (Merge mit Defaults; unbekannte Keys werden ignoriert) |
| `core/postscope/store.py` | Schema, Sessions, Flows, `prev_id` (Vorgänger gleicher Endpunkt in derselben Session), History über alle Sessions |
| `core/postscope/capture.py` | Filter (`flow_matches`), Endpunkt-Normalisierung, Request/Response/Error-Hooks |
| `core/postscope/fingerprint.py` | Request-Fingerprint (Body + Query, ohne ignorierte Felder/Timestamps) → `repeat` in Flow-Summaries; Spalte `req_fp`, wird bei geänderten `repeat`-Settings neu berechnet (WS `flows_changed`) |
| `core/postscope/ws.py` | WebSocket: Nachrichtenart (`type`/`event`/…, socket.io), Ping-Erkennung. Hook `websocket_message` in capture.py speichert jede Nachricht als Flow mit `kind='ws'`, `ws_conn`, Methode `WS↑`/`WS↓`, Endpunkt `WS↑ host/pfad · <art>` |
| `core/postscope/rules.py` | Regel-Engine: mitmproxy-Addon **vor** Capture; Aktionen intercept/block/respond/delay/bandwidth/fail/drop_response/truncate/headers/replace/redirect/cut_upload (nach redirect passen Regeln auch auf `metadata["postscope_redirected_from"]`); gefeuerte Regeln in `flow.metadata["postscope_rules"]` → Spalte `flows.rules`. `Rules._fire()` zählt Treffer sofort (Auto-Aus bei `max_hits`). Ausfall-Fenster pro Host (`outages`), WebSockets werden über `_abort_connection()` (Proxyserver-Registry) getrennt |
| `core/postscope/intercept.py` | Intercept: `Interceptor.hold()` wartet **im** Hook des Rules-Addons auf ein asyncio.Event (nicht mitmproxys `flow.intercept()`), damit Capture danach die bearbeitete Version sieht; Original in `flow.metadata["postscope_original"]` → Spalte `flows.original`. Capture filtert bearbeitete Requests nach dem Original |
| `core/postscope/throttle.py` | Netzwerk-Drosselung Chromium über CDP: pro Tab eine offene DevTools-Verbindung (Emulation endet beim Schließen), Polling für neue Tabs, `asyncio.Lock` gegen Doppel-Attach |
| `core/postscope/export.py` | Bericht aus Flow-IDs: `collect()` (Maskierung, Diff zum Vorgänger, Kommentare) → `render_html/markdown/json` |
| `core/postscope/cdp.py` | Kleiner CDP-Client (`CdpSession.send/evaluate/on`), `first_page(port)` = zuletzt genutzter Tab |
| `core/postscope/automation/` | Test-Automation: `recorder.js` (im Seitenkontext, meldet über Binding `__psRec`), `engine.py` (Recorder, Player, Manager `Automation`), `exports.py` (Selenium/TOML/JSON). Keine Mensch-Imitation, keine Erkennungs-Umgehung (bewusst) |
| `core/postscope/netsim/` | Paket-Simulation Linux: `profile.py` (Vorlagen, Begrenzung), `linux.py` (tc/nft/iptables-Befehle, Fallbacks), `helper.py` (Root-Helfer, Ausfälle, Aufräumen), `manager.py` (Kern: pkexec-Start, JSON-Zeilen über 127.0.0.1 + Token). `POSTSCOPE_NETSIM_DRYRUN=1` = ohne Root, Befehle nur ausgeben |
| `core/postscope/har.py` | HAR 1.2: `import_har()` in neue Session (aktive Session bleibt), `export_har()` (Maskierung, WS-Nachrichten am 101-Handshake) |
| `core/postscope/scenario.py` | Szenario-Dateien (`postscope_scenario: 1`): `build()`, `parse()` (prüft jede Regel einzeln, filtert Einstellungen auf `PORTABLE`), `summary()` für die Vorschau. Import-Logik in `api.py` (`/api/scenario/*`), Paket-Sim-Profil landet als `netsim.draft` |
| `core/postscope/timefmt.py` | Datum/Zeit für Berichte nach `ui.time_zone`/`date_format`/`show_ms` (UI-Gegenstück: `timeOpts` in `src/util/format.ts`, reaktiv, gesetzt in `applySettings`) |
| `core/postscope/replay.py` | Erneut senden: Request aus gespeichertem Flow (+ Änderungen) bauen, über `ReplayHandler` senden (N-mal parallel/mit Abstand); Capture erkennt `metadata["postscope_replay"]` und schneidet immer mit |
| `core/postscope/partial.py` | Teil-Upload für die Regel `cut_upload`: eigene Verbindung zum Server (TLS, Upstream-Proxy), Header + n Bytes, stumm halten, RST; meldet die Reaktion des Servers |
| `core/postscope/sequence.py` | Szenario-Abfolge: `load/start/next/goto/stop`, `_activate()` ersetzt Regeln, Paket-Sim, Session pro Szenario; Automatik-Schleife mit Test-Skript; Stopp stellt Regeln/Session wieder her. Wird in `create_app` als `core.sequence` angelegt (braucht `put_settings`/`put_throttle`/`rules_changed`) |
| `core/postscope/lan.py` | LAN-Modus: Addon `LanGuard` als erstes (nur private Clients, kein Zugriff auf Loopback-Ziele für fremde Geräte – Name im `request`-Hook, aufgelöste Adresse im `server_connect`-Hook; LAN aus → auch offene Geräte-Verbindungen gesperrt), `local_addresses()` |
| `core/postscope/graphql.py` | `operation()` → „mutation CreateOrder“ usw., hängt Capture an den Endpunkt an (`capture.graphql`) |
| `core/postscope/bodies.py` | Body → `{kind: json|form|multipart|text|image|binary|empty|not_stored|pending, ...}` |
| `core/postscope/browser.py` | Browser-Erkennung pro OS, Start mit Testprofil (Snap: Profil in `~/snap/<name>/common/`), SPKI-Hash, Firefox user.js + certutil |
| `core/postscope/api.py` | REST + WS, Hub für Broadcasts |
| `core/postscope-core.spec` | PyInstaller (collect_all mitmproxy + mitmproxy_rs, UI als Daten `ui/`) |
| `src/state.ts` | globaler reaktiver Zustand, WS-Handling, Dialoge (eigene statt window.prompt/confirm) |
| `src/util/detect.ts` | Timestamp- (s/ms/µs/ns, 2000–2100) und Base64-Bild-Erkennung (Signaturen) |
| `src/util/diff.ts` | Struktureller Diff (Arrays nach Index) |
| `src/util/menu.ts` / `curl.ts` | Kontextmenü (`openMenu`, `copyText`, `jsonPath`), „als curl kopieren“ (POSIX-Quoting); Menü-Komponente `ContextMenu.vue`, Tastenkürzel in `App.vue` (`onGlobalKey`) |
| `src/components/` | TopBar, EndpointList, FlowList, FlowDetail, BodyView, JsonNode, ValueView, DiffView, DiffNode, HeadersTable, SettingsDialog, RulesDialog, InterceptPanel (auch als eigenes Fenster `?view=intercept`), ExportDialog, AutomationPanel, NetSimDialog, ScenarioDialog (+ SequencePanel), ContextMenu, ResendDialog, TimingBar |

## API (Kern)
`GET /api/status` · `GET|PUT /api/settings` · `POST /api/capture/toggle` · `GET|POST /api/sessions` · `POST /api/sessions/{id}/activate` · `PATCH|DELETE /api/sessions/{id}` · `DELETE /api/sessions/{id}/flows` · `GET /api/flows?session_id=` · `GET /api/flows/{id}` · `PATCH /api/flows/{id}` (`{comment}`) · `POST /api/export` (`{flow_ids, format: html|md|json|har, title, comment, fields, mask}` → Datei) · `PUT|DELETE /api/flows/{id}/baseline` · `POST /api/sessions/import-har` (`{name, har}`) · `GET /api/flows/{id}/history` · `GET /api/flows/{id}/raw/{request|response}` · `GET /api/browser/detect` · `POST /api/browser/launch` · `GET|POST /api/rules` · `PUT|DELETE /api/rules/{id}` · `POST /api/rules/order` · `GET /api/intercepts` · `POST /api/intercepts/{id}` (`{decision: resume|drop, edits}`) · `POST /api/intercepts/release-all` · `GET|PUT /api/throttle` (`{preset: off|offline|slow3g|fast3g|custom}`) · `GET /api/automation` · `POST /api/automation/scripts` (`{name}` oder `{import: json}`) · `PUT|DELETE /api/automation/scripts/{id}` · `POST /api/automation/scripts/{id}/record` · `POST /api/automation/record/stop` · `POST /api/automation/scripts/{id}/run` · `POST /api/automation/stop` · `GET /api/automation/scripts/{id}/runs` · `GET /api/automation/scripts/{id}/export?format=selenium|toml|json` · `GET|PUT|DELETE /api/netsim` (`{profile}`) · `GET /api/flows/search?session_id=&q=` · `POST /api/flows/{id}/resend` (`{edits?, count, interval_ms}`) · `GET /api/lan` · `GET|PUT /api/sequence` (`{items: [{name, scenario}], use_settings}`) · `POST /api/sequence/start` (`{index, auto: {script_id, wait_s}?, use_settings}`) · `POST /api/sequence/next|goto|stop` · `POST /api/scenario/export` (`{name, note, parts}` → Datei) · `POST /api/scenario/preview` (`{scenario}`) · `POST /api/scenario/import` (`{scenario, parts, rules_mode: add|replace}`) · `GET /api/ca.pem` · `WS /ws` (Nachrichten: `flow`, `sessions`, `settings`, `flows_changed`, `rules`, `intercepts`, `throttle`, `automation`, `automation_scripts`, `netsim`, `sequence`)

## Befehle
```bash
./build.sh --core-only && npm run core:unix     # Kern aus Quellcode (Windows: .\build.ps1 -CoreOnly; npm run core:win)
npm run dev                                       # UI im Browser, http://127.0.0.1:5173
POSTSCOPE_EXTERNAL_CORE=1 npx tauri dev           # Desktop gegen selbst gestarteten Kern
npm run typecheck                                 # vue-tsc
./build.sh / .\build.ps1                          # Vollbuild
```

## Fallstricke
- mitmproxy 12 braucht **Python ≥ 3.12**.
- Proxy-Port live ändern: über `options.update(mode=["regular@PORT"])`; `listen_port` allein bindet nicht neu.
- mitmproxy signiert Leaf-Zertifikate mit dem CA-Schlüsselpaar → SPKI(Leaf) = SPKI(CA); darauf beruht das Chromium-Pinning.
- Chromium umgeht den Proxy für localhost standardmäßig → `--proxy-bypass-list=<-loopback>`. Firefox: `network.proxy.allow_hijacking_localhost`.
- Windows hat ein eigenes, inkompatibles `certutil.exe` → NSS-certutil dort nicht verwenden.
- Tauri-Sidecar-Namen brauchen das Target-Triple: `src-tauri/binaries/postscope-core-<triple>[.exe]` (machen die Build-Skripte).
- Testen mit curl: Umgebungs-`NO_PROXY` kann 127.0.0.1 ausnehmen → `curl --noproxy '' -x http://127.0.0.1:8080 ...`.
- Tauri-Versionen: Rust-Crate `tauri` und npm `@tauri-apps/api` müssen gleiche Minor-Version haben (Build bricht sonst ab). Die 2.x-Plugins (dialog, shell) halten `tauri` derzeit auf 2.12 → `@tauri-apps/api` ist auf `~2.12` gepinnt. Beim Hochziehen beide zusammen ändern.
- CDP-Drosselung braucht einen über PostScope gestarteten Chromium (Debug-Port). Ein vorher ohne Port gestarteter Testbrowser muss neu gestartet werden.
- `recorder.js` liegt neben `engine.py` und wird zur Laufzeit gelesen → im PyInstaller-Spec als Datendatei eingetragen.
- Paket-Simulation testen ohne Linux-Rechner: privilegierter Docker-Container mit `--cgroupns=host` (sonst falsche cgroup-Ebene), `iproute2 nftables iptables` installieren, `core/` read-only einhängen, Helfer direkt mit `helper_main()` starten. Der WSL2-Kernel hat kein `nft_socket`/`act_connmark` → dort laufen die Fallbacks.
- Windows-Paketsimulation: kein WinDivert (Entscheidung des Nutzers, Defender + Treiber-Signatur).
- FastAPI-Routen: feste Pfade wie `/api/flows/search` müssen **vor** `/api/flows/{fid}` stehen, sonst greift die `{fid}`-Route (422).
- Paket-Simulation: fremde Qdiscs (nicht Kernel-Standard) werden nie gelöscht; Start bricht dann mit Meldung ab. Neue tc-Strukturen so bauen, dass `_root_is_ours()`/`_ingress_is_ours()` sie erkennen.
- LAN-Modus: `client_connected`-Hook mit `client.error` trennt Verbindungen; Proxy-Bindung über den Mode-String (`regular@0.0.0.0:PORT`, bzw. `upstream:URL@…`), nicht über `listen_host`.
- `cut_upload` umgeht mitmproxy für den Server-Teil (mitmproxy puffert Requests komplett). Bei HTTPS sieht der Server zusätzlich die leere Vorab-Verbindung von mitmproxy (Zertifikat holen beim CONNECT).
- Timing: mitmproxy öffnet HTTPS-Server-Verbindungen eager beim CONNECT (`connection_strategy`), deshalb ordnet Capture Verbindungs-/TLS-Zeit dem ersten Request pro `server_conn.id` zu, nicht per Zeitstempel.
- Paket-Simulation: der Root-Helfer bekommt die UI-Sprache mit jedem `apply` (`lang`), damit seine Fehlermeldungen übersetzt sind.
