# CaptionCut 本地字幕剪辑台

CaptionCut 是一款在本机运行的视频字幕剪辑工具。选择视频并导入 SRT 后，可以逐条修改字幕、定位预览画面、调整整体字幕时间、设置裁剪范围与字幕样式，再导出新 SRT 或烧录中文字幕的视频。原始文件会保留，所有处理都在本机完成。首版不包含语音识别或云服务。

## 功能

- 本地网页预览视频，导入并逐条编辑 SRT 字幕。
- 通过播放、时间定位和字幕列表跳转到对应画面。
- 调整字幕整体偏移、视频片段起止时间、字号和画面位置。
- 单独导出字幕文件，或生成裁剪后带中文字幕的新视频。
- 提供 `captioncut render` 命令行入口，使用与网页相同的字幕时间换算和 FFmpeg 导出实现。
- 附带原创短视频生成脚本和中文字幕样例，无需下载素材。

## 安装

需要 Python 3.10 或更高版本，以及包含 `ffmpeg` 和 `ffprobe` 命令的 FFmpeg。烧录中文字幕还需要系统中安装中文字体。Ubuntu 或 Debian 可以运行：

```bash
sudo apt-get update
sudo apt-get install -y ffmpeg fonts-noto-cjk
```

macOS 可以用 Homebrew 安装 FFmpeg，并确保系统中有中文字体：

```bash
brew install ffmpeg
```

Windows 用户可安装 FFmpeg 并将其 `bin` 目录加入 `PATH`，再安装思源黑体或其他中文字体。建议确认 `ffmpeg`、`ffprobe` 在终端中都能运行。

在仓库根目录创建虚拟环境并安装 CaptionCut：

```bash
python3 -m venv "${TMPDIR:-/tmp}/venv"
source "${TMPDIR:-/tmp}/venv/bin/activate"
python -m pip install --upgrade pip
python -m pip install .
```

Windows PowerShell 可将虚拟环境路径改为 `$env:TEMP\venv`，并用 `& "$env:TEMP\venv\Scripts\Activate.ps1"` 激活。之后可在任意目录运行 `captioncut`。

## 一分钟上手

生成一段原创几何动画短片，然后启动网页编辑器：

```bash
python examples/generate_sample.py --output /tmp/captioncut-demo.mp4
captioncut serve
```

在浏览器打开终端显示的本地地址，选择 `/tmp/captioncut-demo.mp4` 和 `examples/sample.srt`。播放视频或点击字幕定位，修改字幕文本和时间，设置片段范围、字幕字号及位置，然后分别导出 SRT 和带字幕视频。按 `Ctrl-C` 停止服务。

## 命令行导出

以下命令把示例视频裁剪为第 1 至 6 秒，字幕整体延后 0.2 秒，导出裁剪后的 SRT 和带字幕视频：

```bash
captioncut render /tmp/captioncut-demo.mp4 \
  --subtitles examples/sample.srt \
  --output /tmp/captioncut-demo-captioned.mp4 \
  --srt-output /tmp/captioncut-demo-clipped.srt \
  --start 1 --end 6 --offset 0.2 --font-size 36 --position bottom
```

`--start` 和 `--end` 的单位为秒。裁剪后的 SRT 会将字幕时间换算到新视频起点，并保留落在片段内的字幕部分。输出路径应与输入视频、输入字幕不同。原文件不会被覆盖。

查看完整参数：

```bash
captioncut --help
captioncut render --help
```

## 开发检查

安装开发依赖后可运行代码检查和功能测试：

```bash
python -m pip install . pytest
python -m compileall -q src/captioncut
captioncut --help
captioncut serve --help
captioncut render --help
pytest -q tests/test_subtitles.py tests/test_render.py tests/test_web.py
```

测试会执行真实 FFmpeg 导出，并检查裁剪后的 SRT 时间和烧录画面。项目不依赖语音识别模型、API 密钥或外部素材。
