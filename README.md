# CaptionCut

CaptionCut 是一款在本机运行的视频字幕剪辑工具。导入视频和 SRT 字幕后，可以在浏览器中预览画面、定位字幕、逐条修改文本与时间、整体平移字幕、设置片段范围和字幕样式，并分别导出裁剪后的 SRT 与烧录字幕的视频。文件在本机处理，首版不包含语音识别或云服务。

## 功能

- 本地网页选择视频并导入 SRT，播放视频时可跳转到每条字幕的位置。
- 编辑字幕文字、起止时间和整体时间偏移。
- 设置视频片段起止时间、字幕字号和画面位置。
- 单独保存经过偏移和裁剪换算的新 SRT，或导出烧录中文字幕的视频。
- `captioncut render` 在命令行执行相同的字幕偏移、裁剪与导出处理。
- 保留输入文件，输出到用户指定的新路径。

## 安装

需要 Python 3.10 或更高版本以及 FFmpeg，包含 `ffmpeg` 和 `ffprobe` 命令。

Ubuntu 或 Debian：

```bash
sudo apt-get update
sudo apt-get install -y ffmpeg fonts-noto-cjk
```

macOS：

```bash
brew install ffmpeg
```

Windows 可从 [FFmpeg 官网](https://ffmpeg.org/download.html)安装 FFmpeg，并将 `bin` 目录加入 PATH。请确保终端中可以运行 `ffmpeg -version` 和 `ffprobe -version`。

在仓库根目录安装：

```bash
python -m pip install .
```

## 一分钟上手

在终端启动本地工作台：

```bash
captioncut serve
```

打开终端显示的本机地址，选择视频和 SRT，即可播放预览、编辑字幕、设置裁剪范围与样式，然后分别下载新 SRT 或烧录字幕的视频。默认只监听本机地址，按 `Ctrl-C` 停止服务。

## 命令行渲染

`render` 可用于已有视频和 SRT。时间以秒为单位，裁剪起点会被映射为输出视频的零秒，范围外字幕会被移除，交叠字幕会按裁剪边界截短。

```bash
captioncut render input.mp4 \
  --subtitles captions.srt \
  --output captioned.mp4 \
  --srt-output captioned.srt \
  --start 2 --end 18 \
  --offset 0.25 \
  --font-size 36 --position 8
```

省略裁剪范围可处理整段视频。`--offset` 为整体字幕偏移秒数，正数延后，负数提前。`--font-size` 设置字号，默认 40。`--position` 表示距画面底边的百分比，默认 8，范围为 0 到 100；也可使用 `bottom`、`center` 或 `top`，分别对应 8、50 和 92。所有选项可通过以下命令查看：

```bash
captioncut --help
captioncut render --help
captioncut serve --help
```

## 原创演示短片

示例脚本使用 FFmpeg 自带的 `testsrc2` 图案生成 4 秒短片，不需要下载或分发素材。仓库附有中文字幕样例 `examples/short.srt`。

```bash
python examples/generate_sample.py /tmp/captioncut-demo.mp4
captioncut render /tmp/captioncut-demo.mp4 \
  --subtitles examples/short.srt \
  --output /tmp/captioncut-demo-captioned.mp4 \
  --srt-output /tmp/captioncut-demo-captioned.srt \
  --start 0.5 --end 3.5
ffprobe -v error -show_entries format=duration \
  -of default=noprint_wrappers=1:nokey=1 /tmp/captioncut-demo-captioned.mp4
```

裁剪输出时长应为 3 秒左右，导出的 SRT 时间从裁剪片段的零秒重新计时。生成的 MP4 可在任意播放器中查看烧录字幕。

## 开发与持续集成

精简 CI 安装打包后的项目，运行安装检查和 Python 编译检查，再生成原创短片并调用真实 FFmpeg 完成 `render` 导出，最后用 `ffprobe` 核对输出时长。可在本机运行相同流程：

```bash
python -m pip install .
python -m compileall src/captioncut
python examples/generate_sample.py /tmp/captioncut-ci-input.mp4
captioncut render /tmp/captioncut-ci-input.mp4 \
  --subtitles examples/short.srt \
  --output /tmp/captioncut-ci-output.mp4 \
  --srt-output /tmp/captioncut-ci-output.srt \
  --start 0.5 --end 3.5
ffprobe -v error -show_entries format=duration \
  -of default=noprint_wrappers=1:nokey=1 /tmp/captioncut-ci-output.mp4
```

## 许可证

本项目遵循仓库中的 [LICENSE](LICENSE) 许可。
