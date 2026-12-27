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
