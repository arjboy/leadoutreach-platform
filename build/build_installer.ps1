<#
Compiles dist\LeadOutreach-Setup-<version>.exe from dist\LeadOutreach (run build_portable.ps1 first).
  powershell -File build\build_installer.ps1
Installs Inno Setup via `winget install JRSoftware.InnoSetup` ONLY if ISCC.exe is not found.
Optional signing (off by default): env LEADGEN_SIGN_THUMBPRINT -> signtool sign /sha1 ... on the setup exe.
#>
$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$version = (Get-Content (Join-Path $root "VERSION") -Raw).Trim()
$app = Join-Path $root "dist\LeadOutreach"
$ch = Get-Content (Join-Path $app "channel.json") -Raw | ConvertFrom-Json
$exe = if ($ch.channel -eq "dev") { "LeadOutreach-DEV.exe" } else { "LeadOutreach.exe" }
$suffix = if ($ch.channel -eq "dev") { "-dev" } else { "" }
if (-not (Test-Path (Join-Path $app $exe))) { throw "$exe missing in dist\LeadOutreach - run build_portable.ps1" }

function Find-Iscc {
  $c = @("$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe", "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe")
  foreach ($p in $c) { if (Test-Path $p) { return $p } }
  $g = Get-Command ISCC.exe -ErrorAction SilentlyContinue
  if ($g) { return $g.Source }
  return $null
}
$iscc = Find-Iscc
if (-not $iscc) {
  Write-Host "Inno Setup not found - installing via winget (JRSoftware.InnoSetup)..."
  winget install --id JRSoftware.InnoSetup -e --silent --accept-package-agreements --accept-source-agreements
  $iscc = Find-Iscc
  if (-not $iscc) { throw "Inno Setup install failed; install it manually from https://jrsoftware.org/isdl.php" }
}
& $iscc "/DAppVersion=$version" "/DExeName=$exe" "/DSuffix=$suffix" (Join-Path $PSScriptRoot "installer.iss")
if ($LASTEXITCODE) { throw "ISCC failed" }
$setup = Join-Path $root "dist\LeadOutreach-Setup-$version$suffix.exe"
if ($env:LEADGEN_SIGN_THUMBPRINT) {
  & (Get-Command signtool.exe -ErrorAction Stop).Source sign /sha1 $env:LEADGEN_SIGN_THUMBPRINT /fd SHA256 /tr http://timestamp.digicert.com /td SHA256 $setup
}
"{0:N1} MB -> {1}" -f ((Get-Item $setup).Length / 1MB), $setup
