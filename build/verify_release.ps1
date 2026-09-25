<#
Verifies the RELEASE build (dist\LeadOutreach + zip + installer). Repeatable; needs no server secrets except the optional scan.
  powershell -File build\verify_release.ps1
Checks: exe name/publisher/no e-mail in metadata; channel.json; oauth client bundled; signed integrity manifest verifies
(frozen layout); zip has no data\ folder; secret/dev-marker scan (build\scan_release.py, uses license-worker\.secrets.production.txt
and build\release_manifest.key when present; values never printed); runtime: activation prompt on a fresh copy, garbage key
refused, env vars cannot switch a release exe to dev / swap keys, tampered exe and missing manifest fail closed.
Live activation with a real key is NOT automated here (needs an admin token): see docs\LICENSING.md "Release verification".
#>
$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$py = Join-Path $root "venv\Scripts\python.exe"
$version = (Get-Content (Join-Path $root "VERSION") -Raw).Trim()
$src = Join-Path $root "dist\LeadOutreach"
$script:fail = @()
function Check($ok, $msg) { if ($ok) { "PASS  $msg" } else { "FAIL  $msg"; $script:fail += $msg } }
$ch = (Get-Content (Join-Path $src "channel.json") -Raw | ConvertFrom-Json).channel
Check ($ch -eq "release") "channel.json says release"
$exe = Join-Path $src "LeadOutreach.exe"
Check ((Test-Path $exe) -and -not (Test-Path (Join-Path $src "LeadOutreach-DEV.exe"))) "LeadOutreach.exe present, no LeadOutreach-DEV.exe"
$vi = (Get-Item $exe).VersionInfo
Check ($vi.CompanyName -eq "Arth" -and $vi.ProductName -eq "LeadOutreach") "exe metadata: company Arth, product LeadOutreach"
Check (($vi | Out-String) -notmatch "@") "no e-mail address in exe version metadata"
Check (Test-Path (Join-Path $src "_internal\leadgen\resources\oauth_client.json")) "oauth_client.json bundled at leadgen\resources"
Check (-not (Test-Path (Join-Path $src "data"))) "no data\ folder in dist\LeadOutreach"
$zip = Join-Path $root "dist\LeadOutreach-portable-$version.zip"
Add-Type -AssemblyName System.IO.Compression.FileSystem
$z = [IO.Compression.ZipFile]::OpenRead($zip)
Check (@($z.Entries | Where-Object { $_.FullName -match '^LeadOutreach[\/]data[\/]' }).Count -eq 0) "zip has no data\ entries"
Check (@($z.Entries | Where-Object { $_.FullName -match 'integrity_manifest\.json$' }).Count -eq 1) "zip contains integrity_manifest.json"
Check (@($z.Entries | Where-Object { $_.FullName -match 'oauth_client\.json$' -and $_.FullName -notmatch 'example' }).Count -eq 1) "zip contains bundled oauth_client.json"
$z.Dispose()
Check (Test-Path (Join-Path $root "dist\LeadOutreach-Setup-$version.exe")) "installer LeadOutreach-Setup-$version.exe present"

# integrity manifest verifies for the real frozen layout (frozen=True, embedded manifest key)
$code = "import sys;from pathlib import Path;sys.path.insert(0,r'$root');from leadgen.licensing import integrity;r=integrity.verify_integrity(Path(r'$src'),Path(r'$src\integrity_manifest.json'),frozen=True);print(r.ok,r.reason,r.bad_files)"
$o = & $py -c $code
Check ($o -match "^True ok") "signed manifest verifies against dist\LeadOutreach ($o)"

& $py (Join-Path $root "build\scan_release.py") $src
Check ($LASTEXITCODE -eq 0) "no owner secrets / dev marker / private e-mail in the built folder (scan_release.py)"

# runtime checks on throwaway copies (fresh data dirs)
$tmp = Join-Path $env:TEMP ("lg_rel_" + [guid]::NewGuid().ToString("N").Substring(0, 8))
function Fresh($n) { $d = Join-Path $tmp $n; robocopy $src $d /E /XD data engine /NFL /NDL /NJH /NJS /NP | Out-Null; $d }
$drive = Join-Path $PSScriptRoot "ui_drive.ps1"
$a = Fresh "a"
$o = (& powershell -NoProfile -File $drive -Exe (Join-Path $a "LeadOutreach.exe") -Key "LGEN-AAAA-BBBB-CCCC-DDDD-EEEE" | Out-String)
Check ($o -match "text: Activate LeadOutreach") "fresh copy shows the activation page (heading 'Activate LeadOutreach' in the main window)"
Check ($o -match "That license key isn't valid\. Check it for typos, or contact support\.") "garbage key refused with a plain-language message"
$b = Fresh "b"
$env:LEADGEN_CHANNEL = "dev"; $env:LEADGEN_DEV_BUILD = "1"; $env:LEADGEN_LICENSE_PUBKEY = "AAAA"; $env:LEADGEN_MANIFEST_PUBKEY = "AAAA"
$o = (& powershell -NoProfile -File $drive -Exe (Join-Path $b "LeadOutreach.exe") | Out-String)
$env:LEADGEN_CHANNEL = $null; $env:LEADGEN_DEV_BUILD = $null; $env:LEADGEN_LICENSE_PUBKEY = $null; $env:LEADGEN_MANIFEST_PUBKEY = $null
Check ($o -match "text: Activate LeadOutreach") "env vars (CHANNEL=dev, DEV_BUILD, pubkeys) cannot switch a release exe to dev"
$c = Fresh "c"
$fs = [IO.File]::Open((Join-Path $c "LeadOutreach.exe"), "Append"); $fs.WriteByte(0); $fs.Close()
$o = (& powershell -NoProfile -File $drive -Exe (Join-Path $c "LeadOutreach.exe") | Out-String)
Check ($o -match "files were modified") "tampered exe fails closed (integrity)"
$d = Fresh "d"; Remove-Item (Join-Path $d "integrity_manifest.json")
$o = (& powershell -NoProfile -File $drive -Exe (Join-Path $d "LeadOutreach.exe") | Out-String)
Check ($o -match "files were modified") "missing manifest fails closed"
Start-Sleep 1
Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
if ($script:fail.Count) { "RELEASE VERIFY FAILED ($($script:fail.Count))"; exit 1 } else { "RELEASE VERIFY OK" }
