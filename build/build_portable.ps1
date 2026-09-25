<#
Builds the portable LeadGen folder + zip.

  powershell -File build\build_portable.ps1 -Channel dev|release [-Node <node.exe>] [-SkipEngine]

  dev     license gate disabled (LEADGEN_CHANNEL=dev), exe is LeadGen-DEV.exe, window titles get
          " - DEV (not for distribution)". Never hand this out.
  release license required. FAILS CLOSED: refuses to build while PUBLIC_KEY_B64 in
          leadgen\licensing\pubkey.py is empty (this script never edits that file).

Output: dist\LeadGen\<exe>, dist\LeadGen-portable-<version>[-dev].zip. Data dir = <exe dir>\data, created on
first run; the zip never contains a data\ folder. Version comes from the VERSION file.
Publisher metadata: company "Arth", product "LeadGen". No e-mail address in any binary metadata.
Optional signing (off by default): env LEADGEN_SIGN_THUMBPRINT (signtool /sha1) - see docs\INSTALL.md.
#>
param(
  [ValidateSet("dev", "release")][string]$Channel = "dev",
  [string]$Node = "",
  [switch]$SkipEngine
)
$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $root
$py = Join-Path $root "venv\Scripts\python.exe"
if (-not (Test-Path $py)) { throw "venv missing: $py" }
$version = (Get-Content (Join-Path $root "VERSION") -Raw).Trim()
if ($version -notmatch '^\d+\.\d+\.\d+$') { throw "VERSION must look like 1.2.3 (got '$version')" }

if ($Channel -eq "release") {
  $pk = Get-Content (Join-Path $root "leadgen\licensing\pubkey.py") -Raw
  if ($pk -notmatch 'PUBLIC_KEY_B64\s*=\s*"([^"]+)"') {
    throw "RELEASE BUILD REFUSED: PUBLIC_KEY_B64 in leadgen\licensing\pubkey.py is empty. Embed the production Ed25519 public key (and SERVER_URL) first; the app would fail closed otherwise."
  }
  if ($pk -match 'SERVER_URL\s*=\s*"https://([^"/]+)') { $srvHost = $Matches[1] } else { throw "RELEASE BUILD REFUSED: SERVER_URL in leadgen\licensing\pubkey.py must be an https:// address." }
  if ($srvHost -match '\.invalid$') { throw "RELEASE BUILD REFUSED: SERVER_URL in leadgen\licensing\pubkey.py is still the .invalid placeholder. Set the deployed license server address." }
}

$exeBase = if ($Channel -eq "dev") { "LeadGen-DEV" } else { "LeadGen" }
$work = Join-Path $root "build\work"
$dist = Join-Path $root "dist"
if (Test-Path $work) { Remove-Item -Recurse -Force $work }
New-Item -ItemType Directory -Force $work | Out-Null
if (Test-Path (Join-Path $dist "LeadGen")) { Remove-Item -Recurse -Force (Join-Path $dist "LeadGen") }
New-Item -ItemType Directory -Force $dist | Out-Null

# --- icon
$ico = Join-Path $root "build\leadgen.ico"
if (-not (Test-Path $ico)) { & $py (Join-Path $root "build\make_icon.py") $ico; if ($LASTEXITCODE) { throw "icon failed" } }

# --- version resource (company Arth, product LeadGen, no e-mail)
$v = $version.Split("."); $vt = "$($v[0]), $($v[1]), $($v[2]), 0"
$desc = if ($Channel -eq "dev") { "LeadGen (DEV - not for distribution)" } else { "LeadGen" }
@"
VSVersionInfo(
  ffi=FixedFileInfo(filevers=($vt), prodvers=($vt), mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'Arth'),
      StringStruct('FileDescription', '$desc'),
      StringStruct('FileVersion', '$version.0'),
      StringStruct('InternalName', '$exeBase'),
      StringStruct('LegalCopyright', 'Copyright (c) Arth'),
      StringStruct('OriginalFilename', '$exeBase.exe'),
      StringStruct('ProductName', 'LeadGen'),
      StringStruct('ProductVersion', '$version.0')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ])
"@ | Set-Content -Encoding UTF8 (Join-Path $work "version_info.txt")

