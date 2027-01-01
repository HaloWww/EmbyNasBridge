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
   # The Agent may shorten ED2K names to the exact 40-digit task hash.
   $hashName=$d.Name -cmatch '^[a-f0-9]{40}$' -and !$f.PSIsContainer -and [IO.Path]::GetFileNameWithoutExtension($name) -ceq $d.Name
   if(($name -match $pattern -or $hashName) -and ($f.PSIsContainer -or $name -match '(?i)\.(mp4|mkv|avi|wmv|ts|m4v|mov|webm)$')){$name}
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
   $key='a'*40
   $sub=Join-Path $dir $key
   [void][IO.Directory]::CreateDirectory($sub)
   $good=Join-Path $sub ($key+'.mp4.emule.xltd')
   $bad=Join-Path $sub (('b'*40)+'.mp4.emule.xltd')
   try{
     [IO.File]::WriteAllText($good,'test')
     [IO.File]::WriteAllText($bad,'test')
     $names=@(Get-BridgeTaskNames $sub 'TEST-123')
     if($names.Count -ne 1 -or $names[0] -cne ($key+'.mp4')){throw 'Wrong short name'}
   }finally{[IO.File]::Delete($good);[IO.File]::Delete($bad);[IO.Directory]::Delete($sub)}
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
Add-Type -TypeDefinition 'using System;using System.Runtime.InteropServices;public class BridgeWindowFocus{[DllImport("user32.dll")]public static extern IntPtr GetForegroundWindow();[DllImport("user32.dll")]public static extern bool SetForegroundWindow(IntPtr w);}'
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
function Get-BridgeMenuItems($Window){
 $filter=[Windows.Automation.PropertyCondition]::new($el::ClassNameProperty,'common-contextmenu__item')
 $Window.FindAll($scope::Descendants,$filter)|Where-Object{!$_.Current.IsOffscreen}
}
function Close-BridgeMenu($Window){
 if([BridgeWindowFocus]::GetForegroundWindow() -eq [intptr]$Window.Current.NativeWindowHandle -and @(Get-BridgeMenuItems $Window).Count){
   [Windows.Forms.SendKeys]::SendWait('{ESC}')
   Start-Sleep -Milliseconds 200
 }
}
function Get-BridgeMenuBinding($Window,$Name){
 $target=[intptr]$Window.Current.NativeWindowHandle
 if(!$target -or @(Get-BridgeMenuItems $Window).Count){return}
 if([BridgeWindowFocus]::GetForegroundWindow() -ne $target){
   if(![BridgeWindowFocus]::SetForegroundWindow($target)){return}
   Start-Sleep -Milliseconds 200
 }
 $row=Find-BridgeRow $Window $Name -Scroll
 if(!$row){return}
 $buttons=[Windows.Automation.PropertyCondition]::new($el::ControlTypeProperty,$type::Button)
 $button=$row.FindAll($scope::Descendants,$buttons)|Where-Object{
   !$_.Current.IsOffscreen -and $_.Current.IsKeyboardFocusable -and $_.Current.ClassName -match 'button--icon-sm' -and
   $row.Current.BoundingRectangle.Contains($_.Current.BoundingRectangle)
 }|Select-Object -First 1
 if(!$button){return}
 $button.SetFocus()
 Start-Sleep -Milliseconds 120
 if(!$el::FocusedElement.Equals($button) -or [BridgeWindowFocus]::GetForegroundWindow() -ne $target){return}
 [Windows.Forms.SendKeys]::SendWait('+{F10}')
 $keep=$false
 try{
   Start-Sleep -Milliseconds 500
   $items=@(Get-BridgeMenuItems $Window)
   $actions=@($items|Where-Object{$_.Current.Name -in @('暂停下载CtrlP','开始下载CtrlS')})
   $details=@($items|Where-Object{$_.Current.Name -eq '文件详情CtrlI'})
   $same=Find-BridgeRow $Window $Name
   if($actions.Count -ne 1 -or $details.Count -ne 1 -or !$same -or !$same.Equals($row) -or
      [BridgeWindowFocus]::GetForegroundWindow() -ne $target -or !$actions[0].Current.IsEnabled){return}
   $paused=$row.FindFirst($scope::Descendants,[Windows.Automation.PropertyCondition]::new($el::NameProperty,'已暂停'))
   $state=if($actions[0].Current.Name -eq '暂停下载CtrlP'){'running'}else{'paused'}
   if(($state -eq 'paused') -ne [bool]$paused){return}
   $invoke=$null
   if(!$actions[0].TryGetCurrentPattern([Windows.Automation.InvokePattern]::Pattern,[ref]$invoke)){return}
   $keep=$true
   return [pscustomobject]@{State=$state;Pattern=$invoke;Title=$actions[0].Current.Name;Menu=$Window}
 }finally{if(!$keep){Close-BridgeMenu $Window}}
}
function Get-BridgeBinding($Name,[switch]$Navigate,[switch]$Menu) {
 $window=Get-BridgeWindow
 if(!$window){return}
 $row=Find-BridgeRow $window $Name -Scroll
 if(!$row -and $Navigate){
   Start-Sleep -Milliseconds 500
   $row=Find-BridgeRow $window $Name -Scroll
   if(!$row){Select-BridgeDownloads $window; $row=Find-BridgeRow $window $Name -Scroll}
 }
 if(!$row){return}
 if($Menu){return Get-BridgeMenuBinding $window $Name}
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
 if($Navigate){return Get-BridgeMenuBinding $window $Name}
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
 $body=[Text.Encoding]::UTF8.GetBytes(((@{op='control';key=$key;multiPause=$true}+$Data)|ConvertTo-Json -Compress)+"`n")
 Invoke-RestMethod -Uri $url -Method Post -Body $body -ContentType 'application/octet-stream' -TimeoutSec 6 -MaximumRedirection 0
}
function Invoke-BridgeCommand($q){
 if($q.h -cnotmatch '^[0-9a-f]{40}$' -or $q.nonce -cnotmatch '^[0-9a-f]{32}$' -or
    $q.token -cnotmatch '^[0-9a-f]{32}$' -or $q.tid -notmatch '^[0-9]{1,24}$'){return 'refused'}
 $id=$q.h+':'+$q.nonce+':'+$q.tid+':'+$q.token
 $owned=$false
 $legacy=$journal
 $journal=Join-Path $env:LOCALAPPDATA ('NasBridgeSlot-'+$q.token+'.json')
 if($q.action -ne 'pause' -and !(Test-Path -LiteralPath $journal)){$journal=$legacy}
 if(Test-Path -LiteralPath $journal){
   $saved=[IO.File]::ReadAllText($journal)|ConvertFrom-Json
   $owned=$saved.id -ceq $id
 }
 if($q.action -ne 'pause' -and !$owned){return 'refused'}
 $names=@(Get-BridgeTaskNames (Join-Path 'T:\Downloads' $q.h) $q.code)
 if($names.Count -ne 1 -or ($owned -and $saved.name -cne $names[0])){return 'unknown'}
 $binding=Get-BridgeBinding $names[0] -Navigate
 if(!$binding){return 'unknown'}
 $menu=$binding.Menu
 if($menu){Close-BridgeMenu $menu}
 $action=Resolve-BridgeAction $q.action $binding.State $owned
 if($action -notin @('invokePause','invokeResume')){return $action}
 $check=Send-BridgeStatus @{h=$q.h;tid=$q.tid;nonce=$q.nonce;token=$q.token;result='check'}
 if($check.proceed -ne $true){return 'refused'}
 $binding=Get-BridgeBinding $names[0] -Menu:([bool]$menu)
 if(!$binding -or (Resolve-BridgeAction $q.action $binding.State $owned) -ne $action){
   if($binding.Menu){Close-BridgeMenu $binding.Menu}
   return 'refused'
 }
 if($action -eq 'invokePause'){
   if((Test-Path -LiteralPath $journal) -and ((Get-Item -LiteralPath $journal).Attributes -band [IO.FileAttributes]::ReparsePoint)){return 'refused'}
   [IO.File]::WriteAllText($journal,(@{id=$id;name=$names[0]}|ConvertTo-Json -Compress))
 }
 $target=if($action -eq 'invokePause'){'paused'}else{'running'}
 if($menu -and [BridgeWindowFocus]::GetForegroundWindow() -ne [intptr]$menu.Current.NativeWindowHandle){return 'refused'}
 $binding.Pattern.Invoke()
 for($i=0;$i -lt 6;$i++){
   Start-Sleep -Milliseconds 500
   $again=Get-BridgeBinding $names[0] -Menu:([bool]$menu)
   if($again.Menu){Close-BridgeMenu $again.Menu}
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
         $ack=Send-BridgeStatus @{h=$q.h;tid=$q.tid;nonce=$q.nonce;token=$q.token;result=$result}
         if($ack.accepted -and $result -eq 'running' -and $q.token -cmatch '^[0-9a-f]{32}$'){
           Remove-Item -LiteralPath (Join-Path $env:LOCALAPPDATA ('NasBridgeSlot-'+$q.token+'.json')) -ErrorAction SilentlyContinue
         }
       }
     }
   }catch{Start-Sleep -Seconds 5}
   Start-Sleep -Seconds 3
 }
}finally{$mutex.ReleaseMutex();$mutex.Dispose()}
