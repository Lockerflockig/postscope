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
- [ ] Test unter Windows (Build, Sidecar-Start, Edge/Chrome/Firefox-Start, Pfade)
- [ ] „Download“-Link im Body-Tab öffnet in der Tauri-App nichts → Tauri opener/dialog-Plugin oder Speichern-Dialog
- [ ] Text-Bodies (nicht JSON) im Diff nur als „ganz geändert“ → zeilenweiser Diff
- [ ] Snap-Browser (Ubuntu) können Profile in versteckten Ordnern (`~/.local/...`) nicht lesen → Hinweis in UI oder Profil-Standardpfad außerhalb von Dot-Ordnern
- [ ] Favicon / Fenster-Icon prüfen

## Phase 2 – Manipulation + Export

**Regel-Engine** (pro Endpunkt-Muster, Reihenfolge, an/aus, in DB):
- [ ] Intercept Request: festhalten → in UI bearbeiten (Methode, URL, Header, Body mit Editor) → freigeben / verwerfen; Timeout aus Settings (0 = nie)
- [ ] Intercept Response: ebenso
- [ ] Block: Verbindung trennen oder eigene Antwort (Status, Header, Body)
- [ ] Response abschneiden: nach N Bytes oder X %
- [ ] Verzögerung (fest/zufällig), Ausfallrate (%), Bandbreitenlimit (Streaming im Proxy)
- [ ] Chromium: Netzwerk-Drosselung über CDP (Remote-Debugging-Port beim Start)
- [ ] Anzeige in der Liste, welche Regel gegriffen hat; Originalwerte gespeichert für Vergleich

**Export-Manager:**
- [ ] Auswahl: Sessions/Requests, Felder (URL, Header, Bodies, Timings, Diffs)
- [ ] Kommentare pro Request und pro Bericht
- [ ] Formate: HTML (eigenständig, Bilder eingebettet), Markdown, JSON; PDF über HTML
- [ ] Sensible Header beim Export maskieren (Standard an)

## Phase 3 – Erweiterungen

- [ ] HAR-Import (nachträgliche Analyse ohne Proxy) und HAR-Export
- [ ] Baseline: Request fest als Vergleichsreferenz markieren
- [ ] `tc netem` optional (Linux, pkexec)
- [ ] Firefox-Zertifikat unter Windows/macOS automatisch (NSS-certutil mitliefern)

## Polishing (laufend, nach den Funktionen)

- [ ] Spaltenbreiten der Panes per Drag, Breiten merken
- [ ] Helles Theme / Theme-Umschalter
- [ ] Tastaturkürzel (Session, Suche, Tabs)
- [ ] Kontextmenü: Wert kopieren, JSON-Pfad kopieren, als curl kopieren
- [ ] Virtuelles Scrollen für lange Listen
- [ ] Zeitzone/Format für Timestamps einstellbar
