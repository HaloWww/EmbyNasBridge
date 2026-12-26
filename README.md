# Emby NAS Bridge 0.3（Linux，独立于 Emby 插件）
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
- 先挂载、创建配置内五个本机目录，均为绝对路径且相互独立。SSD 和 QB_SSD 指向同一 SSD 下载目录，后者是 qB 容器内路径；LIBRARY 和 EMBY_LIBRARY 同理，后者在 Emby 电影库内。STAGE 必须位于同一 SMR 文件系统、同一可重命名子卷，并在整个 Emby 扫描范围外。仅使用专用空目录。LIBRARY 与 STATE/SSD/SCRATCH 不能同文件系统。示例：
```sh
sudo install -d -o nasbridge -g media -m 2700 /mnt/ssd/bridge-state /mnt/ssd/bridge-scratch
sudo install -d -o nasbridge -g media -m 2770 /mnt/ssd/bridge-downloads /mnt/smr/movies/bridge /mnt/smr/.bridge-stage
```
- qB 未完成文件、临时目录和分类路径也要设在 SSD，关掉自动迁移，启用 Web UI。服务只发送 BTIH（不透传任意 tracker、网页地址），依赖 DHT 或下载器已有 tracker；私有或纯 v2 种子不适合。支持单一主视频，多分卷停下待确认。SSD_RESERVE_GIB 是启动门槛而非容量配额，另设 qB 空间限制。默认保留做种，需管理 SSD；REMOVE_QB_AFTER_IMPORT=yes 才会在通知成功后对本服务路径和标签匹配的任务调用 qB 删除任务和下载文件，不影响媒体副本。通知成功不等于 Emby 已完成索引。可用 EMBY_FOLDER_ID 指定导入目录在 Emby 中的数字 ID，导入后额外触发一次非递归刷新，不替换已有图片或元数据。首次建目录时请先让 Emby 识别该目录。
- STATE 放 SSD，存任务队列和临时元数据；SCRATCH 可改为已创建、容量受限的 tmpfs 子目录（如 /dev/shm/bridge，需确保服务启动前存在），仅放刮削临时文件。不把整部视频放内存。服务单实例、默认一次一项下载、单写入线程按 4 MiB 顺序复制并 fsync，最后同卷改名；不保证底层物理落盘顺序。中断的单个文件重拷，已完成文件按长度复用。源目录必须可信且导入时不可修改。不要启动其他写入同盘的任务。
- 对照实际挂载点修改 nasbridge.service 的 RequiresMountsFor 和账号。按实际路径与组授权，确认后：
```sh
sudo install -m 644 nasbridge.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now nasbridge
journalctl -u nasbridge -n 40
```

## 操作与更新
安装 nas.user.js，菜单设置接口。在 JavDB 详情页点“发送到 NAS”。浏览器后台打开同番号 LTX 页，标题及链接文本或 dn 匹配才自动发；多条则选择。403、超时、页面结构不识别或无匹配均不会自动下普通版，弹窗提示并从本页手选；取消不下载。LTX 仅提供复制按钮时，脚本只在触发同番号按钮的同步调用期间接收磁力参数，随后恢复原方法。不读取系统剪贴板。异步按钮或无法核验时提示手选 JavDB，不要求粘贴磁力。Shift + 点击发送按钮仅检测 NAS 和页面，不创建任务。刮削器只处理该番号，配置隔离，先裁剪再在 poster 和 thumb 左上角绘制 LTX，一次 JPEG 编码，fanart 不动。
 
提交时分页核对 Emby 名称、路径文件名和 ProviderIds；不识别缺少番号的异名。重复种子返回原任务。已有影片默认取消，可选独立目录保留新版（不自动合并 Emby 版本）。仅本服务记录且有标记的普通版可显式升级为 LTX：Linux renameat2 原子交换整个目录，旧目录保留在 STAGE/新种子哈希，需自行确认后清理，附加字幕等也留在备份中。文件系统不支持交换则停止，不先删旧版。不要手工改托管目录。通知失败从 notify 重试，不重写媒体。油猴菜单可查看近期状态和重试；POST /tasks 请求 {} 返回最近 100 条；POST /retry 或 /cancel 请求 {"h":"40位哈希"}，带 Authorization: Bearer 服务令牌。取消仅解除失败的 queued/waiting 队列阻塞，不删除下载器任务、缓存或历史哈希。
 
开发验证：在有 git、systemd-analyze、Node 和 Python 依赖的检出目录，运行 PYTHONPATH=.upstream python3 verify.py（会重建 CLI 副本、验证记录及压缩包）。

## 停用及回退
sudo systemctl disable --now nasbridge；禁用油猴。python3 rollback.py 将生成的 scrape_cli.py 还原为固定提交原件，python3 prepare.py 可重建补丁版本，两者不改上游。回退托管视频需停服务后核对 STAGE 备份和目标 .bridge，使用同卷原子交换恢复，重新扫描 Emby 并核对队列；脚本不自动回退实际媒体。保留 STATE 供审计。

## 已部署 fnOS 实例
fnos_boot.py 仅面向已部署的指定路径和账号，并非通用安装器。python3 -I app/fnos_boot.py 只验证挂载和 systemd 模板。核对脚本与发布版本哈希一致后，由管理员运行 sudo python3 -I app/fnos_boot.py --enable，按提示输入 Bridge 令牌和 Emby API Key。不会覆盖已有服务，不中断当前进程；重启后执行 systemctl is-active nasbridge 确认。仅取消自启：sudo systemctl disable nasbridge。
