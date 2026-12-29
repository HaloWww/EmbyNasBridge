# Windows 迅雷助手

磁力与 ED2K 均由虚拟机迅雷处理。助手离线时任务留在队列里，上线后自动继续。未配置 thunder.key 时拒绝新下载，目录导入仍可用。旧下载器的任务不会自动转交或删除。

NAS 通知虚拟机预留磁盘，预留完成立即向 NAS 报告。等待中的 Agent 收到通知后接单。先更新 NAS，再更新虚拟机的 transfer.ps1 和 Agent。旧组件继续按原间隔轮询。

## NAS 共享 SSD 模式

适合迅雷运行在 NAS 本机的 Windows 虚拟机。Windows 把 NAS 的专用 SMB 共享映射为 `T:`，迅雷写入 `T:\Downloads\<任务哈希>`。Agent 只上报任务状态和文件清单。NAS 直接读取 SSD 文件，按完成顺序分块写入目标盘，沿用入库校验、字幕、分卷合并与清理流程。

1. 在 NAS 的 SSD 上创建独立共享，例如共享根目录为 `/storage/thunder`，下载目录为 `/storage/thunder/Downloads`。给该共享设置容量配额，给 NAS 服务账户和迅雷的专用 SMB 账户读写权限。限制客户端来源，禁用跟随符号链接，向 SMB 客户端隐藏并禁止访问 `.bridge-space`。先验证映射后的创建、改名和删除，尤其注意回收站与项目配额是否冲突。
2. 在 NAS 服务的环境中设置 `THUNDER_SMB_ROOT=/storage/thunder/Downloads`。它是已存在的本机目录，不能是符号链接。程序通过该目录检查共享可用量，通过上两级目录检查 SSD 实际余量。SSD 预留设置用于保护物理盘。下载目录及任务子目录需允许服务账户执行空间预留、创建目录和读取文件。
3. 在 Windows 管理员 PowerShell 中从下方示例生成 `C:\agent\share.json`。使用只允许访问该共享的账户。文件只允许 SYSTEM、管理员及运行迅雷的账户读取，凭据由本机 DPAPI 保护。请勿将该文件或部署后含密钥的 app.js 提交到仓库。

```powershell
Add-Type -AssemblyName System.Security
$cred = Get-Credential -Message '输入专用 SMB 凭据'
$file = 'C:\agent\share.json'
New-Item -ItemType File -Path $file -ErrorAction Stop | Out-Null
icacls.exe $file /inheritance:r /grant:r '*S-1-5-18:(F)' '*S-1-5-32-544:(F)' 'BridgeRunner:(R)'
if ($LASTEXITCODE) { throw 'ACL error' }
$bytes = [Text.Encoding]::UTF8.GetBytes($cred.GetNetworkCredential().Password)
try {
    $protected = [Security.Cryptography.ProtectedData]::Protect($bytes, $null, 'LocalMachine')
    @{ path='\\NAS\ThunderSSD'; user=$cred.UserName;
       protected=[Convert]::ToBase64String($protected) } |
        ConvertTo-Json | Set-Content -Encoding UTF8 -LiteralPath $file
} finally { [Array]::Clear($bytes,0,$bytes.Length) }
```

4. 先确认旧队列已处理完。更新 NAS 和 Windows 代码，移除冲突的 T 盘映射，重启 NAS Bridge 后再启动登录任务。启动脚本在迅雷所在的用户会话内映射共享，确认目录可用才启动。共享模式下不启动 transfer.ps1，NAS 拒绝 HTTP 文件块及旧回传程序的请求。共享不可用时停止新任务派发。
5. 先用自制视频验证五路并发、重启恢复和入库。核对原始视频与成片校验值、任务清理回执及共享空间释放。源文件在首次写入时记录路径、设备、文件编号、大小和时间戳。身份不符时保留文件并提示检查。已授权清理后文件消失时只请求回执，不再发出删除指令。

