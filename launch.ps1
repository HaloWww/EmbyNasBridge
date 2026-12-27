$ErrorActionPreference='Stop'
$exe='C:\Program Files\Thunder Network\Thunder\Program\Thunder.exe'
Start-Transcript -Path (Join-Path $env:LOCALAPPDATA 'BridgeLaunch.log')
Add-Type -AssemblyName System.Drawing
Add-Type -ReferencedAssemblies System.Drawing -Path "$PSScriptRoot\BridgeDesktop.cs"
$native=Join-Path $PSScriptRoot 'transfer.ps1'
if(Test-Path -LiteralPath $native){
 Start-Process powershell.exe -WindowStyle Hidden -ArgumentList ('-NoProfile -File "' + $native + '"') -RedirectStandardOutput "$env:LOCALAPPDATA\BridgeTransfer.log" -RedirectStandardError "$env:LOCALAPPDATA\BridgeTransfer-error.log"
}
Start-Sleep 8
Start-Process $exe

for($n=0;$n -lt 32;$n++){
 Start-Sleep 6
 if([BridgeDesktop]::Window($exe,$true) -ne [IntPtr]::Zero){Write-Host 'Agent open';break}
 $win=[BridgeDesktop]::Window($exe,$false)
 Write-Host 'Window' $win
 if($win -eq [IntPtr]::Zero){if($n -eq 6){Start-Process $exe};continue}
 if((Get-Process -Id ([BridgeDesktop]::Pid($win))).Path -ne $exe){continue}
 [void][BridgeDesktop]::ShowWindow($win,9)
 [void][BridgeDesktop]::SetForegroundWindow($win)
 Start-Sleep 1
 if([BridgeDesktop]::Click($win,"$PSScriptRoot\menu.png",$true)){Write-Host 'Menu';Start-Sleep 2}
 if([BridgeDesktop]::Click($win,"$PSScriptRoot\agent-label.png",$false)){Write-Host 'Agent requested';Start-Sleep 6}
}
Stop-Transcript
