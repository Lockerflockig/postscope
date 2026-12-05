"""Build-time check: warn if this Python has known security issues.

Run by build.sh / build.ps1 with the venv interpreter, because PyInstaller
bundles exactly this interpreter (and its ssl module) into postscope-core.
Only warns, never fails the build.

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
    print(f"WARNING: Python {v.major}.{v.minor}.{v.micro} ({v.releaselevel}) has known security issues,")
    print("  e.g. CVE-2026-115557: the ssl module accepts compromised intermediate CAs.")
    print("  This Python is bundled into postscope-core.")
    print(f"  Fix: install Python >= {hint} (or a newer minor version),")
    print("  then delete core/.venv so it is recreated with the new Python.")
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
