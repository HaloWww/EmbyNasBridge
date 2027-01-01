# Run in the dedicated Thunder user's session, without elevation.
# Only an identified per-task UI Automation action can be invoked.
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
   $name=$f.Name -replace '(?i)\.(?:(?:emule|bt)\.)?(xltd|td)$',''
   if($name -match $pattern -and ($f.PSIsContainer -or $name -match '(?i)\.(mp4|mkv|avi|wmv|ts|m4v|mov|webm)$')){$name}
 }
}
function Test-BridgeDownloadMenu([string]$Label) {
 return $Label -match '^下载(?:\s*[0-9]+\+?)?$'
}
if($SelfTest){
 foreach($label in '下载','下载17','下载 99+'){if(!(Test-BridgeDownloadMenu $label)){throw 'Missing download counter'}}
 foreach($label in '下载中','下载管理','下载17其他','任务下载'){if(Test-BridgeDownloadMenu $label){throw 'Ambiguous download label'}}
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
   foreach($name in 'TEST-123.mp4.emule.xltd','TEST-123.mp4.xltd.cfg','TEST-1234.mp4','TEST-123.srt'){
     [IO.File]::WriteAllText((Join-Path $dir $name),'test')
   }
   $matchesFound=@(Get-BridgeTaskNames $dir 'TEST-123')
   if($matchesFound.Count -ne 1 -or $matchesFound[0] -ne 'TEST-123.mp4'){throw 'Ambiguous identity'}
 }finally{
   foreach($name in 'TEST-123.mp4.emule.xltd','TEST-123.mp4.xltd.cfg','TEST-1234.mp4','TEST-123.srt'){
      [IO.File]::Delete((Join-Path $dir $name))
   }
   [IO.Directory]::Delete($dir)
 }
 'PASS pause controller decisions and filename isolation'
 return
}
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type -AssemblyName System.Windows.Forms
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
function Find-BridgeRow($Window,$Name,[switch]$Scroll) {
 $label=[System.Windows.Automation.PropertyCondition]::new($el::NameProperty,$Name)
 $found=$Window.FindAll($scope::Descendants,$label)
 if($found.Count -ne 1){return}
 $row=$found[0]
 for($level=0;$level -lt 7 -and $row;$level++){
   $v=$row.Current
   if($v.ClassName -match '^task-item-wrapper(\s|$)' -or $v.ControlType -eq $type::ListItem -or $v.ControlType -eq $type::DataItem){
     if($Scroll -and $v.IsOffscreen){
       $scrollItem=$null
       if($row.TryGetCurrentPattern([Windows.Automation.ScrollItemPattern]::Pattern,[ref]$scrollItem)){
         $scrollItem.ScrollIntoView()
         Start-Sleep -Milliseconds 300
         return Find-BridgeRow $Window $Name
       }
     }
     if($v.IsEnabled -and !$v.IsOffscreen){return $row}
     return
   }
   $row=$walker.GetParent($row)
 }
}
function Select-BridgeDownloads($Window){
 $filter=[System.Windows.Automation.PropertyCondition]::new($el::ClassNameProperty,'app-menu-body-item')
 $menus=@($Window.FindAll($scope::Descendants,$filter)|Where-Object{Test-BridgeDownloadMenu $_.Current.Name})
 if($menus.Count -ne 1){return}
 foreach($n in $menus[0].FindAll($scope::Descendants,[Windows.Automation.Condition]::TrueCondition)){
   $invoke=$null
   if($n.Current.ClassName -match '(^| )nav-menu-item( |$)' -and $n.TryGetCurrentPattern([Windows.Automation.InvokePattern]::Pattern,[ref]$invoke)){
     $invoke.Invoke()
     Start-Sleep -Milliseconds 700
     return
   }
 }
}
function Get-BridgeBinding($Name,[switch]$Navigate) {
 $window=Get-BridgeWindow
 if(!$window){return}
 $row=Find-BridgeRow $window $Name -Scroll
 if(!$row -and $Navigate){
   Start-Sleep -Milliseconds 500
   $row=Find-BridgeRow $window $Name -Scroll
   if(!$row){Select-BridgeDownloads $window; $row=Find-BridgeRow $window $Name -Scroll}
 }
 if(!$row){return}
 $buttons=[Windows.Automation.PropertyCondition]::new($el::ControlTypeProperty,$type::Button)
 $visible=@($row.FindAll($scope::Descendants,$buttons)|Where-Object{$_.Current.IsEnabled -and !$_.Current.IsOffscreen})
 $named=@($visible|Where-Object{$_.Current.Name -in ($script:pauseNames+$script:resumeNames)})
 if($named.Count -gt 1){return}
 if($named.Count -eq 1){$visible=$named}
 elseif($row.Current.ClassName -notmatch '^task-item-wrapper(\s|$)'){return}
 else{
   $visible=@($visible|Where-Object{$_.Current.ClassName -match '(^| )button--icon-sm( |$)'}|Sort-Object {$_.Current.BoundingRectangle.Left} -Descending)
 }
 $tip=[Windows.Automation.PropertyCondition]::new($el::ClassNameProperty,'tippy-box')
 $original=[Windows.Forms.Cursor]::Position
 $hover=$null
 try{
   foreach($b in $visible){
     $invoke=$null
     if(!$b.TryGetCurrentPattern([Windows.Automation.InvokePattern]::Pattern,[ref]$invoke)){continue}
     $title=[string]$b.Current.Name
     $rect=$b.Current.BoundingRectangle
     if(!$title){
       # Hover only. Geometry can associate a tooltip with a UIA button,
       # but can never authorize a click or substitute for a named action.
       # Chromium's accessibility provider can expose InvokePattern and
       # bounds but no clickable point. Hover only within this exact row.
       $bounds=$row.Current.BoundingRectangle
       if($rect.IsEmpty -or $rect.Width -lt 8 -or $rect.Height -lt 8 -or
          !$bounds.Contains($rect) -or !$window.Current.BoundingRectangle.Contains($rect)){continue}
       $point=[Drawing.Point]::new([int]($rect.Left+$rect.Width/2),[int]($rect.Top+$rect.Height/2))
       $hover=[Drawing.Point]::new([int]$point.X,[int]$point.Y)
       [Windows.Forms.Cursor]::Position=$hover
       for($i=0;$i -lt 10;$i++){
         Start-Sleep -Milliseconds 130
         if([Windows.Forms.Cursor]::Position -ne $hover){return}
         $tips=@($window.FindAll($scope::Descendants,$tip)|Where-Object{!$_.Current.IsOffscreen})
         if($tips.Count -ne 1){continue}
         $t=$tips[0].Current.BoundingRectangle
         if([Math]::Abs($t.X+$t.Width/2-$point.X) -gt $rect.Width/2 -or
            [Math]::Min([Math]::Abs($t.Bottom-$rect.Top),[Math]::Abs($t.Top-$rect.Bottom)) -gt $rect.Height){continue}
         $title=$tips[0].Current.Name
         if($title){break}
       }
     }
     if($title -eq '下载'){
       # Thunder 25 labels resume as "Download" on paused rows only.
       # Never treat a new download, failed task or toolbar action as resume.
       $paused=[Windows.Automation.PropertyCondition]::new($el::NameProperty,'已暂停')
       if(!$row.FindFirst($scope::Descendants,$paused)){continue}
       $state='paused'
     }
     elseif($title -in $script:pauseNames){$state='running'}
     elseif($title -in $script:resumeNames){$state='paused'}
     else{continue}
     $same=Find-BridgeRow $window $Name
     if(!$same -or ![Windows.Automation.Automation]::Compare($same,$row) -or
        !$b.Current.IsEnabled -or $b.Current.IsOffscreen -or !$b.Current.BoundingRectangle.Equals($rect)){return}
     return [pscustomobject]@{State=$state;Pattern=$invoke;Title=$title}
   }
 }finally{
   if($hover -and [Windows.Forms.Cursor]::Position -eq $hover){[Windows.Forms.Cursor]::Position=$original}
 }
}
if($Probe){
 $window=Get-BridgeWindow
 if(!$window){'No unique Thunder window';return}
 Start-Sleep -Milliseconds 500
 $nodes=$window.FindAll($scope::Descendants,[System.Windows.Automation.Condition]::TrueCondition)
 $actions=@($nodes|Where-Object{$_.Current.Name -in ($script:pauseNames+$script:resumeNames)})
 [pscustomobject]@{Elements=$nodes.Count;Actions=$actions.Count;Rows=@($nodes|Where-Object{$_.Current.ClassName -like 'task-item-wrapper*'}).Count}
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
 $binding=Get-BridgeBinding $names[0] -Navigate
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
