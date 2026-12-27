# Windows 迅雷助手

NAS 管理面板 → 下载器 → 优先使用 Windows 迅雷。开启后，新磁力优先交给最近 30 秒内在线的助手。离线时新磁力交给 qBittorrent，已经分配的任务不会自动改派。ED2K 只交给迅雷，离线时排队。JavDB 上点“发送到虚拟机迅雷”，也可以手动选择本机处理。

## 安装

1. 在可信局域网部署同一版本的 bridge.py、thunder.py、panel.py、panel.html 和 preview_mode.py。只给服务账户访问 STATE 目录的权限，生成随机的 32 字节密钥并以 64 个十六进制字符写入 STATE/thunder.key，权限 600，重启服务。升级时保留已有密钥。
2. 在专用 Windows 虚拟机安装支持本地微应用的迅雷，准备 T:\Downloads。将 index.html、manifest.json 和 agent.js 放入 C:\agent，复制时将 agent.js 重命名为 app.js。替换其中的 __AGENT_KEY__，同步修改 manifest.json 和 app.js 的 NAS 地址。带密钥的文件仅供本机助手和管理员读取，禁止提交。局域网 HTTP 没有传输加密，勿暴露到公网。
3. 在迅雷“微应用 → 管理 → 加载本地应用”选择 C:\agent。更新权限后要重新加载。NAS Agent 窗口保持开启，回到管理面板重新读取在线状态。
4. 如需开机运行，将 BridgeDesktop.cs、launch.ps1、menu.png、agent-label.png 放到 C:\agent。在已安装迅雷的全新专用客机中，用管理员运行 setup-runner.ps1，脚本旁须有微软签名的 Autologon64.exe。此步骤会为普通账户 BridgeRunner 设置自动登录及登录任务，替换原自动登录设置。请限制 PVE 控制台访问，管理员可读取自动登录凭据。新用户首次运行如有引导需处理并核对微应用权限。
5. 启动脚本按迅雷安装路径及中文界面标签识别窗口。建议 100% 缩放、浅色界面。界面变化或弹窗可能阻止启动，检查用户 LocalAppData 下的 BridgeLaunch.log 和 NAS 在线状态。撤销自动登录使用微软 Autologon 的 Disable，再停用计划任务 Thunder NAS Agent。

## 文件安全

新任务按番号预先准备元数据，覆盖任务优先复用原版资料。助手每次只处理一个任务，优先按 32 MiB 连续读取，新版两端协商后以 32 MiB 为单位校验并顺序写入目标盘隐藏目录，旧版或小范围读取回退至 4 MiB。旧任务仍从原 SSD 位置续传。目标盘必须支持 Linux FICLONE（例如 Btrfs），发布时共享视频数据块，若不支持则停止并保留下载文件。只接收单视频及关联字幕。清理前核对 Emby 路径、大小、成片身份、字幕及下载清单；助手再核对自身创建记录和迅雷任务目录。多余附件、文件变化、客户端记录缺失等情况会保留副本。清理失败先核对管理日志，不要手动更改任务数据库。开关“入库后删除 qB 任务及下载副本”只控制 qB。

## 更新 Windows 助手

将同一版本的 agent.js 和 update-agent.ps1 放在同一目录。待传输结束后以管理员身份运行 update-agent.ps1，脚本保留原有地址和密钥，并在受保护的安装目录中备份旧文件。关闭并重新打开迅雷微应用 NAS Agent，检查面板心跳。关闭微应用会停止进度上报和传输，恢复时请打开原微应用，无需重新提交任务。
