"""Build-time check: warn if this Python has known security issues.

Run by build.sh / build.ps1 with the venv interpreter, because PyInstaller
bundles exactly this interpreter (and its ssl module) into postscope-core.
Only warns, never fails the build. Messages are German like the build scripts.

Update KNOWN_FIXED when new CPython security releases appear.
"""
import sys

# minor version -> first patch release without known security issues
KNOWN_FIXED = {
    (3, 12): 16,  # CVE-2026-115557 (ssl accepts compromised intermediate CAs), CVE-2026-115559, CVE-2026-115791, CVE-2026-107784
    (3, 13): 18,
    (3, 14): 10,
    (3, 15): 2,
}
NEWEST_CHECKED = (3, 16)  # 3.16.0 final contains the fixes; newer minors are assumed fine


def main() -> int:
    v = sys.version_info
    minor = (v.major, v.minor)
    fixed = KNOWN_FIXED.get(minor)
    outdated = False
    if fixed is not None:
        outdated = v.micro < fixed
        hint = f"{v.major}.{v.minor}.{fixed}"
    elif minor == NEWEST_CHECKED:
        outdated = v.releaselevel != "final"
        hint = f"{v.major}.{v.minor}.0"
    if not outdated:
        return 0
    print()
    print(f"WARNUNG: Python {v.major}.{v.minor}.{v.micro} ({v.releaselevel}) hat bekannte Sicherheitsluecken,")
    print("  u. a. CVE-2026-115557: das ssl-Modul akzeptiert kompromittierte Zwischen-CAs.")
    print("  Dieses Python wird in postscope-core eingebaut.")
    print(f"  Abhilfe: Python >= {hint} (oder neuere Minor-Version) installieren,")
    print("  dann core/.venv loeschen, damit sie mit dem neuen Python neu angelegt wird.")
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
