# Emby NAS Bridge 0.6（Linux，独立于 Emby 插件）
服务和油猴脚本采用 MIT。第三方 jav_scraper 需自行从原仓库取得，许可证不由本项目变更。仅对有权限的内容使用。当前接入 qBittorrent Web API v2，不含迅雷。

## 安装
Linux x86_64，Python 3.11+（含 venv）、Git、systemd。运行账号 nasbridge 和共享组 media 需先建好；让 Emby 能读媒体，下载器能写 SSD，服务能读下载内容并写自己的目录。把压缩包解压到 /opt/nasbridge，再执行：
```sh
cd /opt/nasbridge
git clone https://github.com/HaloWww/jav_scraper .upstream
git -C .upstream checkout --detach 0332ede337bebbfffacff65b03c429e0e06d7223
python3 -m venv .venv
.venv/bin/pip install -r .upstream/requirements.txt 'Pillow>=10.1,<12'
.venv/bin/python prepare.py
PYTHONPATH="$PWD/.upstream" .venv/bin/python test_bridge.py
# 有 Node 20+ 时可选：
node test_ui.cjs
sudo install -m 600 bridge.env.example /etc/nasbridge.env
openssl rand -hex 32
sudoedit /etc/nasbridge.env
```
把随机值填入 TOKEN。EMBY_KEY 需可读全库并通知刷新，QB 填 Web UI 根地址（仅在回环地址已允许本机访问时可用 QB_LOCAL=yes 省略账号密码），若站点公开访问受限，JAVDB_COOKIE 填有效 Cookie（systemd 中含空格用引号）。密钥仅放服务端，油猴只填独立 TOKEN。默认回环监听，推荐通过内网 HTTPS 反代或 SSH 隧道（本地 localhost:8765 转发 NAS 的 127.0.0.1:8765），不要暴露到公网。更换主机请改油猴 @connect 并重新安装。

## 路径和磁盘
- 先挂载、创建配置内四个必需的本机目录，均为绝对路径且相互独立。SSD 和 QB_SSD 指向同一 SSD 下载目录，后者是 qB 容器内路径；LIBRARY 和 EMBY_LIBRARY 同理，后者在 Emby 电影库内。不再要求独立的机械盘暂存区，升级时忽略原 STAGE，不移动也不清空原有备份。仅使用专用空目录。LIBRARY 与 STATE/SSD/SCRATCH 不能同文件系统。示例：
```sh
sudo install -d -o nasbridge -g media -m 2700 /mnt/ssd/bridge-state /mnt/ssd/bridge-scratch
sudo install -d -o nasbridge -g media -m 2770 /mnt/ssd/bridge-downloads /mnt/smr/movies/bridge
```
- qB 未完成文件、临时目录和分类路径也要设在 SSD，关掉自动迁移，启用 Web UI。服务只发送 BTIH（不透传任意 tracker、网页地址），依赖 DHT 或下载器已有 tracker；私有或纯 v2 种子不适合。支持单一主视频，多分卷停下待确认。SSD_RESERVE_GIB 是启动门槛而非容量配额，另设 qB 空间限制。默认保留做种，需管理 SSD；REMOVE_QB_AFTER_IMPORT=yes 仅在 Emby 确认收录目标路径和大小、且源文件与入库文件身份均通过复核后，才会对本服务路径和标签匹配的任务调用 qB 删除任务和下载文件，不影响媒体副本。通知成功不等于 Emby 已完成索引。可用 EMBY_FOLDER_ID 指定导入目录在 Emby 中的数字 ID，导入后额外触发一次非递归刷新，不替换已有图片或元数据。首次建目录时请先让 Emby 识别该目录。
- STATE 放 SSD，存任务队列和临时元数据；SCRATCH 可改为已创建、容量受限的 tmpfs 子目录（如 /dev/shm/bridge，需确保服务启动前存在），仅放刮削临时文件。不把整部视频放内存。服务单实例、默认一次一项下载、单写入线程按 4 MiB 顺序复制并 fsync，最后同卷改名；不保证底层物理落盘顺序。中断的单个文件重拷，已完成文件按长度复用。源目录必须可信且导入时不可修改。不要启动其他写入同盘的任务。
- 对照实际挂载点修改 nasbridge.service 的 RequiresMountsFor 和账号。按实际路径与组授权，确认后：
```sh
sudo install -m 644 nasbridge.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now nasbridge
journalctl -u nasbridge -n 40
```

## 操作与更新
已安装旧版的 Windows 用户双击 UpdateBrowser.cmd，只更新油猴，不改 NAS 设置。JavDB 详情页会自动并行查询 Emby 和 LTX，不自动提交。Emby 列表缓存 90 秒，可点重新检查。版本根据文件名、上级目录、标签、合并版本与本程序的入库记录判断；没有标记的旧片可能被当成普通版。LTX 可用且库中尚无 LTX 时显示专用发送按钮。无可用 LTX 或查询失败时在每条 JavDB 磁力旁提供单独的发送按钮；错误不等同于没有资源。

## 分辨率与版本保护

