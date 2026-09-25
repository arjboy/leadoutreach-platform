<#
Builds the portable LeadOutreach folder + zip.

  powershell -File build\build_portable.ps1 -Channel dev|release [-Node <node.exe>] [-SkipEngine]

  dev     license gate disabled (LEADGEN_CHANNEL=dev), exe is LeadOutreach-DEV.exe, window titles get
          " - DEV (not for distribution)". Never hand this out.
  release license required. FAILS CLOSED: refuses to build while PUBLIC_KEY_B64 in
          leadgen\licensing\pubkey.py is empty (this script never edits that file).

Output: dist\LeadOutreach\<exe>, dist\LeadOutreach-portable-<version>[-dev].zip. Data dir = <exe dir>\data, created on
first run; the zip never contains a data\ folder. Version comes from the VERSION file.
Publisher metadata: company "Arth", product "LeadOutreach". No e-mail address in any binary metadata.
Optional Google sign-in client: if build\oauth_client.json exists (gitignored, never committed, never in a source
zip) it is validated (must be a Google "Desktop app" client) and bundled as leadgen
esources\oauth_client.json.
Not required; dev builds without it work (users import their own client or use SMTP). See docs\GOOGLE_OAUTH_SETUP.md.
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
  if ($pk -notmatch 'MANIFEST_PUBKEY_B64\s*=\s*"([^"]+)"') { throw "RELEASE BUILD REFUSED: MANIFEST_PUBKEY_B64 in leadgen\licensing\pubkey.py is empty (a frozen release fails closed with no_manifest). Run build\make_manifest.py --new-key first." }
  $manifestPub = $Matches[1]
  $manifestKey = Join-Path $root "build\release_manifest.key"
  if (-not (Test-Path $manifestKey)) { throw "RELEASE BUILD REFUSED: build\release_manifest.key (private manifest signing key) not found." }
  if ($pk -match 'SERVER_URL\s*=\s*"https://([^"/]+)') { $srvHost = $Matches[1] } else { throw "RELEASE BUILD REFUSED: SERVER_URL in leadgen\licensing\pubkey.py must be an https:// address." }
  if ($srvHost -match '\.invalid$') { throw "RELEASE BUILD REFUSED: SERVER_URL in leadgen\licensing\pubkey.py is still the .invalid placeholder. Set the deployed license server address." }
}

# --- optional bundled Google OAuth client (validated up front so a bad file fails the build early)
$oauthSrc = Join-Path $root "build\oauth_client.json"
if (Test-Path $oauthSrc) {
  try { $oc = Get-Content $oauthSrc -Raw | ConvertFrom-Json } catch { throw "build\oauth_client.json is not valid JSON. Re-download it from Google Cloud Console." }
  if ($oc.PSObject.Properties.Name -contains "web" -and -not ($oc.PSObject.Properties.Name -contains "installed")) {
    throw "build\oauth_client.json is a 'Web application' client. LeadOutreach needs a 'Desktop app' OAuth client - create one in Google Cloud Console and download its JSON."
  }
  $inst = $oc.installed
  if (-not $inst) { throw "build\oauth_client.json is not a Google 'Desktop app' OAuth client file (no 'installed' section)." }
  $bad = @("client_id", "auth_uri", "token_uri", "redirect_uris") | Where-Object { -not $inst.$_ }
  if ($bad) { throw "build\oauth_client.json is missing required fields: $($bad -join ', ')." }
}

$exeBase = if ($Channel -eq "dev") { "LeadOutreach-DEV" } else { "LeadOutreach" }
$work = Join-Path $root "build\work"
$dist = Join-Path $root "dist"
if (Test-Path $work) { Remove-Item -Recurse -Force $work }
New-Item -ItemType Directory -Force $work | Out-Null
if (Test-Path (Join-Path $dist "LeadOutreach")) { Remove-Item -Recurse -Force (Join-Path $dist "LeadOutreach") }
New-Item -ItemType Directory -Force $dist | Out-Null

# --- Gmail discovery document only (static_discovery); the other ~500 Google API documents are not bundled
$gmailDoc = (& $py -c "import googleapiclient,os;print(os.path.join(os.path.dirname(googleapiclient.__file__),'discovery_cache','documents','gmail.v1.json'))").Trim()
if (-not (Test-Path $gmailDoc)) { throw "gmail.v1.json discovery document not found: $gmailDoc" }

# --- icon
$ico = Join-Path $root "leadgen\resources\brand\app.ico"
if (-not (Test-Path $ico)) { throw "brand icon missing: $ico" }

