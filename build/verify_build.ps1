<#
Verifies the built portable app (from its zip) against a brand-new empty data dir.
  powershell -File build\verify_build.ps1
Checks: window title present + first-run wizard reachable; data created next to the exe;
no files written to AppData; no stray node.exe after exit; zip has no data\ folder / owner data.
Extracts the zip to a temp folder so dist stays clean.
#>
$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$version = (Get-Content (Join-Path $root "VERSION") -Raw).Trim()
$src = Join-Path $root "dist\LeadOutreach"
$ch = (Get-Content (Join-Path $src "channel.json") -Raw | ConvertFrom-Json).channel
$exeName = if ($ch -eq "dev") { "LeadOutreach-DEV.exe" } else { "LeadOutreach.exe" }
$sfx = if ($ch -eq "dev") { "-dev" } else { "" }
$zip = Join-Path $root "dist\LeadOutreach-portable-$version$sfx.zip"
$script:fail = @()
function Check($ok, $msg) { if ($ok) { "PASS  $msg" } else { "FAIL  $msg"; $script:fail += $msg } }

$tmp = Join-Path $env:TEMP ("lg_verify_" + [guid]::NewGuid().ToString("N").Substring(0, 8))
New-Item -ItemType Directory $tmp | Out-Null
Expand-Archive $zip $tmp
$app = Join-Path $tmp "LeadOutreach"
$exe = Join-Path $app $exeName
Check (Test-Path $exe) "$exeName present in zip"
Check (-not (Test-Path (Join-Path $app "data"))) "zip has no data folder"
Check (Test-Path (Join-Path $app "engine\node\node.exe")) "engine\node\node.exe bundled"
Check (Test-Path (Join-Path $app "engine\wa_engine\bridge.js")) "engine\wa_engine\bridge.js bundled"
$bad = @(Get-ChildItem $app -Recurse -File -Include *.db, *.sqlite, license.dat -ErrorAction SilentlyContinue)
Check ($bad.Count -eq 0) "no owner data files (*.db, license.dat) in zip"

function Snap($p) { if (Test-Path $p) { Get-ChildItem $p -Recurse -File -ErrorAction SilentlyContinue | Select-Object -ExpandProperty FullName } }
$roots = @($env:APPDATA, $env:LOCALAPPDATA) | ForEach-Object { Join-Path $_ "LeadOutreach" }
$before = @($roots | ForEach-Object { Snap $_ })
$nodesBefore = @(Get-Process node -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Id)

$p = Start-Process $exe -WorkingDirectory $app -PassThru
$start = Get-Date
$title = ""
for ($i = 0; $i -lt 40 -and -not $title; $i++) {
  Start-Sleep -Milliseconds 500
  if ($p.HasExited) { break }
  $p.Refresh()
  $title = $p.MainWindowTitle
}
Check (-not $p.HasExited) "process stayed running (no crash on start)"
Check ([bool]$title) "window title present: '$title'"
if ($ch -eq "dev") { Check ($title -match "DEV") "dev title is marked DEV" }
Check ($title -match "Welcome to LeadOutreach") "first-run wizard reachable (title contains Welcome to LeadOutreach)"
Start-Sleep -Seconds 2
Check (Test-Path (Join-Path $app "data\leadgen.db")) "data\leadgen.db created next to the exe"
$after = @($roots | ForEach-Object { Snap $_ })
Check (@($after).Count -eq @($before).Count) "no files written under AppData\Roaming|Local\LeadOutreach"
$newDirs = @(Get-ChildItem $env:APPDATA, $env:LOCALAPPDATA -Directory -ErrorAction SilentlyContinue |
  Where-Object { $_.LastWriteTime -gt $start -and $_.Name -match "leadgen" })
Check ($newDirs.Count -eq 0) "no leadgen-named folder touched in AppData"

$null = $p.CloseMainWindow()
Start-Sleep -Seconds 3
if (-not $p.HasExited) { Stop-Process -Id $p.Id -Force; Start-Sleep -Seconds 1 }
$stray = @(Get-Process node -ErrorAction SilentlyContinue | Where-Object { $nodesBefore -notcontains $_.Id -and $_.Path -like "$app*" })
Check ($stray.Count -eq 0) "no stray node.exe from the app folder after exit"

"sizes: zip {0:N1} MB, folder {1:N1} MB, exe {2:N1} MB" -f ((Get-Item $zip).Length / 1MB),
  ((Get-ChildItem $src -Recurse -File | Measure-Object Length -Sum).Sum / 1MB), ((Get-Item (Join-Path $src $exeName)).Length / 1MB)
Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
if ($script:fail.Count) { "VERIFY FAILED ($($script:fail.Count))"; exit 1 } else { "VERIFY OK" }
