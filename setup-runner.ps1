# Run as Administrator in the dedicated Windows guest.
$ErrorActionPreference='Stop'
$name='BridgeRunner'
$exe=Join-Path $PSScriptRoot 'Autologon64.exe'
$s=Get-AuthenticodeSignature $exe
if($s.Status -ne 'Valid' -or $s.SignerCertificate.Subject -notmatch 'Microsoft Corporation'){throw 'Untrusted Microsoft Autologon'}
if(Get-LocalUser -Name $name -ErrorAction SilentlyContinue){throw 'Account exists'}
$pw='Bt9!'+[guid]::NewGuid().ToString('N')
$u=New-LocalUser -Name $name -Password (ConvertTo-SecureString $pw -AsPlainText -Force) -PasswordNeverExpires -UserMayNotChangePassword
$group=Get-LocalGroup -SID S-1-5-32-545
if(!(Get-LocalGroupMember $group | Where-Object {$_.SID -eq $u.SID})){Add-LocalGroupMember $group -Member $u}
icacls C:\agent /grant 'BridgeRunner:(OI)(CI)RX'
icacls T:\Downloads /grant 'BridgeRunner:(OI)(CI)M'
$taskAction=New-ScheduledTaskAction -Execute 'powershell.exe' -Argument '-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File C:\agent\launch.ps1'
$settings=New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew
$principal=New-ScheduledTaskPrincipal -UserId "$env:COMPUTERNAME\$name" -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName 'Thunder NAS Agent' -Principal $principal -Action $taskAction -Settings $settings -Trigger (New-ScheduledTaskTrigger -AtLogOn -User $name) | Out-Null
$wk='HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon'
Remove-ItemProperty $wk AutoLogonCount -ErrorAction SilentlyContinue
Start-Process $exe -ArgumentList @('/accepteula',$name,$env:COMPUTERNAME,$pw) -Wait
$pw=$null
Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon' | Select-Object DefaultUserName,AutoAdminLogon