# --- version resource (company Arth, product LeadOutreach, no e-mail)
$v = $version.Split("."); $vt = "$($v[0]), $($v[1]), $($v[2]), 0"
$desc = if ($Channel -eq "dev") { "LeadOutreach (DEV - not for distribution)" } else { "LeadOutreach" }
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
      StringStruct('ProductName', 'LeadOutreach'),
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
  --collect-submodules googleapiclient --add-data "$gmailDoc;googleapiclient\discovery_cache\documents" --collect-submodules google.oauth2 `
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
$out = Join-Path $dist "LeadOutreach"
if ($exeBase -ne "LeadOutreach") { Move-Item (Join-Path $dist $exeBase) $out }  # release: PyInstaller already wrote dist\LeadOutreach

# --- engine (node.exe + wa_engine + production node_modules)
if (-not $SkipEngine) {
  $a = @{ Out = (Join-Path $out "engine") }
  if ($Node) { $a.Node = $Node }
  & (Join-Path $PSScriptRoot "prepare_engine.ps1") @a
}

# --- bundled Google OAuth client (optional; contents are never printed)
if (Test-Path $oauthSrc) {
  $resDir = Get-ChildItem $out -Recurse -Filter "oauth_client.example.json" | Select-Object -First 1 | ForEach-Object { $_.DirectoryName }
  if (-not $resDir) { throw "Cannot find leadgen
esources in the bundle to place oauth_client.json" }
  Copy-Item $oauthSrc (Join-Path $resDir "oauth_client.json") -Force
  "Bundled Google OAuth client -> $resDir\oauth_client.json"
} else {
  "No build\oauth_client.json: Google sign-in ships without a bundled client (SMTP and Import still work)."
}

# --- docs, channel marker
Copy-Item (Join-Path $root "THIRD_PARTY_NOTICES.md") $out -ErrorAction SilentlyContinue
Copy-Item (Join-Path $root "README.md") $out -ErrorAction SilentlyContinue
@{ channel = $Channel; version = $version } | ConvertTo-Json | Set-Content -Encoding UTF8 (Join-Path $out "channel.json")

# --- keep only Gmail's discovery document (PyInstaller's googleapiclient hook bundles ~600 others)
Get-ChildItem (Join-Path $out "_internal\googleapiclient\discovery_cache\documents") -Filter *.json -ErrorAction SilentlyContinue | Where-Object { $_.Name -ne "gmail.v1.json" } | Remove-Item -Force

# --- optional signing (off unless LEADGEN_SIGN_THUMBPRINT is set)
if ($env:LEADGEN_SIGN_THUMBPRINT) {
  $st = (Get-Command signtool.exe -ErrorAction Stop).Source
  & $st sign /sha1 $env:LEADGEN_SIGN_THUMBPRINT /fd SHA256 /tr http://timestamp.digicert.com /td SHA256 (Join-Path $out "$exeBase.exe")
  if ($LASTEXITCODE) { throw "signing failed" }
}

# --- signed integrity manifest (release only). MUST be the LAST step that touches the exe (after signing):
#     any later change to LeadOutreach.exe / runtime DLL invalidates it and the release exe then fails closed.
if ($Channel -eq "release") {
  $mo = & $py (Join-Path $root "build\make_manifest.py") --sign-key $manifestKey --root $out --frozen "$exeBase.exe"
  if ($LASTEXITCODE) { throw "manifest generation failed" }
  if (-not ($mo -match [regex]::Escape($manifestPub))) { throw "build\release_manifest.key does not match MANIFEST_PUBKEY_B64 in pubkey.py - the built app would refuse to start." }
  $mo | Where-Object { $_ -notmatch "MANIFEST_PUBKEY" }
}

# --- zip (defensive: never ship a data folder)
if (Test-Path (Join-Path $out "data")) { throw "dist\LeadOutreach\data exists - refusing to zip owner data" }
$suffix = if ($Channel -eq "dev") { "-dev" } else { "" }
$zip = Join-Path $dist "LeadOutreach-portable-$version$suffix.zip"
if (Test-Path $zip) { Remove-Item -Force $zip }
Compress-Archive -Path $out -DestinationPath $zip -CompressionLevel Optimal
"{0}: folder {1:N1} MB, zip {2:N1} MB -> {3}" -f $Channel,
  ((Get-ChildItem $out -Recurse -File | Measure-Object Length -Sum).Sum / 1MB), ((Get-Item $zip).Length / 1MB), $zip
