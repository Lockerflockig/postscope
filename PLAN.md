# PostScope – Plan

Stand: 2026-11-29 · Version 0.1.0 (Phase 1)

## Ziel

Debugging- und Analyse-Tool für HTTP-Verkehr eines Test-Browsers: gezielt mitlesen, verständlich darstellen, Requests vergleichen, später Verkehr manipulieren und Berichte exportieren. Lokal, für einzelne Requests im Sekundenbereich (kein Massen-Mitschnitt).

## Entscheidungen

| Thema | Entscheidung | Grund |
|---|---|---|
| Proxy | mitmproxy (Python), eingebettet | ausgereift für HTTPS, Zertifikate, HTTP/2; skriptbar |
| Desktop | Tauri 2 | klein, Rust; WebKitGTK-Unterschiede zwischen Distros akzeptiert |
| UI | Vue 3 + Vite + TypeScript | Wunsch |
| Kern-Auslieferung | PyInstaller-Onefile als Tauri-Sidecar | kein Python auf Zielsystem nötig |
| Prozessmodell | Proxy + API in **einem** Python-Prozess / asyncio-Loop | Intercept (Phase 2) braucht direkten Zugriff auf hängende Flows |
| Speicher | SQLite (WAL) im Datenordner | Sessions über Neustarts, Vergleich mit alten Sessions |
| Browser | Chromium-Familie + Firefox, wählbar | Wunsch |
| Zertifikat Chromium | `--ignore-certificate-errors-spki-list` | keine Installation ins System nötig |
| Zertifikat Firefox | NSS-`certutil` ins Testprofil, sonst `mitm.it` | Firefox nutzt eigenen Zertifikatsspeicher |
| Netzwerk-Drosselung | im Proxy (pro Endpunkt) + Chromium-CDP; `tc netem` optional, nur Linux, mit pkexec | „echte“ Drosselung braucht Root |
| Plattformen | Linux, Windows, macOS; jeder baut nativ selbst | kein CI gewünscht |
| Container | entfällt; Headless-Modus des Kerns deckt das ab | |

## Phase 1 – Basics ✅ (diese Version)

- [x] Python-Kern: mitmproxy + FastAPI + WebSocket in einem Loop
- [x] Filter: Methoden, Include/Exclude (Text, Glob, Regex), Pause
- [x] Endpunkt-Normalisierung (`/user/123` → `/user/{id}`)
- [x] Speicherung Requests + Responses, Body-Limit, Sessions (neu, umbenennen, aktivieren, leeren, löschen)
- [x] Body-Aufbereitung: JSON, Form (inkl. JSON-Werte), Multipart, Text, Bild, Binär (Hex)
- [x] UI-Layout: Endpunkte | Requests | Detail (Request, Response, Diff, Header)
- [x] JSON-Baum mit Timestamp-Erkennung und Base64-Bildvorschau + Lightbox
- [x] Diff zum Vorgänger / zu beliebigem früheren Request desselben Endpunkts (alle Sessions), Δt, Δ bei Zahlen/Timestamps, „nur Änderungen“
- [x] Header-Maskierung (Anzeige)
- [x] Settings-Dialog (Browser, Pfade, Ports, Filter, Intercept-Timeout vorbereitet)
- [x] Browser-Start Chromium/Firefox mit Testprofil
- [x] Option: ungültige Upstream-Zertifikate akzeptieren
- [x] Tauri-Hülle startet/beendet Kern, Kern beendet sich auch bei Absturz der App (stdin-EOF)
- [x] Headless-Modus (Kern liefert UI selbst aus)
- [x] build.sh / build.ps1

**Getestet (Linux, Ubuntu 24.04):** Capture HTTP + HTTPS über echten Chrome mit SPKI-Pinning, Port-Wechsel zur Laufzeit, CSRF-Schutz der API, UI im Browser und in der Tauri-App (WebKitGTK), PyInstaller-Binary, .deb + AppImage, Kern-Ende bei SIGKILL der App.
**Nicht getestet:** Windows, macOS, `build.ps1`, Firefox-Start.

