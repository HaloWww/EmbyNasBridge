#Requires -RunAsAdministrator
$ErrorActionPreference = 'Stop'
$path = 'C:\agent\app.js'
$dir = Get-Item -LiteralPath 'C:\agent'
$file = Get-Item -LiteralPath $path
if (($dir.Attributes -band [IO.FileAttributes]::ReparsePoint) -or ($file.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw 'Unexpected link' }
$old = [IO.File]::ReadAllText($path)
$src = [IO.File]::ReadAllText((Join-Path $PSScriptRoot 'agent.js'))
$matchKey = [regex]::Match($old,"(?m)^const key='([0-9a-fA-F]{64})';")
$matchUrl = [regex]::Match($old,"(?m)^const endpoint='https?://[a-zA-Z0-9.-]+(:[0-9]+)?/thunder';")
if (!$matchKey.Success -or !$matchUrl.Success -or !$src.Contains('__AGENT_KEY__')) { throw 'Check existing Agent settings' }
$new = $src.Replace('__AGENT_KEY__',$matchKey.Groups[1].Value).Replace("const endpoint='http://192.168.8.10:8765/thunder';",$matchUrl.Value)
if (!$new.Contains($matchUrl.Value) -or !$new.Contains($matchKey.Value)) { throw 'Settings mismatch' }
if ($new -ne $old) {
    $tmp = Join-Path $dir.FullName ([guid]::NewGuid().ToString()+'.tmp')
    $backup = Join-Path $dir.FullName ('prev-'+[guid]::NewGuid().ToString()+'.bak')
    [IO.File]::WriteAllText($tmp,$new,[Text.UTF8Encoding]::new($false))
    [IO.File]::Replace($tmp,$path,$backup)
    if ([IO.File]::ReadAllText($path) -ne $new) { throw 'Verification failed' }
}
Write-Host 'Agent updated. Reopen NAS Agent after the current transfer completes.'
Start-Sleep -Seconds 6