# --- runtime hook: channel marker (+ title mark in dev)
$hook = @"
import os
os.environ['LEADGEN_CHANNEL'] = '$Channel'
"@
if ($Channel -eq "dev") {
  $hook += @"

os.environ.setdefault('LEADGEN_DEV_BUILD', '1')
try:
    from PySide6 import QtWidgets as _qw
    _orig = _qw.QWidget.setWindowTitle
    def _title(self, t, _o=_orig):
        _o(self, t if 'DEV' in t else t + ' - DEV (not for distribution)')
    _qw.QWidget.setWindowTitle = _title
except Exception:
    pass
"@
}
$hook | Set-Content -Encoding UTF8 (Join-Path $work "rthook_channel.py")

# --- PyInstaller
& $py -m PyInstaller --noconfirm --clean --onedir --windowed --name $exeBase `
  --icon $ico --version-file (Join-Path $work "version_info.txt") `
  --distpath $dist --workpath (Join-Path $work "pyi") --specpath $work `
  --runtime-hook (Join-Path $work "rthook_channel.py") `
  --add-data "$root\leadgen\resources;leadgen\resources" `
  --collect-submodules leadgen --exclude-module pytest --exclude-module tests `
  --collect-submodules selenium --collect-submodules keyring --collect-submodules google_auth_oauthlib `
  --collect-submodules googleapiclient --collect-data googleapiclient --collect-submodules google.oauth2 `
  --collect-submodules google.auth --collect-submodules segno --collect-submodules bs4 `
  --hidden-import keyring.backends.Windows --hidden-import selenium.webdriver.chrome.webdriver `
  --hidden-import selenium.webdriver.chrome.service --hidden-import selenium.webdriver.chrome.options `
  (Join-Path $root "build\entry.py")
if ($LASTEXITCODE) { throw "PyInstaller failed" }

# --- fail the build if modules the app imports dynamically are missing from the bundle
$toc = Join-Path $work "pyi\$exeBase\PYZ-00.toc"
$required = @("selenium.webdriver.chrome.webdriver","selenium.webdriver.chrome.service","selenium.webdriver.chrome.options",
              "keyring.backends.Windows","bs4","openpyxl","cryptography","googleapiclient.discovery","google_auth_oauthlib.flow","segno")
$tocText = Get-Content $toc -Raw
$missing = $required | Where-Object { $tocText -notmatch [regex]::Escape("'" + $_ + "'") }
if ($missing) { throw "Bundle is missing modules: $($missing -join ', ')" }
$out = Join-Path $dist "LeadGen"
Move-Item (Join-Path $dist $exeBase) $out

# --- engine (node.exe + wa_engine + production node_modules)
if (-not $SkipEngine) {
  $a = @{ Out = (Join-Path $out "engine") }
  if ($Node) { $a.Node = $Node }
  & (Join-Path $PSScriptRoot "prepare_engine.ps1") @a
}

# --- docs, channel marker
Copy-Item (Join-Path $root "THIRD_PARTY_NOTICES.md") $out -ErrorAction SilentlyContinue
Copy-Item (Join-Path $root "README.md") $out -ErrorAction SilentlyContinue
@{ channel = $Channel; version = $version } | ConvertTo-Json | Set-Content -Encoding UTF8 (Join-Path $out "channel.json")

# --- optional signing (off unless LEADGEN_SIGN_THUMBPRINT is set)
if ($env:LEADGEN_SIGN_THUMBPRINT) {
  $st = (Get-Command signtool.exe -ErrorAction Stop).Source
  & $st sign /sha1 $env:LEADGEN_SIGN_THUMBPRINT /fd SHA256 /tr http://timestamp.digicert.com /td SHA256 (Join-Path $out "$exeBase.exe")
  if ($LASTEXITCODE) { throw "signing failed" }
}

# --- zip (defensive: never ship a data folder)
if (Test-Path (Join-Path $out "data")) { throw "dist\LeadGen\data exists - refusing to zip owner data" }
$suffix = if ($Channel -eq "dev") { "-dev" } else { "" }
$zip = Join-Path $dist "LeadGen-portable-$version$suffix.zip"
if (Test-Path $zip) { Remove-Item -Force $zip }
Compress-Archive -Path $out -DestinationPath $zip -CompressionLevel Optimal
"{0}: folder {1:N1} MB, zip {2:N1} MB -> {3}" -f $Channel,
  ((Get-ChildItem $out -Recurse -File | Measure-Object Length -Sum).Sum / 1MB), ((Get-Item $zip).Length / 1MB), $zip
