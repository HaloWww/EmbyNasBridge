# Run in the dedicated Thunder user's session, without elevation.
# No input injection: only a single named, enabled InvokePattern may be used.
param([switch]$SelfTest,[switch]$Probe)
$ErrorActionPreference='Stop'
$ProgressPreference='SilentlyContinue'
$script:pauseNames=@('暂停','暂停下载','暂停任务','Pause','Pause download')
$script:resumeNames=@('继续','继续下载','开始下载','恢复下载','Resume','Resume download')
function Resolve-BridgeAction($Request,$Observed,[bool]$Owned) {
 if($Request -eq 'pause' -and $Observed -eq 'running' -and !$Owned){return 'invokePause'}
 if($Request -eq 'resume' -and $Observed -eq 'paused' -and $Owned){return 'invokeResume'}
 if($Request -eq 'verify' -and $Observed -eq 'paused' -and $Owned){return 'paused'}
 if($Request -eq 'resume' -and $Observed -eq 'running' -and $Owned){return 'running'}
 if($Request -eq 'verify' -and $Owned -and $Observed -eq 'unknown'){return 'unknown'}
 return 'refused'
}
function Get-BridgeTaskNames($Folder,$Code) {
 if($Code -notmatch '^[a-z0-9]+(?:-[a-z0-9]+)*$'){return}
 $d=Get-Item -LiteralPath $Folder -Force
 if(!$d.PSIsContainer -or ($d.Attributes -band [IO.FileAttributes]::ReparsePoint)){return}
 $pattern='(?i)(?<![a-z0-9])'+(($Code.Split('-')|ForEach-Object{[regex]::Escape($_)}) -join '[-_. ]*')+'(?![a-z0-9])'
 foreach($f in Get-ChildItem -Force -LiteralPath $Folder){
   if($f.Attributes -band [IO.FileAttributes]::ReparsePoint){return}
   $name=$f.Name -replace '(?i)\.(xltd|td)$',''
   if($name -match $pattern -and ($f.PSIsContainer -or $name -match '(?i)\.(mp4|mkv|avi|wmv|ts|m4v|mov|webm)$')){$name}
 }
}
if($SelfTest){
 $cases=@(
   @('pause','running',$false,'invokePause'),@('pause','paused',$false,'refused'),
   @('pause','unknown',$false,'refused'),@('pause','running',$true,'refused'),
   @('resume','paused',$false,'refused'),@('resume','paused',$true,'invokeResume'),
   @('verify','running',$true,'refused'),@('verify','paused',$true,'paused'),
   @('verify','paused',$false,'refused'),@('resume','running',$true,'running'))
 foreach($c in $cases){if((Resolve-BridgeAction $c[0] $c[1] $c[2]) -ne $c[3]){throw 'Unsafe transition'}}
 $dir=Join-Path ([IO.Path]::GetTempPath()) ([guid]::NewGuid().ToString('N'))
 [void][IO.Directory]::CreateDirectory($dir)
 try{
   foreach($name in 'TEST-123.mp4.xltd','TEST-123.mp4.xltd.cfg','TEST-1234.mp4','TEST-123.srt'){
     [IO.File]::WriteAllText((Join-Path $dir $name),'test')
   }
   $matchesFound=@(Get-BridgeTaskNames $dir 'TEST-123')
   if($matchesFound.Count -ne 1 -or $matchesFound[0] -ne 'TEST-123.mp4'){throw 'Ambiguous identity'}
 }finally{
   foreach($name in 'TEST-123.mp4.xltd','TEST-123.mp4.xltd.cfg','TEST-1234.mp4','TEST-123.srt'){
      [IO.File]::Delete((Join-Path $dir $name))
   }
   [IO.Directory]::Delete($dir)
 }
 'PASS pause controller decisions and filename isolation'
 return
}
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
$el=[System.Windows.Automation.AutomationElement]
$scope=[System.Windows.Automation.TreeScope]
$type=[System.Windows.Automation.ControlType]
$walker=[System.Windows.Automation.TreeWalker]::ControlViewWalker
$exe='C:\Program Files\Thunder Network\Thunder\Program\Thunder.exe'
function Get-BridgeWindow {
 $top=$el::RootElement
 $windows=@(foreach($window in $top.FindAll($scope::Children,[System.Windows.Automation.Condition]::TrueCondition)){
   $w=$window.Current
   if($w.Name -notmatch '迅雷|Thunder' -or $w.Name -eq 'NAS Agent' -or !$w.IsEnabled){continue}
   $proc=Get-Process -Id $w.ProcessId -ErrorAction SilentlyContinue
   if($proc -and $proc.Path -eq $exe -and $proc.SessionId -eq [Diagnostics.Process]::GetCurrentProcess().SessionId){$window}
 })
 if($windows.Count -eq 1){return $windows[0]}
}
function Get-BridgeBinding($Name) {
 $window=Get-BridgeWindow
 if(!$window){return}
 $label=[System.Windows.Automation.PropertyCondition]::new($el::NameProperty,$Name)
 $found=$window.FindAll($scope::Descendants,$label)
 if($found.Count -ne 1){return}
 $row=$found[0]
 for($level=0;$level -lt 7 -and $row;$level++){
   $ct=$row.Current.ControlType
   if($ct -eq $type::ListItem -or $ct -eq $type::DataItem){break}
   $row=$walker.GetParent($row)
 }
 if(!$row -or $level -eq 7 -or !$row.Current.IsEnabled){return}
 $filter=[System.Windows.Automation.PropertyCondition]::new($el::ControlTypeProperty,$type::Button)
 $actions=@(foreach($b in $row.FindAll($scope::Descendants,$filter)){
   if(!$b.Current.IsEnabled){continue}
   $title=$b.Current.Name.Trim()
   if($title -in $script:pauseNames){$state='running'}
   elseif($title -in $script:resumeNames){$state='paused'}
   else{continue}
   $invoke=$null
   if($b.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern,[ref]$invoke)){
     [pscustomobject]@{State=$state;Pattern=$invoke}
   }
 })
 if($actions.Count -eq 1){return $actions[0]}
}
if($Probe){
 $window=Get-BridgeWindow
 if(!$window){'No unique Thunder window';return}
 $nodes=$window.FindAll($scope::Descendants,[System.Windows.Automation.Condition]::TrueCondition)
 $actions=@($nodes|Where-Object{$_.Current.Name -in ($script:pauseNames+$script:resumeNames)})
 [pscustomobject]@{Elements=$nodes.Count;Actions=$actions.Count;Rows=@($nodes|Where-Object{$_.Current.ControlType -in @($type::ListItem,$type::DataItem)}).Count}
 return
}
$agent=[IO.File]::ReadAllText((Join-Path $PSScriptRoot 'app.js'))
$key=[regex]::Match($agent,"(?m)^const key='([0-9a-fA-F]{64})';").Groups[1].Value
$url=[regex]::Match($agent,"(?m)^const endpoint='(https?://[a-zA-Z0-9.-]+(?::[0-9]+)?/thunder)';").Groups[1].Value
if(!$key -or !$url){throw 'Check Agent configuration'}
$journal=Join-Path $env:LOCALAPPDATA 'NasBridgeSlot.json'
function Send-BridgeStatus($Data){
 $body=[Text.Encoding]::UTF8.GetBytes(((@{op='control';key=$key}+$Data)|ConvertTo-Json -Compress)+"`n")
 Invoke-RestMethod -Uri $url -Method Post -Body $body -ContentType 'application/octet-stream' -TimeoutSec 6 -MaximumRedirection 0
}
function Invoke-BridgeCommand($q){
 if($q.h -cnotmatch '^[0-9a-f]{40}$' -or $q.nonce -cnotmatch '^[0-9a-f]{32}$' -or
    $q.token -cnotmatch '^[0-9a-f]{32}$' -or $q.tid -notmatch '^[0-9]{1,24}$'){return 'refused'}
 $id=$q.h+':'+$q.nonce+':'+$q.tid+':'+$q.token
 $owned=$false
 if(Test-Path -LiteralPath $journal){
   $saved=[IO.File]::ReadAllText($journal)|ConvertFrom-Json
   $owned=$saved.id -ceq $id
 }
 if($q.action -ne 'pause' -and !$owned){return 'refused'}
 $names=@(Get-BridgeTaskNames (Join-Path 'T:\Downloads' $q.h) $q.code)
 if($names.Count -ne 1 -or ($owned -and $saved.name -cne $names[0])){return 'unknown'}
 $binding=Get-BridgeBinding $names[0]
 if(!$binding){return 'unknown'}
 $action=Resolve-BridgeAction $q.action $binding.State $owned
 if($action -notin @('invokePause','invokeResume')){return $action}
 $check=Send-BridgeStatus @{h=$q.h;tid=$q.tid;nonce=$q.nonce;token=$q.token;result='check'}
 if($check.proceed -ne $true){return 'refused'}
 $binding=Get-BridgeBinding $names[0]
 if(!$binding -or (Resolve-BridgeAction $q.action $binding.State $owned) -ne $action){return 'refused'}
 if($action -eq 'invokePause'){
   if((Test-Path -LiteralPath $journal) -and ((Get-Item -LiteralPath $journal).Attributes -band [IO.FileAttributes]::ReparsePoint)){return 'refused'}
   [IO.File]::WriteAllText($journal,(@{id=$id;name=$names[0]}|ConvertTo-Json -Compress))
 }
 $target=if($action -eq 'invokePause'){'paused'}else{'running'}
 $binding.Pattern.Invoke()
 for($i=0;$i -lt 6;$i++){
   Start-Sleep -Milliseconds 500
   $again=Get-BridgeBinding $names[0]
   if($again -and $again.State -eq $target){return $target}
 }
 return 'unknown'
}
$mutex=[Threading.Mutex]::new($false,'Local\NasBridgePauseController')
if(!$mutex.WaitOne(0)){return}
try{
 while($true){
   try{
     $q=Send-BridgeStatus @{}
     if($q.action -in @('pause','verify','resume')){
       $result=Invoke-BridgeCommand $q
       if($result -in @('paused','running','refused')){
         $null=Send-BridgeStatus @{h=$q.h;tid=$q.tid;nonce=$q.nonce;token=$q.token;result=$result}
       }
     }
   }catch{Start-Sleep -Seconds 5}
   Start-Sleep -Seconds 3
 }
}finally{$mutex.ReleaseMutex();$mutex.Dispose()}
