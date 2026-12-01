<#
  ResolveBoost.ps1 - free up RAM/GPU for DaVinci Resolve (Windows, PowerShell 5.1+)

  What it does:
    1. Shows free RAM before.
    2. Lists running apps from a SAFE list (browsers, chat, cloud sync, launchers...) and asks
       before closing them. Apps are asked to close nicely first, then stopped.
    3. Switches the power plan to High performance.
    4. Pins DaVinci Resolve to the high-performance GPU (RTX 3050) in Windows Graphics settings.
    5. Optionally launches Resolve and sets it to High priority.
    6. Shows free RAM after.

  What it deliberately does NOT do: touch Windows/system processes, Defender, drivers, or
  "empty RAM" tricks (those make Windows slower, not faster).

  Usage (PowerShell):
    .\ResolveBoost.ps1 -DryRun            # just show what would happen
    .\ResolveBoost.ps1                    # asks before closing
    .\ResolveBoost.ps1 -Yes -LaunchResolve
    .\ResolveBoost.ps1 -Restore           # back to Balanced power plan
  If scripts are blocked:  powershell -ExecutionPolicy Bypass -File .\ResolveBoost.ps1
#>
param(
  [switch]$DryRun,
  [switch]$Yes,
  [switch]$LaunchResolve,
  [switch]$Restore
)

# ---- Edit these lists to taste -------------------------------------------------------------
# Process names (no .exe). Only these are ever closed.
$CloseList = @(
  'chrome','msedge','firefox','brave','opera',
  'OneDrive','Dropbox','GoogleDriveFS',
  'Teams','ms-teams','Slack','Discord','Zoom','Skype',
  'Spotify','Steam','EpicGamesLauncher','Battle.net',
  'Claude'
)
# Never closed, even if added above by mistake.
$NeverClose = @('explorer','dwm','winlogon','csrss','services','lsass','svchost','MsMpEng',
                'Resolve','powershell','pwsh','WindowsTerminal','OmenCommandCenterBackground')
$ResolvePath = 'C:\Program Files\Blackmagic Design\DaVinci Resolve\Resolve.exe'
# ---------------------------------------------------------------------------------------------

function Get-FreeGB {
  $os = Get-CimInstance Win32_OperatingSystem
  [math]::Round($os.FreePhysicalMemory / 1MB, 2)
}
function Total-GB {
  [math]::Round((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory / 1GB, 1)
}

if ($Restore) {
  powercfg /setactive SCHEME_BALANCED
  Write-Host 'Power plan restored to Balanced.' -ForegroundColor Green
  return
}

Write-Host "RAM: $(Total-GB) GB total, $(Get-FreeGB) GB free (before)" -ForegroundColor Cyan

# 1) Find closable apps
$targets = Get-Process -ErrorAction SilentlyContinue |
  Where-Object { $CloseList -contains $_.ProcessName -and $NeverClose -notcontains $_.ProcessName }

if ($targets) {
  $summary = $targets | Group-Object ProcessName | ForEach-Object {
    [pscustomobject]@{
      App       = $_.Name
      Processes = $_.Count
      MB        = [int](($_.Group | Measure-Object WorkingSet64 -Sum).Sum / 1MB)
    }
  } | Sort-Object MB -Descending
  Write-Host "`nApps that can be closed:" -ForegroundColor Yellow
  $summary | Format-Table -AutoSize
  Write-Host ("Total: ~{0} MB`n" -f ($summary | Measure-Object MB -Sum).Sum)

  if (-not $DryRun) {
    if ($Yes -or (Read-Host 'Close these now? Unsaved work in them will be lost (y/N)') -match '^[yY]') {
      foreach ($p in $targets) { try { [void]$p.CloseMainWindow() } catch {} }
      Start-Sleep -Seconds 4
      Get-Process -ErrorAction SilentlyContinue |
        Where-Object { $CloseList -contains $_.ProcessName -and $NeverClose -notcontains $_.ProcessName } |
        Stop-Process -Force -ErrorAction SilentlyContinue
      Write-Host 'Closed.' -ForegroundColor Green
    } else { Write-Host 'Skipped closing apps.' }
  }
} else {
  Write-Host 'No apps from the close list are running.' -ForegroundColor Green
}

# 2) Power plan
if ($DryRun) { Write-Host '[dry-run] Would set power plan to High performance.' }
else {
  powercfg /setactive SCHEME_MIN 2>$null
  if ($LASTEXITCODE -ne 0) {
    Write-Host 'Could not set High performance (not available on this PC); keep Settings > Power mode on Best performance.' -ForegroundColor Yellow
  } else { Write-Host 'Power plan: High performance.' -ForegroundColor Green }
}

# 3) Pin Resolve to the high-performance GPU
if (Test-Path $ResolvePath) {
  if ($DryRun) { Write-Host '[dry-run] Would set Resolve.exe to High performance GPU.' }
  else {
    $key = 'HKCU:\Software\Microsoft\DirectX\UserGpuPreferences'
    if (-not (Test-Path $key)) { New-Item -Path $key -Force | Out-Null }
    Set-ItemProperty -Path $key -Name $ResolvePath -Value 'GpuPreference=2;'
    Write-Host 'Resolve set to High performance GPU (restart Resolve if open).' -ForegroundColor Green
  }
} else {
  Write-Host "Resolve not found at $ResolvePath - edit `$ResolvePath in the script." -ForegroundColor Yellow
}

# 4) Optional launch with High priority
if ($LaunchResolve -and -not $DryRun -and (Test-Path $ResolvePath)) {
  $r = Start-Process $ResolvePath -PassThru
  Start-Sleep -Seconds 5
  try { $r.PriorityClass = 'High' } catch {}
  Write-Host 'Resolve launched with High priority.' -ForegroundColor Green
}

Start-Sleep -Seconds 2
Write-Host "`nRAM free (after): $(Get-FreeGB) GB" -ForegroundColor Cyan
Write-Host 'Tip: set the Resolve memory limit in Preferences > Memory and GPU; use proxy media for 4K.'
