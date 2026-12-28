param([switch]$Once,[string]$TestEndpoint,[string]$TestKey)
$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Net.Http
[Net.ServicePointManager]::Expect100Continue=$false
[Net.ServicePointManager]::DefaultConnectionLimit=6
$script:downloads='T:\Downloads'
if($Once -and $TestEndpoint){$url=$TestEndpoint;$key=$TestKey}
else{
  $cfg=[IO.File]::ReadAllText("$PSScriptRoot\app.js")
  $url=[regex]::Match($cfg,"(?m)^const endpoint='([^']+)';").Groups[1].Value
  $key=[regex]::Match($cfg,"(?m)^const key='([a-f0-9]{64})';").Groups[1].Value
}
if(!$url -or $key.Length -ne 64){throw 'Invalid configuration'}
$handler=[Net.Http.HttpClientHandler]::new()
$handler.UseProxy=$false
$handler.AllowAutoRedirect=$false
$client=[Net.Http.HttpClient]::new($handler)
$client.Timeout=[TimeSpan]::FromSeconds(30)
$sha=[Security.Cryptography.SHA256Cng]::new()
function New-Header($p){
  $p.key=$key
  return ,([Text.Encoding]::UTF8.GetBytes(($p|ConvertTo-Json -Compress)+[char]10))
}
function Receive-Reply($task){
  $r=$task.GetAwaiter().GetResult()
  try{
    [void]$r.EnsureSuccessStatusCode()
    [Text.Encoding]::UTF8.GetString($r.Content.ReadAsByteArrayAsync().GetAwaiter().GetResult())|ConvertFrom-Json
  }finally{$r.Dispose()}
}
function Invoke-Bridge($p){
  $body=[Net.Http.ByteArrayContent]::new((New-Header $p))
  try{Receive-Reply ($client.PostAsync($url,$body))}finally{$body.Dispose()}
}
# Keep physical holds only until Thunder claims a job. The server continues
# accounting for the outstanding bytes after the local file takes over.
function Initialize-TaskFolder($id){
    # Prepare each download folder before its hold is acknowledged.
    if($id -cnotmatch '^[a-f0-9]{40}\z'){throw 'Invalid directory'}
    $folder="$script:downloads\$id"
    [void][IO.Directory]::CreateDirectory($folder)
    if([IO.File]::GetAttributes($folder) -band [IO.FileAttributes]::ReparsePoint){throw 'Unsafe task directory'}
}
function Sync-Reservations([bool]$confirm=$false) {
  if($Once -or [DateTime]::UtcNow -lt $script:nextCapacity){return}
  $script:nextCapacity=[DateTime]::UtcNow.AddMilliseconds(750)
  $dir="$script:downloads\.bridge-space"
  foreach($root in $script:downloads,$dir){
    if(![IO.Directory]::Exists($root)){[void][IO.Directory]::CreateDirectory($root)}
    if([IO.File]::GetAttributes($root) -band [IO.FileAttributes]::ReparsePoint){throw 'Unsafe reservation directory'}
  }
  $held=@{}
  foreach($path in [IO.Directory]::EnumerateFiles($dir,'*.hold')){
    $f=[IO.FileInfo]::new($path)
    if($f.Name -cnotmatch '^[a-f0-9]{40}\.hold$'){continue}
    if($f.Attributes -band ([IO.FileAttributes]::ReparsePoint -bor [IO.FileAttributes]::SparseFile -bor [IO.FileAttributes]::Compressed)){throw 'Invalid hold'}
    Initialize-TaskFolder ($f.Name.Substring(0,40))
    $held[$f.Name.Substring(0,40)]=$f.Length
  }
  $drive=[IO.DriveInfo]::new('T')
  $plan=Invoke-Bridge @{op='reserve';held=$held;free=$drive.AvailableFreeSpace}
  if($null -eq $plan.wanted -or $null -eq $plan.floor){throw 'Invalid reservation reply'}
  foreach($id in $held.Keys){
    if($plan.wanted.$id -ne $held[$id]){[IO.File]::Delete("$dir\$id.hold")}
  }
  $created=$false
  foreach($entry in $plan.wanted.PSObject.Properties){
    $id=$entry.Name
    $len=[long]$entry.Value
    if($id -cnotmatch '^[a-f0-9]{40}$' -or $len -le 0 -or $len -gt 125GB){continue}
    if($held[$id] -eq $len -or $drive.AvailableFreeSpace -lt ($len+$plan.floor)){continue}
    Initialize-TaskFolder $id
    $file=[IO.File]::Open("$dir\$id.hold",[IO.FileMode]::CreateNew)
    try{$file.SetLength($len)}finally{$file.Dispose()}
    $created=$true
  }
  if($created -and !$confirm){
    $script:nextCapacity=[DateTime]::MinValue
    Sync-Reservations $true
  }
}
$script:nextCapacity=[DateTime]::MinValue
function Get-SourceIndex($job){
  if($job.h -cnotmatch '^[a-f0-9]{40}\z'){throw 'Invalid directory'}
  $folder="$script:downloads\$($job.h)"
  $sources=[Collections.Hashtable]::new([StringComparer]::OrdinalIgnoreCase)
  foreach($path in @($script:downloads,$folder)){
    if(([IO.File]::GetAttributes($path) -band [IO.FileAttributes]::ReparsePoint)){throw 'Unsafe path'}
  }
  $dirs=[Collections.Generic.Queue[string]]::new()
  $dirs.Enqueue($folder)
  $n=0
  while($dirs.Count){
    foreach($info in ([IO.DirectoryInfo]::new($dirs.Dequeue())).EnumerateFileSystemInfos()){
      $n++
      if($n -gt 4096 -or ($info.Attributes -band [IO.FileAttributes]::ReparsePoint)){throw 'Unsafe tree'}
      if($info -is [IO.DirectoryInfo]){$dirs.Enqueue($info.FullName);continue}
      $id=$info.Name+':'+$info.Length
      if($sources.ContainsKey($id)){$sources[$id]=$null}
      else{$sources[$id]=$info}
    }
  }
  return $sources
}
function Find-Source($sources,$file){
  $info=$sources[$file.original+':'+$file.size]
  if(!$info){throw 'Ambiguous source'}
  # Re-check the selected path before opening. Parent directories may
  # have changed while an earlier file in the same job was in flight.
  $path=$info.FullName
  while($path){
    if([IO.File]::GetAttributes($path) -band [IO.FileAttributes]::ReparsePoint){throw 'Unsafe path'}
    if($path -eq $script:downloads){return $info}
    $path=[IO.Path]::GetDirectoryName($path)
  }
  throw 'Outside download root'
}
function Send-FileJob($job){
  $p=@{h=$job.h;tid=$job.tid;nonce=$job.nonce;lease=$job.lease;batch=$true}
  $q=Invoke-Bridge ($p+@{op='next'})
  if(!$q.done){$sources=Get-SourceIndex $job}
  $clock=[Diagnostics.Stopwatch]::StartNew()
  $readMs=0;$hashMs=0;$sent=0L
  $queue=[Collections.Queue]::new()
  $buffers=@{}
  try{
    while(!$q.done){
      $idx=$q.index
      if(($idx -isnot [int] -and $idx -isnot [long]) -or $idx -lt 0 -or $idx -ge $job.files.Count){throw 'Invalid file index'}
      $file=$job.files[$idx]
      if(($q.offset -isnot [int] -and $q.offset -isnot [long]) -or $q.offset -lt 0 -or $q.offset -ge $file.size){throw 'Invalid file offset'}
      $info=Find-Source $sources $file
      $stream=[IO.FileStream]::new($info.FullName,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::Read,1048576,[IO.FileOptions]::SequentialScan)
      try{
        if($stream.Length -ne $file.size){throw 'Size changed'}
        $pos=[long]$q.offset
        $stream.Position=$pos
        $slot=0
        while($pos -lt $stream.Length -or $queue.Count){
          if($queue.Count -eq 3 -or $pos -eq $stream.Length){
            $entry=$queue.Dequeue()
            try{$q=Receive-Reply $entry.task}finally{$entry.body.Dispose()}
            if($entry.end -lt $stream.Length -and ($q.done -or $q.index -ne $idx -or $q.offset -ne $entry.end)){throw 'Invalid reply'}
            continue
          }
          if(!$Once -and [DateTime]::UtcNow -ge $script:nextCapacity){
            try{Sync-Reservations}catch{[Console]::Error.WriteLine('Reservation check: '+$_.Exception.Message)}
          }
          $len=[int][Math]::Min([long]33554432,($stream.Length-$pos))
          if(!$buffers.ContainsKey($slot) -or $buffers[$slot].Length -lt $len+2048){$buffers[$slot]=[byte[]]::new($len+2048)}
          $buf=$buffers[$slot]
          $slot=($slot+1)%3
          $at=$clock.ElapsedMilliseconds
          $got=0
          while($got -lt $len){
            $k=$stream.Read($buf,2048+$got,$len-$got)
            if(!$k){throw 'Short file'}
            $got+=$k
          }
          $readMs+=$clock.ElapsedMilliseconds-$at
          $at=$clock.ElapsedMilliseconds
          $sum=[BitConverter]::ToString($sha.ComputeHash($buf,2048,$len)).Replace('-','').ToLowerInvariant()
          $hashMs+=$clock.ElapsedMilliseconds-$at
          $header=New-Header ($p+@{op='chunk';window=3;index=$idx;offset=$pos;digest=$sum})
          $header.CopyTo($buf,2048-$header.Length)
          $body=[Net.Http.ByteArrayContent]::new($buf,(2048-$header.Length),($len+$header.Length))
          $pos+=$len;$sent+=$len
          try{$queue.Enqueue(@{body=$body;task=$client.PostAsync($url,$body);end=$pos})}
          catch{$body.Dispose();throw}
        }
      }finally{$stream.Dispose()}
      if(!$q.done -and $q.index -le $idx){throw 'Missing file acknowledgement'}
    }
    "bytes=$sent elapsed_ms=$($clock.ElapsedMilliseconds) read_ms=$readMs hash_ms=$hashMs"
  }finally{
    foreach($entry in $queue){
      try{$entry.task.GetAwaiter().GetResult().Dispose()}catch{}finally{$entry.body.Dispose()}
    }
  }
}
do{
  $job=$null
  try{
    try{Sync-Reservations}catch{[Console]::Error.WriteLine('Reservation check: '+$_.Exception.Message)}
    $job=Invoke-Bridge @{op='worker';many=$true;wait=(!$Once)}
    if($job.h){Send-FileJob $job}
  }catch{
    if($job.h){
      try{$null=Invoke-Bridge @{op='fallback';h=$job.h;tid=$job.tid;nonce=$job.nonce;lease=$job.lease}}catch{}
    }
    if($Once){throw}
    Start-Sleep 4
  }
  if(!$Once){
    if($job -and $job.PSObject.Properties['waited'] -and $job.waited){$script:nextCapacity=[DateTime]::MinValue}
    else{Start-Sleep 2}
  }
}while(!$Once)
