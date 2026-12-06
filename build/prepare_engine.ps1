<#
Assembles the portable WhatsApp engine folder that ships next to LeadOutreach.exe:

  <out>\node\node.exe          (copied from a Node install; MIT)
  <out>\wa_engine\             (bridge.js, helpers.js, package*.json, production node_modules only)

Usage:  powershell -File build\prepare_engine.ps1 [-Out dist\LeadOutreach\engine] [-Node "C:\Program Files\nodejs\node.exe"]
LeadOutreach finds it at <app dir>\engine\ (see services/wa_baileys.py: find_node / engine_root).
#>
param(
  [string]$Out = "dist\LeadOutreach\engine",
  [string]$Node = ""
)
$ErrorActionPreference = "Stop"
$root = Resolve-Path (Join-Path $PSScriptRoot "..")
$src = Join-Path $root "leadgen\wa_engine"

if (-not $Node) {
  $cmd = Get-Command node -ErrorAction SilentlyContinue
  if ($cmd) { $Node = $cmd.Source } else { $Node = "C:\Program Files\nodejs\node.exe" }
}
if (-not (Test-Path $Node)) { throw "node.exe not found ($Node). Pass -Node <path>." }
& $Node --version
$ver = [int]((& $Node --version).TrimStart("v").Split(".")[0])
if ($ver -lt 20) { throw "Baileys needs Node 20 or newer (found $ver)." }

if ([System.IO.Path]::IsPathRooted($Out)) { $dest = $Out } else { $dest = Join-Path $root $Out }
if (Test-Path $dest) { Remove-Item -Recurse -Force $dest }
New-Item -ItemType Directory -Force (Join-Path $dest "node") | Out-Null
New-Item -ItemType Directory -Force (Join-Path $dest "wa_engine") | Out-Null
Copy-Item $Node (Join-Path $dest "node\node.exe")

foreach ($f in "bridge.js", "helpers.js", "wa_version.json", "package.json", "package-lock.json") {
  Copy-Item (Join-Path $src $f) (Join-Path $dest "wa_engine\$f")
}
Push-Location (Join-Path $dest "wa_engine")
try {
  $npm = Join-Path (Split-Path $Node) "npm.cmd"
  if (-not (Test-Path $npm)) { $npm = "npm" }
  $env:PATH = (Split-Path $Node) + ";" + $env:PATH
  & $npm ci --omit=dev --no-audit --no-fund
  if ($LASTEXITCODE -ne 0) { throw "npm ci failed" }
} finally { Pop-Location }

# prune files a production run never loads
Get-ChildItem (Join-Path $dest "wa_engine\node_modules") -Recurse -Include *.md,*.map,*.ts,*.d.ts,LICENSE.txt -File `
  -ErrorAction SilentlyContinue | Where-Object { $_.Name -notmatch "^LICENSE" } | Remove-Item -Force -ErrorAction SilentlyContinue
Copy-Item (Join-Path $root "THIRD_PARTY_NOTICES.md") $dest

$bytes = (Get-ChildItem $dest -Recurse -File | Measure-Object Length -Sum).Sum
"{0:N1} MB  ->  {1}" -f ($bytes / 1MB), $dest