回退前先停派新任务，核对迁移之后增加的任务和断点。关闭新客机并禁用其自启，移除 NAS 服务的 `THUNDER_SMB_ROOT` 环境设置并重启 NAS Bridge，再恢复使用本地 T 盘的旧客机。不要同时运行两个使用相同地址或相同密钥的 Agent。旧客机不含切换后的新任务，不能直接用旧数据库覆盖新库。

## 独立下载盘模式安装

1. 在可信局域网部署同一版本的 bridge.py、thunder.py、panel.py、panel.html 和 preview_mode.py。只给服务账户访问 STATE 目录的权限，生成随机的 32 字节密钥并以 64 个十六进制字符写入 STATE/thunder.key，权限 600，重启服务。升级时保留已有密钥。
2. 在专用 Windows 虚拟机安装支持本地微应用的迅雷，准备 T:\Downloads。将 index.html、manifest.json 和 agent.js 放入 C:\agent，复制时将 agent.js 重命名为 app.js。替换其中的 __AGENT_KEY__，同步修改 manifest.json 和 app.js 的 NAS 地址。带密钥的文件仅供本机助手和管理员读取，禁止提交。局域网 HTTP 没有传输加密，勿暴露到公网。
3. 在迅雷“微应用 → 管理 → 加载本地应用”选择 C:\agent。更新权限后要重新加载。NAS Agent 窗口保持开启，回到管理面板重新读取在线状态。
4. 如需开机运行，将 BridgeDesktop.cs、launch.ps1、transfer.ps1、menu.png、agent-label.png 放到 C:\agent。在已安装迅雷的全新专用客机中，用管理员运行 setup-runner.ps1，脚本旁须有微软签名的 Autologon64.exe。此步骤会为普通账户 BridgeRunner 设置自动登录及登录任务，替换原自动登录设置。请限制 PVE 控制台访问，管理员可读取自动登录凭据。新用户首次运行如有引导需处理并核对微应用权限。
5. 启动脚本按迅雷安装路径及中文界面标签识别窗口。建议 100% 缩放、浅色界面。界面变化或弹窗可能阻止启动，检查用户 LocalAppData 下的 BridgeLaunch.log 和 NAS 在线状态。撤销自动登录使用微软 Autologon 的 Disable，再停用计划任务 Thunder NAS Agent。

## 文件安全

下载器面板的“同时下载上限”控制并发，设为 3 时最多同时派发三部。助手按完成通知顺序回传，未完成的任务不会挡住先完成的任务。NAS 收齐主视频后再刮削，覆盖任务优先复用原版资料。目标盘只接收一路视频。

新 Agent 接单前，传输程序在虚拟机下载盘的 .bridge-space 目录创建预留文件，按 ED2K 字节数或 JavDB 行大小加余量计算，未提供大小时按 8 GiB 估算。迅雷接单后释放占位文件，根据下载器报告的总大小和已下载字节继续计算剩余需求。SSD 预留值也适用于虚拟机下载盘。大小未知、站点标注不准或其他程序占用空间时仍有耗尽空间的可能。空间不足自动等待，下载盘不可用时不派发新任务。

助手优先按 32 MiB 连续读取，新版两端协商后以 32 MiB 为单位校验并顺序写入目标盘隐藏目录，旧版或小范围读取回退至 4 MiB。新版最多同时传输同一文件的三个相邻块。NAS 边收边计算 SHA-256，核对通过后严格按偏移写入，接收数据缓冲上限为 96 MiB。断线后以 NAS 确认的位置续传。旧任务仍从原 SSD 位置续传。目标盘必须支持 Linux FICLONE（例如 Btrfs），发布时共享视频数据块，若不支持则停止并保留下载文件。普通磁力有多个视频时，只在其他视频都不超过 32 MiB 且没有可识别的番号或分卷标记时选择唯一最大视频。A/B 分卷、混入其他影片或未支持的媒体格式会暂停处理。最大视频并列、未勾选或未完成时暂停。多视频任务同时传输与主文件同名的字幕，例如 movie.zh.srt。遇到无法归属的字幕时暂停。清理前再次核对，避免误删后续分卷和字幕。单视频仍附带字幕。Emby 确认收录后，助手删除整个专属迅雷任务及下载文件，包括未回传的广告和附件，再清理 NAS 接收副本。迅雷微应用 API 不支持指定勾选文件，此规则只减少回传量，不减少迅雷外网下载量。清理前核对 Emby 路径、大小、成片身份、字幕及下载清单；助手再核对自身创建记录和迅雷任务目录。主文件不符、路径不安全、客户端记录缺失等情况会保留副本。清理失败先核对管理日志，不要手动更改任务数据库。

