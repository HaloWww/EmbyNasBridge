param([switch]$Once,[string]$TestEndpoint,[string]$TestKey)
$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Net.Http
[Net.ServicePointManager]::Expect100Continue=$false
[Net.ServicePointManager]::DefaultConnectionLimit=6
$cfg=[IO.File]::ReadAllText("$PSScriptRoot\app.js")
$url=[regex]::Match($cfg,"(?m)^const endpoint='([^']+)';").Groups[1].Value
$key=[regex]::Match($cfg,"(?m)^const key='([a-f0-9]{64})';").Groups[1].Value
if($Once -and $TestEndpoint){$url=$TestEndpoint;$key=$TestKey}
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
    $folder="T:\Downloads\$id"
    [void][IO.Directory]::CreateDirectory($folder)
    if([IO.File]::GetAttributes($folder) -band [IO.FileAttributes]::ReparsePoint){throw 'Unsafe task directory'}
}
function Sync-Reservations {
  if($Once -or [DateTime]::UtcNow -lt $script:nextCapacity){return}
  $script:nextCapacity=[DateTime]::UtcNow.AddSeconds(2)
  $dir='T:\Downloads\.bridge-space'
  if(![IO.Directory]::Exists($dir)){[void][IO.Directory]::CreateDirectory($dir)}
  foreach($root in 'T:\Downloads',$dir){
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
  foreach($entry in $plan.wanted.PSObject.Properties){
    $id=$entry.Name
    $len=[long]$entry.Value
    if($id -cnotmatch '^[a-f0-9]{40}$' -or $len -le 0 -or $len -gt 125GB){continue}
    if($held[$id] -eq $len -or $drive.AvailableFreeSpace -lt ($len+$plan.floor)){continue}
    Initialize-TaskFolder $id
    $file=[IO.File]::Open("$dir\$id.hold",[IO.FileMode]::CreateNew)
    try{$file.SetLength($len)}finally{$file.Dispose()}
  }
}
$script:nextCapacity=[DateTime]::MinValue
function Find-Source($job,$file){
  if($job.h -cnotmatch '^[a-f0-9]{40}$'){throw 'Invalid directory'}
  $folder="T:\Downloads\$($job.h)"
  $matchesFound=@()
  foreach($path in @('T:\Downloads',$folder)){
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
      if($info.Name -eq $file.original -and $info.Length -eq $file.size){$matchesFound+=$info}
    }
  }
  if($matchesFound.Count -ne 1){throw 'Ambiguous source'}
  return $matchesFound[0]
}
function Send-FileJob($job){
  $p=@{h=$job.h;tid=$job.tid;nonce=$job.nonce;lease=$job.lease;batch=$true}
  $q=Invoke-Bridge ($p+@{op='next'})
  $clock=[Diagnostics.Stopwatch]::StartNew()
  $readMs=0;$hashMs=0;$sent=0L
  $queue=[Collections.Queue]::new()
  $buffers=@{}
  try{
    while(!$q.done){
      $idx=$q.index
      $file=$job.files[$idx]
      $info=Find-Source $job $file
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
            if($entry.end -lt $stream.Length -and ($q.index -ne $idx -or $q.offset -ne $entry.end)){throw 'Invalid reply'}
            continue
          }
          if(!$Once -and [DateTime]::UtcNow -ge $script:nextCapacity){
            try{Sync-Reservations}catch{[Console]::Error.WriteLine('Reservation check: '+$_.Exception.Message)}
          }
          $len=[int][Math]::Min([long]33554432,($stream.Length-$pos))
          if(!$buffers.ContainsKey($slot)){$buffers[$slot]=[byte[]]::new(33554432+2048)}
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
          $queue.Enqueue(@{body=$body;task=$client.PostAsync($url,$body);end=$pos})
        }
      }finally{$stream.Dispose()}
      if(!$q.done -and $q.index -le $idx){throw 'Missing file acknowledgement'}
    }
    "bytes=$sent elapsed_ms=$($clock.ElapsedMilliseconds) read_ms=$readMs hash_ms=$hashMs"
  }finally{
    foreach($entry in $queue){try{$entry.task.Wait()}catch{}finally{$entry.body.Dispose()}}
  }
}
do{
  $job=$null
  try{
    try{Sync-Reservations}catch{[Console]::Error.WriteLine('Reservation check: '+$_.Exception.Message)}
    $job=Invoke-Bridge @{op='worker'}
    if($job.h){Send-FileJob $job}
  }catch{
    if($job.h){
      try{$null=Invoke-Bridge @{op='fallback';h=$job.h;tid=$job.tid;nonce=$job.nonce;lease=$job.lease}}catch{}
    }
    if($Once){throw}
    Start-Sleep 4
  }
  if(!$Once){Start-Sleep 2}
}while(!$Once)
