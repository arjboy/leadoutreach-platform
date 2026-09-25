<# UIA driver: starts an exe, prints its window title/texts, optionally types a license key into the activation page (inside the main window) and clicks Activate. Used by verify_release.ps1. #>
param([string]$Exe,[string]$Key="",[switch]$NoType,[int]$Wait=25)
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
$p = Start-Process $Exe -WorkingDirectory (Split-Path $Exe) -PassThru
$root=[System.Windows.Automation.AutomationElement]::RootElement
function WinOf([int]$pid_) { $c=New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ProcessIdProperty,[int]$pid_); $root.FindAll("Children",$c) }
$w=$null
for($i=0;$i -lt $Wait*2;$i++){ Start-Sleep -Milliseconds 500; if($p.HasExited){break}; $ws=WinOf $p.Id; if($ws.Count){ $w=$ws[0]; break } }
if($p.HasExited){ "EXITED code=$($p.ExitCode)"; return }
"window: '$($w.Current.Name)'"
function Texts($el){ $all=$el.FindAll("Descendants",[System.Windows.Automation.Condition]::TrueCondition); foreach($e in $all){ if($e.Current.Name -and $e.Current.ControlType.ProgrammaticName -match "Text"){ "  text: " + $e.Current.Name.Substring(0,[Math]::Min(140,$e.Current.Name.Length)) } ; if($e.Current.HelpText -and $e.Current.ControlType.ProgrammaticName -match "Text"){ "  text: " + $e.Current.HelpText } } }
Texts $w
if($Key){
  # Activation is a page inside the main window: heading "Activate LeadOutreach", key edit, "Activate" button.
  $ed=$w.FindFirst("Descendants",(New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty,[System.Windows.Automation.ControlType]::Edit)))
  if(-not $ed){ "no edit field" }
  else {
    $ed.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).SetValue($Key)
    $btn=$null; foreach($b in $w.FindAll("Descendants",(New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty,[System.Windows.Automation.ControlType]::Button)))){ if($b.Current.Name -like "Activate*"){ $btn=$b; break } }
    if(-not $btn){ "no Activate button" }
    else {
      $btn.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
      Start-Sleep -Seconds 8
      $ws=WinOf $p.Id; "after activate windows:"; foreach($x in $ws){ "  win: '$($x.Current.Name)'"; Texts $x }
    }
  }
}
if($p.HasExited){ "process exited code=$($p.ExitCode)" } else { "still running"; $null=$p.CloseMainWindow(); Start-Sleep 2; if(-not $p.HasExited){ Stop-Process -Id $p.Id -Force } }
$dir = (Split-Path $Exe); Get-Process | Where-Object { $_.Path -like "$dir*" } | Stop-Process -Force -ErrorAction SilentlyContinue