### Offene Punkte aus Phase 1 (vor Phase 2 klären)
- [ ] Test unter Windows (Build ✓, Sidecar-Start ✓, Capture ✓; Edge/Firefox-Start, Pfade offen)
- [x] „Download“ in der Tauri-App: nativer Speichern-Dialog (dialog-Plugin, Befehl `save_file`, Binärdaten per IPC)
- [x] Text-Bodies im Diff zeilenweise (LCS, Zeilennummern, „nur Änderungen“ mit ±2 Zeilen Kontext)
- [x] Snap-Browser (Ubuntu): Profil automatisch in `~/snap/<name>/common/postscope-profile-<art>` (erkennt /snap/…-Pfade und die Wrapper-Skripte in /usr/bin), Hinweis beim Start
- [x] Favicon für Browser-/Headless-Modus (`public/favicon.png`); Fenster-/Installer-Icons waren schon eigene

## WebSocket-Mitschnitt ✅

- [x] `websocket_message`-Hook: jede Nachricht als eigene Zeile (`kind = ws`, Methode `WS↑` Browser→Server / `WS↓` Server→Browser)
- [x] Endpunkt = Socket-URL + Nachrichtenart (`type`/`event`/`op`/… bzw. socket.io-Eventname) → Diff/Δt/Wiederholungen pro Nachrichtenart
- [x] socket.io-Frames (`42[...]`) als JSON, Binär als Hex, Handshake-Header im Tab „Verbindung“
- [x] Settings: an/aus, Richtung, Ping/Pong/Heartbeat überspringen; Einschließen/Ausschließen gelten für die Socket-URL
- [x] Speicher: mitmproxy behält nur die letzte Nachricht pro Socket (lange Verbindungen)
- [ ] Getestet nur mit `ws://` lokal; `wss://` über echten Browser noch prüfen
- [ ] WS-Nachrichten intercepten/blocken/verzögern → Phase 3

## Phase 2 – Manipulation + Export

**Regel-Engine** (pro Endpunkt-Muster, Reihenfolge, an/aus, in DB) – Basis ✅ (Tabelle `rules`, Addon `core/postscope/rules.py` vor Capture, Dialog „Regeln“):
- [x] Intercept Request: Regel-Aktion „Anhalten“ → Fenster „Angehalten“ (öffnet sich selbst) → Methode, URL, Header, Body bearbeiten → freigeben / unverändert / verwerfen; Timeout aus Settings (0 = nie), danach unverändert weiter
- [x] Intercept Response: ebenso (Status, Reason, Header, Body)
- [x] Block: Verbindung trennen oder eigene Antwort (Status, Header, Body)
- [x] Response abschneiden: nach N Bytes oder X % (Content-Length passend; „abgebrochene Übertragung“ braucht Streaming → später)
- [x] Antwort verwerfen: Server verarbeitet den Request, Browser bekommt keine Antwort (sofort trennen oder hängen lassen bis Timeout, Anteil %)
  - optional gleichzeitig **Ausfall** zum Host für X s: offene Verbindungen inkl. WebSockets werden hart getrennt (Transport-Abort, `flow.kill()` reicht bei laufenden Verbindungen nicht), neue Verbindungen scheitern
  - Szenario Doppelbestellung (POST verarbeitet, Antwort weg, Reconnect > 2 s später) damit reproduzierbar
- [x] Jede Regel: „Nur N-mal auslösen“ (schaltet sich danach selbst ab, Zähler im Dialog; Speichern/Einschalten setzt zurück)
- [x] **Paket-Simulation (nur Linux)**, Dialog „Paket-Sim“: Latenz/Jitter, Paketverlust (auch in Bursts, Gilbert-Elliott), Duplikate, Reordering, Bandbreite, Ausfälle; nur für Verbindungen des Kerns
  - Root-Helfer über pkexec (`postscope-core --netem-helper`), verbindet sich zurück zum Kern (Token), räumt bei Stopp/Beenden/Absturz auf
  - Auswahl der Pakete: raus `nft socket cgroupv2` → `iptables -m cgroup` → Port-Filter; rein `act_connmark` → Port-Filter (ifb). Getestet im privilegierten Docker-Container (WSL2-Kernel: xt-cgroup + Ports)
  - Nicht getestet: exakter Pfad (nft-cgroup + connmark) auf echtem Distro-Kernel, pkexec-Dialog, AppImage-Kopie des Helfers
  - Windows: bewusst **kein** WinDivert (Defender-Einstufung, Treiber-Signatur durch Drittfirma); Dialog zeigt „nur Linux“