## 重试和清理

- 下载失败时，助手上报最后已下载的字节数。只有迅雷明确报告零字节、历史没有下载进度且没有回传记录的 ED2K 任务，面板才允许重新建单。旧版助手无法确认进度时，先核对迅雷里的原任务。取消后再次发送相同资源会沿用原下载器和任务编号。
- 清理任务与下载任务可在同一轮下发。助手删除成功但网络中断时，下次只补发回执。NAS 收到回执后再核对已入库的视频和仍待清理的字幕，发现改动就保留 NAS 副本。清理失败后点重试，服务会重新核对入库情况。
- 已有断点必须与保存的文件记录匹配。旧版 SSD 任务如果没有断点记录，会暂停并保留文件。遇到同名文件冲突时，先核对原文件和暂存目录，避免误删。

## 本地文件回传

微应用负责创建任务、选片和删除。登录任务还会启动 transfer.ps1，直接从当前任务的专属目录顺序读取，按文件名和大小唯一定位来源。每次只向 NAS 申请一个传输任务，复用三个 32 MiB 缓冲区。原生程序不在线、文件不唯一、目录含重解析点或读取失败时，微应用从 NAS 确认的位置接手。原生程序的心跳不会让离线的微应用显示在线。启动和传输日志分别在运行账户的本地应用数据目录下，文件名为 BridgeLaunch.log、BridgeTransfer.log 和 BridgeTransfer-error.log。

## 更新 Windows 助手

更新启动和传输程序时，将 launch.ps1、BridgeDesktop.cs 和 transfer.ps1 同步至 C:\agent，空闲时重启专用虚拟机。将同一版本的 agent.js 和 update-agent.ps1 放在同一目录。待传输结束后以管理员身份运行 update-agent.ps1，脚本保留原有地址和密钥，并在受保护的安装目录中备份旧文件。关闭并重新打开迅雷微应用 NAS Agent，检查面板心跳。关闭微应用会停止进度上报和传输，恢复时请打开原微应用，无需重新提交任务。


### MP4 分卷入库

支持同一番号从 1 开始连续编号的 2 至 12 段 MP4，例如 `ABC-123_1.mp4`、`ABC-123_2.mp4` 或 `ABC-123-1-C.mp4`、`ABC-123-2-C.mp4`。按分卷号回传，仅忽略不超过 32 MiB 且不含番号或分卷标记的小视频。缺号、混入其他大视频、分段字幕或编码不兼容时保留下载，等待核对。文件名只能验证已列出的序号连续，无法判断发布者是否遗漏最后一卷。

NAS 使用 FFmpeg 流复制，合并时需要额外一份成片空间。H.264 仅时间参数不同时，用服务状态盘暂存需要调整时间基准的分卷，不转码。合并后核对每条音视频流的帧数、时长并解码接缝。Emby 收录的路径、大小和时长均匹配后才授权清理。重试会复用已验证的合并结果，文件身份变化会停止清理。


### 启动与恢复

让计划任务统一启动迅雷和助手，关闭迅雷自身的重复登录启动。启动脚本最多等待五分钟，确认 T 盘下载目录存在后再运行。更换控制器后请先核对 Windows 下载盘的联机状态、盘符和写入权限。任务列表稳定时助手会逐步把刷新间隔放宽至两秒。

合并完成后先持久化校验记录，再将临时文件改名。改名前后中断可在重试时复用已校验文件。合并过程中意外断电且临时文件未完成校验时，不会将残片当作成片发布。
