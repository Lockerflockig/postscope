# PostScope build script for Windows (PowerShell 5+ or 7+)
#   .\build.ps1            full build: core binary + UI + installer (.msi / .exe)
#   .\build.ps1 -CoreOnly  only build the core binary (for development)
#   .\build.ps1 -SkipCore  reuse an existing core binary
# If scripts are blocked: powershell -ExecutionPolicy Bypass -File .\build.ps1
param(
    [switch]$CoreOnly,
    [switch]$SkipCore
)
$ErrorActionPreference = "Stop"
$Root = $PSScriptRoot
Set-Location $Root

function Step($msg) { Write-Host "`n==> $msg" -ForegroundColor Cyan }
function Fail($msg) { Write-Host "ERROR: $msg" -ForegroundColor Red; exit 1 }

# ---------- tool checks ----------
Step "Checking tools"
$pyExe = $null
$pyArgs = @()
foreach ($cand in @("py -3.14", "py -3.13", "py -3.12", "python", "python3")) {
    $parts = @($cand.Split(" "))
    $exe = $parts[0]
    $extra = @($parts | Select-Object -Skip 1)
    if (-not (Get-Command $exe -ErrorAction SilentlyContinue)) { continue }
    try {
        $ver = & $exe @extra -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
        if ($LASTEXITCODE -eq 0 -and $ver -and ([version]"$ver" -ge [version]"3.12")) { $pyExe = $exe; $pyArgs = $extra; break }
    } catch { }
}
if (-not $pyExe) { Fail "Python >= 3.12 not found (https://www.python.org/downloads/)" }
Write-Host "Python: $pyExe $($pyArgs -join ' ')"
if (-not $CoreOnly) {
    if (-not (Get-Command node -ErrorAction SilentlyContinue)) { Fail "Node.js not found (https://nodejs.org)" }
    if (-not (Get-Command cargo -ErrorAction SilentlyContinue)) { Fail "Rust/cargo not found (https://rustup.rs)" }
    Write-Host "Node: $(node --version)  Rust: $(rustc --version)"
}

# ---------- UI (needed first: it gets bundled into the core for headless mode) ----------
if (-not $CoreOnly -or -not (Test-Path "dist\index.html")) {
    if (Get-Command npm -ErrorAction SilentlyContinue) {
        Step "Installing npm packages and building the UI"
        if (Test-Path "package-lock.json") { npm ci } else { npm install }
        if ($LASTEXITCODE -ne 0) { Fail "npm install failed" }
        npm run build
        if ($LASTEXITCODE -ne 0) { Fail "UI build failed" }
    }
}

# ---------- core ----------
$triple = (rustc -vV | Select-String "^host: ").ToString().Substring(6).Trim()
$sidecar = "src-tauri\binaries\postscope-core-$triple.exe"
if (-not $SkipCore) {
    Step "Building the core (Python venv + PyInstaller)"
    $venvPy = "core\.venv\Scripts\python.exe"
    if (-not (Test-Path $venvPy)) {
        & $pyExe @pyArgs -m venv core\.venv
        if ($LASTEXITCODE -ne 0) { Fail "could not create the venv" }
    }
    & $venvPy core\pycheck.py
    & $venvPy -m pip install --upgrade pip --quiet
    & $venvPy -m pip install -r core\requirements.txt --quiet
    if ($LASTEXITCODE -ne 0) { Fail "pip install failed" }
    Push-Location core
    & .\.venv\Scripts\pyinstaller.exe --noconfirm --clean --distpath dist --workpath build postscope-core.spec
    $rc = $LASTEXITCODE
    Pop-Location
    if ($rc -ne 0) { Fail "PyInstaller failed" }
    New-Item -ItemType Directory -Force -Path "src-tauri\binaries" | Out-Null
    Copy-Item "core\dist\postscope-core.exe" $sidecar -Force
    Write-Host "Core: $sidecar"
}
if ($CoreOnly) { Write-Host "`nDone (core only)." -ForegroundColor Green; exit 0 }
if (-not (Test-Path $sidecar)) { Fail "$sidecar is missing - build without -SkipCore" }

# ---------- app ----------
Step "Building the Tauri app"
npx tauri build
if ($LASTEXITCODE -ne 0) { Fail "Tauri build failed" }

Write-Host "`nDone. Installers:" -ForegroundColor Green
Get-ChildItem "src-tauri\target\release\bundle" -Recurse -Include *.msi, *-setup.exe | ForEach-Object { Write-Host "  $($_.FullName)" }
Write-Host "Run without installing: src-tauri\target\release\postscope.exe"
