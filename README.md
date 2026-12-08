# CaptionCut 本地视频剪辑

CaptionCut 可在本机预览视频、编辑 SRT 字幕并导出视频，也可从本地视频截取片段并导出 GIF。GIF 使用 FFmpeg 调色板生成，支持选择片段起止时间、输出宽度和帧率。视频处理在本机完成，GIF 导出无需字幕识别服务或模型密钥。

## 功能

- 在本地网页中选择视频、导入和编辑 SRT 字幕，预览并导出字幕成片。
- 在同一视频页面拖动选择片段，设置 GIF 宽度与帧率，预览并下载 GIF。
- 使用命令行导出 GIF，查看输出路径和文件体积。
- 原视频保持不变，字幕与 GIF 功能均在本机运行。

## 安装

需要 Python 3.10 或更高版本，以及 FFmpeg 提供的 `ffmpeg` 和 `ffprobe` 命令。Ubuntu 或 Debian 可运行：

```bash
sudo apt-get update
sudo apt-get install -y ffmpeg fonts-noto-cjk
```

macOS 可运行 `brew install ffmpeg`。Windows 用户可从 [FFmpeg 官方下载页](https://ffmpeg.org/download.html)获取安装包，并将 `bin` 目录加入 PATH。

安装 [uv](https://docs.astral.sh/uv/) 后，在仓库根目录运行：

```bash
uv sync
```

## 导出 GIF

从仓库自带的原创短片导出 1 到 5 秒片段，宽度为 320 像素，帧率为每秒 10 帧：

```bash
uv run python -m captioncut.gif_export examples/gif_export/sample.mp4 \
  --output /tmp/captioncut-sample.gif --start 1 --end 5 --width 320 --fps 10
```

命令会显示 GIF 保存位置和文件体积。也可查看命令行帮助：

```bash
uv run python -m captioncut.gif_export --help
```

## 本地网页

启动视频编辑网页：

```bash
uv run captioncut serve
```

打开终端显示的本地地址，选择视频后可拖动滑块设置 GIF 片段，预览并下载导出结果。页面也保留原有的 SRT 导入、字幕编辑和视频导出功能。按 `Ctrl-C` 停止服务。

## 字幕视频导出

导入 SRT 后可通过网页编辑字幕。命令行也可裁剪视频并烧录字幕：

```bash
uv run captioncut render input.mp4 -s captions.srt -o captioned.mp4 \
  --start 5 --end 25 --offset 0.2 --font-size 48 --position bottom \
  --srt-output clipped.srt
```

## 检查

安装开发依赖后运行 Python 编译检查与精简功能测试：

```bash
uv sync --group dev
uv run python -m compileall -q src/captioncut
uv run python -m captioncut.gif_export --help
uv run pytest -q
```
