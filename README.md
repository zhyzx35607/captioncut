# CaptionCut 本地字幕剪辑台

CaptionCut 是一款在本机运行的视频字幕编辑工具。导入视频和 SRT 后，可在浏览器中预览、定位并逐条修改字幕，设置裁剪范围、字号和字幕位置，再分别导出裁剪后的 SRT 与烧录中文字幕的视频。视频、音频和字幕由本机处理，无需语音识别或云服务。

## 功能

- `captioncut serve` 启动本地网页，支持选择视频、导入 SRT、播放定位和逐条编辑。
- 可整体调整字幕时间偏移，并设置视频片段的起止时间。
- 可调整字幕字号和画面位置，导出 SRT 或带字幕的 MP4。
- 裁剪导出时会裁掉片段之外的字幕，并将剩余字幕时间改为从零开始。
- `captioncut render` 可在命令行复用相同的字幕、裁剪和 FFmpeg 导出流程。
- 源视频保持不变，所有处理都在本机完成。

## 安装

需要 Python 3.10 或更高版本，以及 FFmpeg 中的 `ffmpeg` 和 `ffprobe` 命令。

Ubuntu 或 Debian：

```bash
sudo apt-get update
sudo apt-get install -y ffmpeg fonts-noto-cjk
```

macOS：

```bash
brew install ffmpeg
```

Windows 用户请安装 FFmpeg，并将其 `bin` 目录加入 `PATH`。可在终端运行 `ffmpeg -version` 和 `ffprobe -version` 确认安装成功。[FFmpeg 官方下载页](https://ffmpeg.org/download.html)

烧录中文字幕还需要系统中有可用的中文字体。Ubuntu 或 Debian 可安装 `fonts-noto-cjk`，macOS 和 Windows 通常已提供中文字体。

先获取项目，再在仓库根目录创建环境并安装：

```bash
git clone https://github.com/zhyzx35607/captioncut.git
cd captioncut
```

Linux 或 macOS：

```bash
export TMPDIR="${TMPDIR:-/tmp}"
python3 -m venv "$TMPDIR/venv"
source "$TMPDIR/venv/bin/activate"
python -m pip install .
```

Windows PowerShell：

```powershell
py -m venv "$env:TEMP\venv"
& "$env:TEMP\venv\Scripts\Activate.ps1"
python -m pip install .
```

## 一分钟上手

在已安装 CaptionCut 的终端运行：

```bash
captioncut serve
```

浏览器打开终端显示的本地地址，选择视频并导入 SRT。播放视频时可点击字幕定位，直接修改每条字幕的文字和起止时间。设置整体偏移、裁剪范围、字号与位置后，可分别下载新 SRT 和烧录字幕的视频。按 `Ctrl-C` 停止服务。

也可以直接从命令行导出：

```bash
captioncut render input.mp4 -s captions.srt -o captioned.mp4 \
  --start 5 --end 25 --offset 0.2 \
  --font-size 48 --position bottom --srt-output clipped.srt
```

裁剪起止时间和整体偏移以秒为单位。输出文件需要使用不同于源视频的路径。运行 `captioncut --help` 或 `captioncut render --help` 查看完整参数。

## 原创示例

`examples/generate_sample.py` 使用 FFmpeg 的纯色背景与绘制滤镜生成原创几何动画短片，不需要下载素材：

```bash
python examples/generate_sample.py --output /tmp/captioncut-sample.mp4
captioncut render /tmp/captioncut-sample.mp4 \
  -s examples/sample.srt -o /tmp/captioncut-captioned.mp4 \
  --start 1 --end 6 --srt-output /tmp/captioncut-clipped.srt
```

示例字幕为原创简体中文文本。可以用 `ffprobe -v error -show_entries format=duration -of default=noprint_wrappers=1:nokey=1 /tmp/captioncut-captioned.mp4` 查看导出时长，并检查裁剪后的 SRT 时间是否从零开始。

## 开发检查

安装项目后执行：

```bash
python -m pip install pytest
python -m compileall -q src/captioncut
python -m pytest -q
```

GitHub Actions 还会生成上述原创短片并调用真实 FFmpeg 完成裁剪与字幕烧录。项目按仓库中的 [LICENSE](LICENSE) 文件发布。
