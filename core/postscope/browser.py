"""Detect and launch Chromium / Firefox with an isolated test profile."""
from __future__ import annotations

import base64
import hashlib
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import serialization

from .i18n import tr

IS_WIN = sys.platform.startswith("win")
IS_MAC = sys.platform == "darwin"


def _win_candidates(*rel: str) -> list[str]:
    roots = [
        os.environ.get("PROGRAMFILES", r"C:\Program Files"),
        os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"),
        os.environ.get("LOCALAPPDATA", ""),
    ]
    return [str(Path(r) / p) for r in roots if r for p in rel]


def candidates(kind: str) -> list[str]:
    if kind == "firefox":
        if IS_WIN:
            return _win_candidates(r"Mozilla Firefox\firefox.exe", r"Firefox Developer Edition\firefox.exe")
        if IS_MAC:
            return [
                "/Applications/Firefox.app/Contents/MacOS/firefox",
                "/Applications/Firefox Developer Edition.app/Contents/MacOS/firefox",
            ]
        return ["firefox", "firefox-esr", "firefox-developer-edition", "librewolf"]
    # chromium family
    if IS_WIN:
        return _win_candidates(
            r"Chromium\Application\chrome.exe",
            r"Google\Chrome\Application\chrome.exe",
            r"Microsoft\Edge\Application\msedge.exe",
            r"BraveSoftware\Brave-Browser\Application\brave.exe",
        )
    if IS_MAC:
        return [
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
        ]
    return ["chromium", "chromium-browser", "google-chrome", "google-chrome-stable", "brave-browser", "microsoft-edge"]


def detect(kind: str) -> list[str]:
    found = []
    for c in candidates(kind):
        p = shutil.which(c) if os.sep not in c and "/" not in c else (c if Path(c).is_file() else None)
        if p and p not in found:
            found.append(p)
    return found


def ca_paths(confdir: Path) -> tuple[Path, Path]:
    return confdir / "mitmproxy-ca-cert.pem", confdir / "mitmproxy-ca-cert.cer"


def spki_hash(ca_pem: Path) -> str:
    """Base64 SHA-256 of the CA public key. mitmproxy signs leaf certs with the
    CA key pair, so leaf SPKI == CA SPKI, which is what Chromium's
    --ignore-certificate-errors-spki-list compares against."""
    cert = x509.load_pem_x509_certificate(ca_pem.read_bytes())
    spki = cert.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    return base64.b64encode(hashlib.sha256(spki).digest()).decode()


def _find_nss_certutil() -> str | None:
    # Windows ships an unrelated certutil.exe; only use NSS certutil on Linux/mac
    if IS_WIN:
        return None
    p = shutil.which("certutil")
    return p


def _firefox_prefs(proxy_port: int) -> str:
    prefs = {
        "network.proxy.type": 1,
        "network.proxy.http": "127.0.0.1",
        "network.proxy.http_port": proxy_port,
        "network.proxy.ssl": "127.0.0.1",
        "network.proxy.ssl_port": proxy_port,
        "network.proxy.share_proxy_settings": True,
        "network.proxy.no_proxies_on": "",
        "network.proxy.allow_hijacking_localhost": True,
        "browser.shell.checkDefaultBrowser": False,
        "browser.aboutwelcome.enabled": False,
        "datareporting.policy.dataSubmissionEnabled": False,
        "toolkit.telemetry.reportingpolicy.firstRun": False,
        "network.captive-portal-service.enabled": False,
        "network.connectivity-service.enabled": False,
        "app.update.enabled": False,
    }
    lines = []
    for k, v in prefs.items():
        val = "true" if v is True else "false" if v is False else (str(v) if isinstance(v, int) else f'"{v}"')
        lines.append(f'user_pref("{k}", {val});')
    return "\n".join(lines) + "\n"


def _firefox_install_cert(profile: Path, ca_pem: Path) -> tuple[bool, str]:
    certutil = _find_nss_certutil()
    if not certutil:
        return False, tr("NSS certutil not found")
    db = f"sql:{profile}"
    try:
        if not (profile / "cert9.db").exists():
            subprocess.run([certutil, "-N", "--empty-password", "-d", db], check=True, capture_output=True, timeout=20)
        subprocess.run(
            [certutil, "-A", "-n", "PostScope mitmproxy CA", "-t", "C,,", "-i", str(ca_pem), "-d", db],
            check=True, capture_output=True, timeout=20,
        )
        return True, tr("Certificate installed in the test profile")
    except (subprocess.SubprocessError, OSError) as e:
        return False, tr("certutil failed: {err}", err=e)


