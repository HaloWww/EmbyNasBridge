$ErrorActionPreference='Stop'
$exe='C:\Program Files\Thunder Network\Thunder\Program\Thunder.exe'
# Map the private SSD share in the same interactive logon as Thunder.
$profileFile=Join-Path $PSScriptRoot 'share.json'
$shared=Test-Path -LiteralPath $profileFile -PathType Leaf
if($shared){
 Add-Type -AssemblyName System.Security
 $cfg=Get-Content -Raw -LiteralPath $profileFile | ConvertFrom-Json
 $remote=[string]$cfg.path
 if($remote -notmatch '^\\\\[A-Za-z0-9.-]+\\[A-Za-z0-9_$-]+$'){throw 'Invalid share'}
 $until=[DateTime]::UtcNow.AddMinutes(5)
 do{
   $mapping=Get-SmbMapping -LocalPath 'T:' -ErrorAction SilentlyContinue
   if($mapping -and $mapping.RemotePath -ne $remote){throw 'T: is reserved by another share'}
   if(!$mapping -and (Test-Path -LiteralPath 'T:\')){throw 'T: already in use'}
   try{
     if(!$mapping){
       $bytes=[Security.Cryptography.ProtectedData]::Unprotect([Convert]::FromBase64String($cfg.protected),$null,'LocalMachine')
       try{
         $null=New-SmbMapping -LocalPath 'T:' -RemotePath $remote -UserName $cfg.user -Password ([Text.Encoding]::UTF8.GetString($bytes)) -Persistent $false -ErrorAction Stop
       }finally{[Array]::Clear($bytes,0,$bytes.Length)}
     }
     if((Get-SmbMapping -LocalPath 'T:' -ErrorAction Stop).RemotePath -eq $remote -and (Test-Path -LiteralPath 'T:\Downloads' -PathType Container)){break}
   }catch{}
   if([DateTime]::UtcNow -ge $until){throw 'Thunder SSD unavailable; no local fallback'}
   Start-Sleep -Seconds 3
 }while($true)
}
Start-Transcript -Path (Join-Path $env:LOCALAPPDATA 'BridgeLaunch.log')
# Never let Thunder mark existing jobs failed while Windows is attaching the data disk.
$deadline=[DateTime]::UtcNow.AddMinutes(5)
while(!(Test-Path -LiteralPath 'T:\Downloads' -PathType Container)){
 if([DateTime]::UtcNow -ge $deadline){throw 'T:\Downloads unavailable; not starting Thunder'}
 Start-Sleep -Seconds 2
}
Add-Type -AssemblyName System.Drawing
Add-Type -ReferencedAssemblies System.Drawing -Path "$PSScriptRoot\BridgeDesktop.cs"
$native=Join-Path $PSScriptRoot 'transfer.ps1'
$session=(Get-Process -Id $PID).SessionId
$worker=Get-CimInstance Win32_Process -Filter "Name='powershell.exe' AND SessionId=$session" |
 Where-Object {$_.CommandLine -match ('(?i)-File\s+"?'+[regex]::Escape($native)+'"?(?:\s|$)')}
if($shared){Write-Host "NAS local file handling enabled"}
elseif($worker){Write-Host 'Transfer worker already running'}
elseif(Test-Path -LiteralPath $native){
 Start-Process powershell.exe -WindowStyle Hidden -ArgumentList ('-NoProfile -File "' + $native + '"') -RedirectStandardOutput "$env:LOCALAPPDATA\BridgeTransfer.log" -RedirectStandardError "$env:LOCALAPPDATA\BridgeTransfer-error.log"
}
if([BridgeDesktop]::Window($exe,$true) -ne [IntPtr]::Zero){
 Write-Host 'Agent already open'
 Stop-Transcript
 exit 0
}
if([BridgeDesktop]::Window($exe,$false) -eq [IntPtr]::Zero){
 Start-Sleep 8
 Start-Process $exe
}
$opened=$false

$blankCount=0
$blankWindow=[IntPtr]::Zero
$refreshed=$false
for($n=0;$n -lt 32;$n++){
 Start-Sleep 6
 if([BridgeDesktop]::Window($exe,$true) -ne [IntPtr]::Zero){Write-Host 'Agent open';$opened=$true;break}
 $win=[BridgeDesktop]::Window($exe,$false)
 if($win -ne $blankWindow){$blankCount=0;$blankWindow=$win}
 Write-Host 'Window' $win
 if($win -eq [IntPtr]::Zero){if($n -eq 6){Start-Process $exe};continue}
 if((Get-Process -Id ([BridgeDesktop]::Pid($win))).Path -ne $exe){continue}
 [void][BridgeDesktop]::ShowWindow($win,9)
 [void][BridgeDesktop]::SetForegroundWindow($win)
 Start-Sleep 1
 if([BridgeDesktop]::GetForegroundWindow() -ne $win){$blankCount=0;Write-Host 'Waiting for Thunder to be in foreground';continue}
 if(!$refreshed -and [BridgeDesktop]::BlankThunder($win,$exe)){
  $blankCount++
  if($blankCount -ge 3){
   Add-Type -AssemblyName System.Windows.Forms
   if([BridgeDesktop]::BlankThunder($win,$exe)){
    $refreshed=$true
    [System.Windows.Forms.SendKeys]::SendWait('^r')
    Write-Host 'Blank Thunder window refreshed once; waiting for the menu'
   }
  }
  continue
 }
 $blankCount=0
 # Retry the label before toggling the menu again on slow boots.
 if([BridgeDesktop]::Click($win,"$PSScriptRoot\agent-label.png",$false)){
  Write-Host 'Agent requested';Start-Sleep 6;continue
 }
 if([BridgeDesktop]::Click($win,"$PSScriptRoot\menu.png",$true)){Write-Host 'Menu';Start-Sleep 4}
 if([BridgeDesktop]::Click($win,"$PSScriptRoot\agent-label.png",$false)){Write-Host 'Agent requested';Start-Sleep 6}
}
Stop-Transcript
if(!$opened){throw 'NAS Agent did not open; check BridgeLaunch.log'}
