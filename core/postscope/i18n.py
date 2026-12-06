"""Core messages (errors, ⚑ rule notes, reports, test results): English source texts, German table.

tr("Text {name}", name=x) translates and fills str.format placeholders. The language follows
the setting ui.language (set_language() at startup and on settings changes). Missing
translations fall back to English. Texts stored at capture time (⚑ notes) keep their language.
"""
from __future__ import annotations

_lang = "en"


def set_language(lang: str | None) -> None:
    global _lang
    _lang = lang if lang in ("en", "de") else "en"


def language() -> str:
    return _lang


def tr(text: str, **kw: object) -> str:
    s = DE.get(text, text) if _lang == "de" else text
    return s.format(**kw) if kw else s


DE: dict[str, str] = {
    # ---------- API ----------
    "Proxy port applied": "Proxy-Port übernommen",
    "Proxy port could not be set: {err}": "Proxy-Port konnte nicht gesetzt werden: {err}",
    "API port takes effect after restarting the app": "API-Port wird nach Neustart der App aktiv",
    "Flow not found": "Flow nicht gefunden",
    "Unknown format: {fmt}": "Unbekanntes Format: {fmt}",
    "No requests selected": "Keine Requests ausgewählt",
    "Rule not found": "Regel nicht gefunden",
    "decision must be resume or drop": "decision muss resume oder drop sein",
    "No longer held (timeout or already decided)": "Nicht mehr angehalten (Timeout oder bereits entschieden)",
    "Unknown profile: {name}": "Unbekanntes Profil: {name}",
    "Test not found": "Test nicht gefunden",
    "Not a PostScope test file (JSON export)": "Keine PostScope-Testdatei (JSON-Export)",
    "Test is running": "Test läuft gerade",
    "CA not created yet": "CA noch nicht erzeugt",
    "New test": "Neuer Test",
    # ---------- browser ----------
    "NSS certutil not found": "NSS-certutil nicht gefunden",
    "Certificate installed in the test profile": "Zertifikat im Testprofil installiert",
    "certutil failed: {err}": "certutil fehlgeschlagen: {err}",
    "No {kind} browser found. Please set the path in the settings.":
        "Kein {kind}-Browser gefunden. Bitte Pfad in den Einstellungen angeben.",
    "The certificate could not be installed automatically. On the opened page mitm.it download the Firefox "
    "certificate and confirm 'Trust this CA to identify websites'. This is needed only once per test profile.":
        "Zertifikat konnte nicht automatisch installiert werden. Auf der geöffneten Seite mitm.it das "
        "Firefox-Zertifikat herunterladen und 'Websites identifizieren' bestätigen. Das ist pro Testprofil nur einmal nötig.",
    # ---------- LAN mode, upstream proxy ----------
    "PostScope: LAN access is off": "PostScope: LAN-Zugriff ist aus",
    "PostScope: only clients from private networks are allowed": "PostScope: Nur Clients aus privaten Netzen sind erlaubt",
    "PostScope: devices in the network can't reach this PC's local services through the proxy.":
        "PostScope: Geräte im Netzwerk können über den Proxy keine lokalen Dienste dieses PCs erreichen.",
    "Upstream proxy must look like http://proxy.example.com:3128": "Upstream-Proxy muss wie http://proxy.example.com:3128 aussehen",
    "Proxy credentials must be user:password": "Proxy-Zugangsdaten müssen benutzer:passwort sein",
    # ---------- cut_upload (partial.py) ----------
    "upload cut after {n} of {total} B, both sides hang {s:.0f} s{extra}":
        "Upload nach {n} von {total} B abgebrochen, beide Seiten hängen {s:.0f} s{extra}",
    "server: {report}": "Server: {report}",
    "server not reachable: {err}": "Server nicht erreichbar: {err}",
    "sending failed: {err}": "Senden fehlgeschlagen: {err}",
    "server answered after {s:.1f} s: {line}": "Server hat nach {s:.1f} s geantwortet: {line}",
    "server closed the connection after {s:.1f} s": "Server hat die Verbindung nach {s:.1f} s geschlossen",
    "server kept waiting for the rest of the body ({s:.0f} s)": "Server hat auf den Rest des Bodys gewartet ({s:.0f} s)",
    "server reset the connection after {s:.1f} s ({err})": "Server hat die Verbindung nach {s:.1f} s zurückgesetzt ({err})",
    "Upstream proxy refused CONNECT: {line}": "Upstream-Proxy hat CONNECT abgelehnt: {line}",
    # ---------- rules, settings ----------
    "{name} must be a number": "{name} muss eine Zahl sein",
    "Enter the upstream proxy without user name, password or path; credentials go into the separate field":
        "Upstream-Proxy ohne Benutzername, Passwort oder Pfad eingeben; Zugangsdaten gehören in das eigene Feld",
    "error: {err}": "Fehler: {err}",
    # ---------- scenario sequence ----------
    "Stop the running sequence first": "Zuerst die laufende Abfolge stoppen",
    "Item {n}: {err}": "Eintrag {n}: {err}",
    "Sequence is already running": "Die Abfolge läuft bereits",
    "No scenarios loaded": "Keine Szenarien geladen",
    "Sequence is not running": "Die Abfolge läuft nicht",
    "No such scenario in the sequence": "Dieses Szenario gibt es in der Abfolge nicht",
    "Packet simulation skipped: {what}": "Paket-Simulation übersprungen: {what}",
    "Packet simulation not started: {err}": "Paket-Simulation nicht gestartet: {err}",
    "Test could not be started: {err}": "Test konnte nicht gestartet werden: {err}",
    # ---------- packet simulation (root helper) ----------
    "No network interface with a default route found": "Keine Netzwerkschnittstelle mit Standardroute gefunden",
    "cgroup v2 (unified hierarchy) required": "cgroup v2 (unified hierarchy) erforderlich",
    "Existing traffic control setup found, not touched: {list}. PostScope only replaces the kernel's default qdiscs. Remove that setup first (e.g. tc qdisc del dev <dev> root) or run the simulation on another machine.":
        "Vorhandene Traffic-Control-Einrichtung gefunden, nicht verändert: {list}. PostScope ersetzt nur die Standard-Qdiscs "
        "des Kernels. Diese Einrichtung zuerst entfernen (z. B. tc qdisc del dev <dev> root) oder die Simulation auf einem "
        "anderen Rechner laufen lassen.",
    # ---------- rule validation, resend, search ----------
    "Find text is empty": "Suchtext ist leer",
    "Redirect target must be a URL like https://staging.example.com": "Umleitungsziel muss eine URL wie https://staging.example.com sein",
    "{n}× in the URL": "{n}× in der URL",
    "{n}× in the body": "{n}× im Body",
    "result is not a valid URL, unchanged": "Ergebnis ist keine gültige URL, unverändert",
    "Phases": "Phasen",
    "connect": "Verbindungsaufbau",
    "waiting": "Warten",
    "upload": "Upload",
    "download": "Download",
    "connection reused": "Verbindung wiederverwendet",
    "Invalid regular expression: {err}": "Ungültiger regulärer Ausdruck: {err}",
    "↻ resend of #{id}": "↻ erneut gesendet von #{id}",
    "WebSocket messages can't be resent": "WebSocket-Nachrichten können nicht erneut gesendet werden",
    "URL must start with http:// or https://": "Die URL muss mit http:// oder https:// beginnen",
    "Invalid URL: {err}": "Ungültige URL: {err}",
    "The request body was stored truncated, it can't be resent unchanged":
        "Der Request-Body wurde gekürzt gespeichert und kann nicht unverändert erneut gesendet werden",
    # ---------- scenario files ----------
    "Not a PostScope scenario file": "Keine PostScope-Szenario-Datei",
    "not an object": "kein Objekt",
    "Rule {n} skipped: {err}": "Regel {n} übersprungen: {err}",
    "Packet simulation profile skipped: {err}": "Profil der Paket-Simulation übersprungen: {err}",
    "Test {n} skipped: no steps": "Test {n} übersprungen: keine Schritte",
    "{n} rules": "{n} Regeln",
    "settings": "Einstellungen",
    "packet simulation profile": "Profil der Paket-Simulation",
    "Packet simulation: the profile is loaded in the dialog, start it there (needs root).":
        "Paket-Simulation: Das Profil ist im Dialog geladen, dort starten (braucht Root).",
    "browser throttling": "Browser-Drosselung",
    "Browser throttling not applied: {err}": "Browser-Drosselung nicht gesetzt: {err}",
    "Network preset {name} not applied: packet mode needs root, choose it in the top bar.":
        "Netz-Vorlage {name} nicht gesetzt: Der Paket-Modus braucht Root, bitte in der Leiste wählen.",
    "{n} of {total} B sent, then the connection was cut": "{n} von {total} B gesendet, dann Verbindung getrennt",
    "browser retry of {ref}, {ms:.0f} ms after the cut": "Browser-Wiederholung von {ref}, {ms:.0f} ms nach dem Trennen",
    "a cut request": "einem getrennten Request",
    ": cut as well, the error reaches the app": ": ebenfalls getrennt, der Fehler erreicht die App",
    "{n} tests": "{n} Tests",
    # ---------- browser ----------
    "Snap browser detected: the test profile is stored in {path} (snaps can't read hidden folders).":
        "Snap-Browser erkannt: Das Testprofil liegt in {path} (Snaps können keine versteckten Ordner lesen).",
    "Certificate accepted in the test profile via SPKI pinning": "Zertifikat per SPKI-Pinning im Testprofil akzeptiert",
    # ---------- CDP / throttling ----------
    "No Chromium with DevTools port {port} reachable. Start the test browser via PostScope (Chromium/Chrome/Edge, Settings → Browser).":
        "Kein Chromium mit DevTools-Port {port} erreichbar. Testbrowser über PostScope starten (Chromium/Chrome/Edge, Einstellungen → Browser).",
    "No tab is open in the test browser.": "Im Testbrowser ist kein Tab offen.",
    "DevTools connection closed (tab or browser closed?)": "DevTools-Verbindung geschlossen (Tab oder Browser zu?)",
    "{method}: no answer from the browser": "{method}: keine Antwort vom Browser",
    "No Chromium with debug port {port} reachable. Start the browser via PostScope (Chromium/Chrome/Edge). Firefox is not supported.":
        "Kein Chromium mit Debug-Port {port} erreichbar. Browser über PostScope starten (Chromium/Chrome/Edge). Firefox wird nicht unterstützt.",
    # ---------- rules (⚑ notes) ----------
    "Unknown action: {name}": "Unbekannte Aktion: {name}",
    "Unknown phase: {name}": "Unbekannte Phase: {name}",
    "released": "freigegeben",
    "edited": "bearbeitet",
    "dropped": "verworfen",
    "timeout, unchanged": "Timeout, unverändert",
    "held, {decision}": "angehalten, {decision}",
    "outage simulated ({s:.1f} s left)": "Ausfall simuliert (noch {s:.1f} s)",
    "connection cut": "Verbindung getrennt",
    "response {status}": "Antwort {status}",
    "error {status}": "Fehler {status}",
    ", outage {s:.0f} s{where} incl. WebSockets": ", Ausfall {s:.0f} s{where} inkl. WebSockets",
    ", silent outage {s:.0f} s{where} (requests and WebSocket messages hang)":
        ", stiller Ausfall {s:.0f} s{where} (Requests und WebSocket-Nachrichten hängen)",
    " for all hosts": " für alle Hosts",
    ", flight mode {s:.0f} s{where} (browser offline, WebSockets cut)":
        ", Flugmodus {s:.0f} s{where} (Browser offline, WebSockets getrennt)",
    "network switch: response lost, all connections cut": "Netzwechsel: Antwort verloren, alle Verbindungen getrennt",
    ", offline {s:.1f} s": ", {s:.1f} s offline",
    ", then {ms:.0f} ms latency": ", danach {ms:.0f} ms Latenz",
    "request held by a silent outage for {s:.1f} s": "Request {s:.1f} s durch stillen Ausfall angehalten",
    "response held by a silent outage for {s:.1f} s": "Response {s:.1f} s durch stillen Ausfall angehalten",
    "response held back, disconnected after {s:.0f} s{extra}": "Antwort zurückgehalten, nach {s:.0f} s getrennt{extra}",
    "response dropped, connection cut{extra}": "Antwort verworfen, Verbindung getrennt{extra}",
    "{n} of {total} B": "{n} von {total} B",
    # ---------- automation ----------
    "Page doesn't finish loading (timeout)": "Seite lädt nicht fertig (Timeout)",
    "No selector": "Kein Selektor",
    "Element not visible": "Element nicht sichtbar",
    "Element not found: {sel}": "Element nicht gefunden: {sel}",
    "Unknown key: {key}": "Unbekannte Taste: {key}",
    'Text "{want}" not found (is: {got})': "Text „{want}“ nicht gefunden (ist: {got})",
    "Already running (recording or replay)": "Läuft bereits (Aufnahme oder Abspielen)",
    "The script has no steps": "Das Skript hat keine Schritte",
    'Test "{name}" – run {r}/{n}': "Test „{name}“ – Lauf {r}/{n}",
    # ---------- direct mode ----------
    "Direct mode needs a Chromium browser (it records through DevTools).": "Der Direkt-Modus braucht einen Chromium-Browser (er zeichnet über DevTools auf).",
    "Direct mode needs the DevTools port (Settings → Browser).": "Der Direkt-Modus braucht den DevTools-Port (Einstellungen → Browser).",
    "from the browser cache (no network)": "aus dem Browser-Cache (kein Netz)",
    "answered by the service worker": "vom Service Worker beantwortet",
    "canceled by the page": "von der Seite abgebrochen",
    "stream cut by the outage": "Stream durch den Ausfall abgebrochen",
    "stream stalled by a silent outage for {s:.1f} s": "Stream {s:.1f} s durch stillen Ausfall angehalten",
    "direct mode: the Host header can't be kept, the browser sets it from the URL": "Direkt-Modus: Der Host-Header lässt sich nicht behalten, der Browser setzt ihn aus der URL",
    "direct mode: the browser gets the connection error without the first part": "Direkt-Modus: Der Browser bekommt den Verbindungsfehler ohne den ersten Teil",
    # ---------- packet simulation ----------
    "Linux only": "nur Linux",
    "Authorization cancelled or not possible (pkexec)": "Berechtigung abgebrochen oder nicht möglich (pkexec)",
    "Packet level not possible ({err}), the preset runs as Chromium throttling.":
        "Paketebene nicht möglich ({err}), die Vorlage läuft als Chromium-Drosselung.",
    "Helper ended (code {code}): {err}": "Helfer beendet (Code {code}): {err}",
    "No password entered in time": "Kein Passwort rechtzeitig eingegeben",
    "Packet simulation not available: {what}": "Paket-Simulation nicht verfügbar: {what}",
    "Packet simulation could not be set up: {err}": "Paket-Simulation konnte nicht eingerichtet werden: {err}",
    # ---------- HAR ----------
    "Not a HAR file (log.entries missing)": "Keine HAR-Datei (log.entries fehlt)",
    "no response in the HAR file": "keine Antwort in der HAR-Datei",
    # ---------- export report ----------
    "PostScope report": "PostScope-Bericht",
    "masked": "maskiert",
    "(truncated)": "(gekürzt)",
    "Created {created} with PostScope {version} · {n} requests": "Erstellt {created} mit PostScope {version} · {n} Requests",
    "Time": "Zeit",
    "Status": "Status",
    "Duration": "Dauer",
    "Δt to previous": "Δt zum Vorgänger",
    "Rules": "Regeln",
    "Request headers": "Request-Header",
    "Response headers": "Response-Header",
    "Header": "Header",
    "Value": "Wert",
    "Request body": "Request-Body",
    "Message": "Nachricht",
    "Response body": "Response-Body",
    "Changes to previous #{id} ({n})": "Änderungen zum Vorgänger #{id} ({n})",
    "new": "neu",
    "removed": "entfernt",
    "none": "keine",
    "binary, {n} B (base64, start)": "binär, {n} B (Base64, Anfang)",
    "(whole body)": "(ganzer Body)",
}