服务需要 PATH 中的 ffprobe。按实际视频流而非文件大小或文件名识别，长边至少 3840 或短边至少 2160（含竖屏、宽银幕和 8K）时为成片 NFO 添加 4K 标签。LTX 与 4K 标签互不影响。新视频无法探测时保留原文件并报错。并存任务放在独立的「番号 - LTX」目录，不改原片，不追溯修改旧片。

## 待导入目录
在网页“自动导入”填写一个已建好的绝对路径（留空关闭）。不要和媒体库、下载目录、状态或缓存互相包含。递归扫描，默认间隔 60 秒，连续 120 秒大小、时间等信息未变才加入队列。建议写入时使用 .part 扩展名，完成后再改回正式文件名。用 ABC-123.mp4 或 ABC-123-LTX.mkv 命名。跳过隐藏文件、符号链接、常见预告片、不明确的番号和已识别的分卷。仅处理视频，不处理字幕。普通版遇同番号跳过，LTX 按版本策略处理，失败任务可在面板重试或取消。

**自动导入采用移动。** 同文件系统在发布时通过 rename 移动视频，原路径随即消失；发布失败会尝试移回，崩溃重试按任务记录恢复，不覆盖同名新文件。已发布但 Emby 通知失败时视频保存在入库目录。跨文件系统顺序复制一次，确认收录后才删除源视频。 服务需要对该目录及其子目录有读写权限。写完文件或发出刷新通知不算成功：先核对 Emby 收录路径、文件名、大小及本次写入记录；覆盖任务还须完成片段同步与旧版清理。删除前再次核对原文件身份，不重新读取整部影片。仅清理本次任务对应的视频，不删字幕、图片或目录，不追溯清理历史已完成任务，也不改变 qB 清理策略。

未收录、跳过、取消、导入失败或源文件已换成其他文件时不删除。清理失败可在面板重试，不会重复刮削和复制。清理过程中可能短暂出现隐藏文件 `.bridge-clean-<任务哈希>`，如遇中断请保留它供服务恢复。

先刮削，直接写到输出目录内本任务的隐藏目录，写完再原子改名，避免半成品。自动导入按实际文件系统选择移动方式；qB 任务仍独立管理做种副本。切换目录不会迁移现有影片。
刮削器只处理该番号，配置隔离，先裁剪再在 poster 和 thumb 左上角绘制 LTX，一次 JPEG 编码，fanart 不动。
 
提交时分页核对 Emby 名称、路径文件名和 ProviderIds；不识别缺少番号的异名。重复种子返回原任务。版本管理默认为跳过；切换为覆盖会重查已跳过的 LTX 任务，单条可点“重新检查”。只对同库唯一且确认低于 4K 的普通版进行原子交换。原版为 4K 及以上、带 4K 标记或清晰度无法确认时，改为并存，不删除原版或其片段。Emby 的媒体源路径和字节数与新版匹配后，永久删除原目录和配套文件（含旧字幕），不保留备份。索引未更新时暂留旧版，若文件发生变化则停止清理。文件系统不支持交换则停止，不先删旧版。不要手工改托管目录。通知失败从 notify 重试，不重写媒体。油猴菜单可查看近期状态和重试；POST /tasks 请求 {} 返回最近 100 条；POST /retry 或 /cancel 请求 {"h":"40位哈希"}，带 Authorization: Bearer 服务令牌。取消仅解除失败的 queued/waiting 队列阻塞，不删除下载器任务、缓存或历史哈希。
 
开发验证：在有 git、systemd-analyze、Node 和 Python 依赖的检出目录，运行 PYTHONPATH=.upstream python3 verify.py（会重建 CLI 副本、验证记录及压缩包）。

## 停用及回退
sudo systemctl disable --now nasbridge；禁用油猴。python3 rollback.py 将生成的 scrape_cli.py 还原为固定提交原件，python3 prepare.py 可重建补丁版本，两者不改上游。新版完成清理后不能回退媒体文件。仅针对旧版本遗留的备份，回退托管视频需停服务后核对 .bridge-backup- 备份和目标 .bridge，使用同卷原子交换恢复，重新扫描 Emby 并核对队列；脚本不自动回退实际媒体。保留 STATE 供审计。

## Windows 一键安装（已部署的 fnOS 实例）
在原 Windows 用户下双击 Install.cmd。依赖 Python 3.13、paramiko 5、requests、Chrome 和已允许用户脚本的篡改猴。安装器读取原电脑 T:\EmbyNasBridge\nas-token.dpapi，不要把此文件打包或提交。先用 python -X utf8 install_windows.py --check 可只验证令牌与服务。
首次按提示输入 NAS 密码、Emby API Key，另设独立的面板密码。脚本校验 SSH 主机指纹，凭据通过 SSH 标准输入传递。队列空闲时将原临时 Bridge 进程切换为 systemd 托管，并启用自启，不重启 Emby 或 NAS；遇到其他同名服务或配置会退出。重复运行可为浏览器重新配对。
在 Chrome 确认安装/更新，回终端按 Enter，打开 YMDD-503 详情页后等待配对成功。脚本下载入口仅监听 Windows 回环地址，5 分钟过期，配对仅领取一次。服务令牌存入脚本管理器，不写入源码；现有 NAS API 为 HTTP，只在可信内网使用。请勿分享临时安装地址。浏览器超时不撤销已成功的 NAS 自启。重新双击可重试。安装不会发起下载。
取消开机启动：sudo systemctl disable nasbridge。浏览器中在篡改猴管理面板删除该脚本。