- [x] Verzögerung (fest + zufällig, Request oder Response), Ausfallrate (% , trennen oder Status)
- [x] Bandbreite (Regel): Body wird Größe ÷ Rate zurückgehalten, dann am Stück geliefert (Upload/Download). Echtes Streaming im Proxy geht nicht: mitmproxys Stream-Callback ist synchron im gemeinsamen Loop
- [x] Chromium: Netzwerk-Drosselung über CDP (`--remote-debugging-port`, Standard 9333): Auswahl „Netz: …“ oben (Fast/Slow 3G, offline, eigene Werte), progressiv wie DevTools, neue Tabs werden übernommen
- [ ] Firefox-Drosselung (kein CDP; ggf. über Regel „Bandbreite“)
- [x] Anzeige in der Liste (⚑ + Tooltip) und im Detail, welche Regel gegriffen hat (Spalte `flows.rules`)
- [x] Angehalten-Fenster: Größe ziehbar, Maximieren, „In eigenem Fenster“ (Tauri-Fenster `intercept` bzw. Browser-Popup; Heartbeat in localStorage verhindert Doppel-Dialog)
- [x] Originalwerte bei Bearbeitung gespeichert (Spalte `flows.original`), Diff-Tab vergleicht standardmäßig mit „Original“
- [ ] Binäre Bodies im Intercept bearbeiten (derzeit nur durchreichen)

**Export-Manager** ✅ (`core/postscope/export.py`, Dialog „Export“):
- [x] Auswahl: angezeigte Requests (Filter/Suche), ganze Session oder ausgewählter; Felder (Header, Bodies, Zeiten, Diff zum Vorgänger, Regeln, Kommentare)
- [x] Kommentare pro Request (Detailansicht, 💬 in der Liste, Spalte `flows.comment`) und pro Bericht (Titel + Einleitung)
- [x] Formate: HTML (eine Datei, Bilder eingebettet, Druck-CSS → PDF über Browser), Markdown, JSON
- [x] Sensible Header maskieren (Standard an, Liste aus Anzeige-Einstellungen)
- [ ] Später: Reihenfolge/Auswahl einzelner Requests im Dialog, Diff gegen beliebige Requests, Inhalte im Bericht bearbeiten

## Phase 3 – Erweiterungen

- [ ] Regeln für WebSocket-Nachrichten (Anhalten/Bearbeiten, Blockieren, Verzögern; Match auf Socket-URL, Richtung, Nachrichtenart)

- [x] HAR-Import (⤓ HAR oben → neue Session; Chrome-`_webSocketMessages` werden WS-Nachrichten, HTTP/2-Pseudo-Header entfernt) und HAR-Export (Format im Export-Dialog, Maskierung, WS-Nachrichten am Handshake)
- [x] Baseline: Request pro Endpunkt als feste Vergleichsreferenz (☆/★ im Detail, ★ in der Liste, Diff vergleicht standardmäßig damit; Tabelle `baselines`)
- [x] `tc netem` (Linux, pkexec) → siehe Paket-Simulation
- [ ] Firefox-Zertifikat unter Windows/macOS automatisch (NSS-certutil mitliefern)
- [x] Szenarien (⇅ Szenario oben): Regeln, portable Einstellungen (ohne Ports, Browser-Pfad, Profilordner, DevTools-Port, Mitschnitt an/aus), Paket-Sim-Profil, Drosselungs-Preset und Testskripte als `.postscope.json`. Import mit Vorschau, Teile einzeln wählbar, Regeln hinzufügen (gleicher Name = ersetzen) oder alle ersetzen; Paket-Sim-Profil wird nur in den Dialog geladen (`draft`), nicht gestartet
- [x] README auf Englisch und auf aktuellen Stand
- [x] Beispiel-Szenario `examples/double-order.postscope.json` (Antwort verloren + 3 s Ausfall, Varianten hängen/verspätet, Paket-Sim-Profil)

