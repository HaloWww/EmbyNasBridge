# Emby ASF 快速预览帧数上限

适用于使用 `/opt/emby-server/bin/emby-server` 的 Linux systemd 安装。实测版本为 Emby Server 4.9.5.0。此组件独立于下载服务，安装或更新 NAS Bridge 不会自动启用它。

Emby 快速生成进度条预览时会使用 `-skip_interval`。对部分 ASF 文件，读到片尾后还会继续写出同一张 JPEG。文件名为 MP4 的视频也可能采用 ASF 封装。程序按 Emby 识别的输入格式判断，不改视频文件、媒体库设置或数据库。

仅当命令同时满足本地单个 ASF 输入、正整数取样间隔、image2 输出和 `img_%05d.jpg` 模式时，才通过随附的 ffprobe 读取时长，给 FFmpeg 添加 `-frames:v ceil(时长/间隔)`。已有帧数上限、播放转码和其他容器原样交给原 FFmpeg。不能确定时长时，仅本次 ASF 预览任务报错，避免无界提取。该上限不能修复已有的 BIF，也不能检测源文件内容是否静止。

## 安装与验证

1. 在独立目录执行 `python3 -B test_guard.py`。用兼容 NAS 架构的 musl 工具链执行 `musl-gcc -static -Os -Wall -Wextra -Werror -s guard.c -lm -o ffmpeg`。静态链接可避免 Emby 私有库与系统 libc 冲突。
2. 核对现有 unit、启动脚本、服务用户和已有 drop-in。这里要求原启动器由 root 管理，含唯一的 `-ffmpeg $APP_DIR/bin/ffmpeg` 参数。脚本路径变化后会回退为原启动器。安装前用实际服务环境检验普通 `-version`、带空格的文件名和短 ASF 样片。
3. 将 `launch`、编译的 `ffmpeg` 安装到 `/usr/local/lib/emby-asf-preview/`，所有者为 root，权限 0755。将 `asf-preview.conf` 放到 `/etc/systemd/system/emby-server.service.d/`，权限 0644。不要覆盖已有同名文件或发行包文件。
4. 无播放和活动后台任务时执行 `systemctl daemon-reload`、`systemctl restart emby-server`。核对进程的 `-ffmpeg` 指向上述程序，`-ffprobe` 仍为发行包中的原始文件。核对应用接口、播放状态和 BIF 首尾范围请求。升级 Emby 后重新检查启动参数和厂商是否已修复此问题。

## 回退

仅撤下本组件的 `asf-preview.conf`，重新加载 systemd 并在空闲时重启 Emby。确认恢复使用原 FFmpeg 后再移除本组件的程序文件。其他 drop-in 和原始二进制文件均无需修改。