def _spawn(args: list[str]) -> int:
    kwargs: dict = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if IS_WIN:
        kwargs["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
    else:
        kwargs["start_new_session"] = True
    return subprocess.Popen(args, **kwargs).pid  # noqa: S603 - args built from user's own settings


def snap_name(exe: str) -> str | None:
    """Name of the snap if this browser runs as a snap (Ubuntu), else None.

    Covers /snap/bin/<name>, /snap/<name>/... and Ubuntu's wrapper scripts in /usr/bin
    (chromium-browser, firefox) that only start the snap."""
    if IS_WIN or IS_MAC:
        return None
    path = shutil.which(exe) or exe
    parts = Path(path).parts
    if len(parts) > 2 and parts[1] == "snap":
        return Path(path).name if parts[2] == "bin" else parts[2]
    try:
        if os.path.getsize(path) < 20_000:
            head = Path(path).read_text(errors="ignore")
            for line in head.splitlines():
                if "/snap/bin/" in line:
                    return line.split("/snap/bin/", 1)[1].split()[0].strip("\"'")
    except OSError:
        pass
    return None


def default_profile_dir(kind: str, exe: str, data_dir: Path) -> Path:
    """Snap browsers can't read hidden folders in $HOME (~/.local/share/...), so their test
    profile goes into the snap's own writable folder."""
    snap = snap_name(exe)
    if snap:
        return Path.home() / "snap" / snap / "common" / f"postscope-profile-{kind}"
    return data_dir / "profiles" / kind


def launch(settings: dict, data_dir: Path, confdir: Path, proxy_port: int) -> dict:
    kind = settings.get("kind", "chromium")
    exe = settings.get("path") or next(iter(detect(kind)), None)
    if not exe:
        raise RuntimeError(tr("No {kind} browser found. Please set the path in the settings.", kind=kind))
    profile = Path(settings.get("profile_dir") or default_profile_dir(kind, exe, data_dir))
    profile.mkdir(parents=True, exist_ok=True)
    ca_pem, _ = ca_paths(confdir)
    extra = shlex.split(settings.get("extra_args") or "", posix=not IS_WIN)
    start_url = settings.get("start_url") or "about:blank"
    info: dict = {"exe": exe, "profile": str(profile), "kind": kind}
    if not settings.get("profile_dir") and snap_name(exe):
        info["hint"] = tr("Snap browser detected: the test profile is stored in {path} (snaps can't read hidden folders).", path=profile)
    # DevTools endpoint for network throttling; Chromium binds it to 127.0.0.1
    cdp_port = int(settings.get("cdp_port") or 0)
    # direct mode: no proxy in between (real QUIC, DNS, connection handling of the browser);
    # recorded through DevTools, shaped by the packet simulation on the browser's processes
    direct = settings.get("mode") == "direct"
    info["mode"] = "direct" if direct else "proxy"
    if direct and kind == "firefox":
        raise RuntimeError(tr("Direct mode needs a Chromium browser (it records through DevTools)."))
    if direct and not cdp_port:
        raise RuntimeError(tr("Direct mode needs the DevTools port (Settings → Browser)."))
    if direct and start_url != "about:blank":
        # opened by the recording once it is attached, so the first page is recorded too
        info["deferred_url"] = start_url
        start_url = "about:blank"

    if kind == "firefox":
        (profile / "user.js").write_text(_firefox_prefs(proxy_port), encoding="utf-8")
        ok, msg = _firefox_install_cert(profile, ca_pem) if ca_pem.exists() else (False, tr("CA not created yet"))
        info["cert_installed"] = ok
        info["cert_message"] = msg
        if not ok:
            # mitmproxy serves its CA on http://mitm.it when browsing through the proxy
            start_url = "http://mitm.it"
            info["hint"] = tr(
                "The certificate could not be installed automatically. On the opened page mitm.it download the Firefox "
                "certificate and confirm 'Trust this CA to identify websites'. This is needed only once per test profile."
            )
        args = [exe, "-profile", str(profile), "-no-remote", *extra, start_url]
    else:
        proxy_args = [] if direct else [
            f"--proxy-server=http://127.0.0.1:{proxy_port}",
            # also proxy localhost / 127.0.0.1 (Chromium bypasses loopback by default)
            "--proxy-bypass-list=<-loopback>",
        ]
        args = [
            exe,
            f"--user-data-dir={profile}",
            *proxy_args,
            # direct mode: classic DNS, not DNS-over-HTTPS (the DNS faults of the packet simulation
            # redirect port 53; it is also what most users of an app have). Chromium's own DNS
            # client sends real packets to the resolv.conf servers even where glibc would ask
            # systemd-resolved directly (nss-resolve), so the redirect catches them
            *(["--disable-features=DnsOverHttps", "--enable-features=AsyncDns"] if direct else []),
            "--no-first-run",
            "--no-default-browser-check",
            *([f"--remote-debugging-port={cdp_port}"] if cdp_port else []),
            *extra,
            start_url,
        ]
        if ca_pem.exists() and not direct:
            args.insert(2, f"--ignore-certificate-errors-spki-list={spki_hash(ca_pem)}")
            info["cert_installed"] = True
            info["cert_message"] = tr("Certificate accepted in the test profile via SPKI pinning")
    info["pid"] = _spawn(args)
    info["args"] = args
    return info