## 单端口配置面板
安装后浏览器打开 http://192.168.8.10:8765/ ，登录后即可配置。通用安装请在首次启动前设置独立的 PANEL_KEY；未设置则管理接口拒绝访问。不要把服务直接发布到公网。现有内网 HTTP 不加密，跨网使用 HTTPS 反代或 SSH 隧道。
- 管理页面与油猴 API 共用监听地址。管理密码不同于油猴令牌；表单中密钥留空不变。修改油猴令牌、地址或端口后需要在油猴菜单中更新连接，原 Windows 加密令牌不会自动更改。
- 保存前先验证参数；写入期间若有文件处理中，请稍后重试。更换映射、清理策略及目录需要先结束队列。普通设置立即应用。更换端口先验证新端口可用，再切换；监听地址改为回环后不能从其他设备访问。
- 实际生效值保存在初始 STATE 下权限为 600 的 panel.json，包含敏感数据，切勿分享或提交。请保留初始状态目录。STATE 迁移复制任务库到权限 700 的空目录，原库留作备份，不搬移影片或暂存文件。更换目录须先在 NAS 创建并设置权限。仅更换媒体库映射不会自动修改 Emby 或 qB 自身的配置。
- 面板内显示最近 20 条任务。测试命令：python3 test_panel.py（Linux）；python -X utf8 test_installer.py（Windows）。默认安装包针对指定 fnOS 实例，不适用于全新服务器。

## NAS 独立刮削
浏览器关掉后，已提交的下载和目录任务仍由 NAS 执行。优先查公开页面，必要时才用面板中手动保存的 JavDB Cookie，不从浏览器读取。登录检测默认每 6 小时一次，检测失败不等于凭据失效，更新后会重新检查。Cookie 仅随发往 https://javdb.com 的请求传递，不发给封面服务器。
刮削临时失败时任务进入持久等待队列，不占下载名额；5 分钟后开始退避重试，最长 6 小时。修改 Cookie 后重新排队，每轮最多重试一个；可在任务页手动重试或取消。按番号和版本缓存 NFO 和三张图片，默认保留 30 天，每小时清理过期及超过 256 份的旧缓存，设为 0 后停止读写并清理。迁移 STATE 不会迁移旧的图片缓存。

### 0.6.5 · 目录版本和进度
自动导入 → 整个目录都是 LTX：启用后，无后缀的影片也会按 LTX 导入，包括子目录；保存时复查已跳过的目录任务。仅处理一部可用「按 LTX 重新导入」。覆盖原版仍由版本管理控制。
任务面板每两秒只读更新。下载、写入展示步骤进度，其余显示等待原因及耗时。日志保存在状态库，保留最近 2000 条，支持查看全部或单任务最近 100 条。页面关闭、刷新不影响 NAS 后台队列。

### 0.6.6
JavDB 详情页根据“想看破解版”按钮更新 LTX 状态；点击发送后才按需读取资源。磁力走 NAS，匹配番号的 ED2K 视频链接调用本机默认处理程序（例如迅雷）。浏览器可能需要确认。
覆盖时优先复用可信的原目录 NFO、poster、thumb 和 fanart；只为封面和缩略图加角标，保留原始背景。缺少必要文件则继续刮削。新封面优先选择匹配原图的高分辨率来源，不放大低清图。替换前保存 SegmentLoop 片段快照；新版入库后按原毫秒位置合并并回读，冲突或越界保留旧版等待核对。

## 普通版自动导入
管理面板 → 自动导入 → 普通版导入目录（WATCH_NORMAL_DIR，留空关闭）。指定独立的已有目录，不与原目录重叠。含子目录，文件名带 LTX 仍按普通版处理，已有同番号则跳过并保留源文件。原目录的 LTX 开关不影响这里。两个目录共用扫描周期、稳定时间和串行入库流程，可单独启用。

## 覆盖及异常恢复
- LTX 替换须开启覆盖且 Emby 能核对唯一原版；未收录的本地影片请先扫描。旧版外挂字幕随新文件改名，保留语言后缀，时长差超过 5 秒或无法确认时提示核对时间轴。出现冲突不删除原版。
- 跨盘复制每 512 MiB 同步并保存断点。中断恢复时只重新读取暂存文件的已确认部分校验 SHA-256，不重读对应源数据；校验不符则停止并保留文件。没有有效断点的部分可能重写。同盘重命名不变。
- 等待索引超过两分钟自动重新通知 Emby，逐步延长复查间隔，30 分钟仍未确认则保留文件并提示重试。已从 qB 移除的任务可在面板明确选择重新提交或取消，不自动重新下载。
- 正在写入时可单独保存轮询、下载并发、扫描间隔和稳定时间。存储路径、覆盖策略等仍需等待安全时机。