**Debugging-Werkzeuge (Abgleich mit Fiddler/Charles/Proxyman)** ✅:
- [x] Erneut senden / bearbeiten und senden (`replay.py`, mitmproxys `ReplayHandler`): läuft durch Regeln + Capture, wird immer mitgeschnitten (⚑ „↻ erneut gesendet von #id“), N-mal gleichzeitig oder mit Abstand (Doppel-Absende-Test), Host-Header/Content-Length werden angepasst; Rechtsklick, Detail-Links, Tasten `r`/`e`
- [x] Volltextsuche in Bodies, Headern und Query (Knopf „Bodies“ neben der Suche; Kern `GET /api/flows/search`, SQL LIKE bzw. `re:`), Tooltip zeigt Fundstelle
- [x] Timing pro Request (Spalte `timings`): PostScope-Wartezeit, Verbindungsaufbau inkl. DNS, TLS, Upload, Warten auf Server, Download; Keep-Alive erkannt („Verbindung wiederverwendet“); Balken im Detail, in HAR-Import/-Export und Berichten
- [x] Rewrite-Regeln: Header setzen/entfernen, Suchen & Ersetzen (Text/Regex, Body oder URL), Host umleiten (z. B. Produktion → Staging, Pfad-Präfix, Host-Header optional behalten; spätere Regeln passen weiter auf die Original-URL)
- [x] Upstream-Proxy (Firmen-Proxy) mit optionalen Zugangsdaten, live umschaltbar, gilt auch für erneut gesendete Requests
- [x] Andere Geräte im LAN (Handy, Tablet, PC): nur der Proxy lauscht auf allen Schnittstellen, API bleibt lokal; nur private Netze dürfen verbinden, kein Zugriff auf localhost-Dienste dieses PCs (403); Zertifikat über `http://mitm.it`; Client-IP pro Flow (📱)
- [x] GraphQL: Endpunkt pro Operation (`POST host/graphql · mutation CreateOrder`), auch Batches, Persisted Queries, GET; Diff/Wiederholung/Δt pro Operation; abschaltbar
- [x] Paket-Simulation: vorhandene Root-/Ingress-Qdiscs werden nur ersetzt, wenn sie Kernel-Standard sind (pfifo_fast, fq_codel, mq, noqueue, fq, `net.core.default_qdisc`); fremde (cake, htb, clsact, …) → Start wird mit Meldung abgelehnt; Aufräumen löscht nur eigene Qdiscs (auch nach Absturz); Bänder 1–3 bekommen fq_codel; fehlende Tools (z. B. modprobe) führen nicht mehr zum Absturz des Helfers
- Aufräumen alter Sessions/DB-Größe: bewusst nicht (macht der Nutzer selbst)
- [x] Regel „Upload abbrechen“ (`cut_upload`, `partial.py`): Funkloch mitten im Upload. PostScope schickt Header (volle Content-Length) + N % / N Bytes des Bodys über eine eigene Verbindung (TLS/Upstream-Proxy wie das Original), hält sie stumm offen und trennt nach der Funkloch-Dauer hart; App hängt genauso lange; optional Ausfall des Hosts. Notiz am Request, was der Server tat (Antwort z. B. 408, geschlossen, weiter gewartet). Request erscheint sofort in der Liste (`Rules.capture_now`)
- [x] Szenario-Abfolge (⇅ Szenario → Tab „Abfolge“, `sequence.py`): mehrere Szenario-Dateien nacheinander; pro Szenario Regeln ersetzen (Zähler 0), Ausfälle zurücksetzen, Drosselung/Einstellungen optional, Paket-Sim starten/umstellen/stoppen (Passwort nur beim ersten Start), eigene Session „n/N Name“; Kopfleiste „▶ 3/7 … · Weiter ▸ · ■“; Stopp stellt Regeln + Session wieder her. Automatik: pro Szenario Test-Skript einmal abspielen, Wartezeit, weiter
- [x] Code-Review (voll) + Fixes: LAN-Guard prüft aufgelöste Adresse (Namen wie 127.0.0.1.nip.io) und sperrt offene Geräte-Verbindungen nach LAN-aus; HTTPS-Timing (erste Anfrage pro Verbindung statt Zeitstempel-Vergleich, mitmproxy verbindet eager); Volltextsuche verhungerte bei Dauerverkehr; `cut_upload` trennt immer (try/finally); Upstream-URL mit Zugangsdaten abgelehnt; Ausfall nach Umleitung am Original-Host; Liste lädt die neuesten 50 000 statt der ältesten 5 000; `max_hits` bei parallelen Requests; Helfer-Meldungen übersetzt
- [x] Funkloch-Szenarien P1–P7 (`examples/funkloch/`): Antwort weg mit Funkloch 15 s / T+10 / 2 min, Funkloch im Upload, schlecht–Timeout–schlecht (Paket-Sim), wackeliges WLAN, F5 nach Fehler; T = 30 s angenommen

**Test-Automation (Aufnehmen + Abspielen)** ✅ (`core/postscope/automation/`, Panel „Automation“):
- [x] Aufnahme im aktiven Tab des Testbrowsers über CDP (Seitenskript `recorder.js` + Binding): goto, click, type (letzter Wert pro Feld, Passwortfelder als `secret`), select, press (Sondertasten + Kombis), scroll; Navigation nach Klick wird nicht als goto aufgenommen
- [x] Selektoren mit Fallbacks: id (ohne generierte), data-testid/-test/-qa/-cy, name, aria-label, placeholder, title, XPath über Text, CSS-Pfad
- [x] Schritte in der UI bearbeiten (Aktion, Selektor, Wert, ↑↓, einfügen, löschen), zusätzliche Aktionen: wait, hover, clear, scroll_to, read, read_attr, eval, assert
- [x] Abspielen über CDP-Input (echte Klicks/Tasten): n Wiederholungen, Pause zwischen Läufen/Schritten, Timeout, Abbruch bei Fehler, eigene Session pro Lauf (danach vorherige Session wieder aktiv)
- [x] Ergebnisse pro Lauf/Schritt (ok, Dauer, Wert, Fehler + Screenshot), Link zu den Requests des Laufs
- [x] Export: Selenium (Python, WebDriver-Standard, optional über PostScope-Proxy), workname1-TOML, JSON (wieder importierbar)
- [x] Keine Erkennungsmerkmale entfernt nötig: CDP im normalen Testbrowser setzt weder Infobalken noch `navigator.webdriver`. Bewusst **nicht** enthalten: Mensch-Imitation (Mausbahnen, Tipprhythmus, Zufallstiming), Fingerprint-Spoofing, CAPTCHA, Umgehung von Bot-Erkennung
- [x] Hinweis beim ersten Öffnen (Bestätigung) + Banner im Panel: „Nur zum Testen … Erlaubnis des Seitenbetreibers“
- [ ] Später: Firefox (WebDriver BiDi), Aufnahme in iframes, Variablen/Daten pro Lauf (z. B. Liste von Testnutzern), Vergleich Lauf gegen Lauf als Ansicht
- Referenz für Aktions-Typen und Ablauf: `workname1` (Rust/thirtyfour, TOML-Aktionsskript: goto, wait, click+count, type, press+mods, clear, hover, scroll, scroll_to, read, read_attr, eval; Ergebnis-CSV pro Aktion; Query-Timeout)

## Sprache ✅

- [x] UI und Kern-Meldungen auf Englisch (Standard), Deutsch umschaltbar in Einstellungen → Anzeige → Sprache
- [x] Wörterbücher: `src/i18n/de.ts` (UI), `core/postscope/i18n.py` (Fehler, ⚑-Notizen, Berichte, Testergebnisse)

## Polishing (laufend, nach den Funktionen)

- [x] Spaltenbreiten der Panes per Drag, Breiten merken (localStorage, Doppelklick = Standard)
- [x] Suche in der Request-Liste mit Glob (`*/find/*/userdata`) und `re:`
- [x] Spaltenbreiten innerhalb der Request-Liste per Drag am Spaltenkopf (Pfad nimmt den Rest, localStorage `postscope.listCols`, Doppelklick = Standard)
- [x] Wiederholte Requests hervorheben (gleicher Inhalt wie Vorgänger; ignorierte Felder + Timestamps einstellbar)
- [x] Tastaturkürzel: Strg+F / `/` Suche, j/k ↑/↓ Home/End Auswahl, 1–4 Tabs, f Live folgen, c curl, u URL, `?` Übersicht (⌨ oben)
- [x] Kontextmenü (Rechtsklick): Request-Zeile (URL, curl, Bodies, Endpunkt), URL im Detail, Header (Wert/Name/Zeile, „Alle kopieren“), JSON-Baum (Wert, kompakt, Schlüssel, JSON-Pfad `$.a[0]["x-y"]`)
- [x] Virtuelles Scrollen in der Request-Liste (feste Zeilenhöhe 24 px, nur sichtbare Zeilen + Puffer; getestet mit 20 000 Einträgen)
- [x] Zeitzone (lokal, UTC, IANA-Name) + Datumsformat (ISO/EU/US) + Millisekunden einstellbar (Einstellungen → Anzeige); gilt für Liste, Detail, Diff, JSON-Timestamps, Automation und Berichts-Exporte (Kern: `timefmt.py`, `tzdata` für Windows)
