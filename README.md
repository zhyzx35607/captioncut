# CaptionCut

CaptionCut 在本机处理视频片段、字幕和 GIF。网页可选取视频片段、预览导出的动图并下载；命令行也能导出 GIF，或从 SRT 字幕生成裁剪后的视频。媒体文件在本机处理，不需要上传或模型密钥。

## 功能

- 本地网页导入视频，设置 GIF 片段、宽度和帧率，生成预览并下载。
- 使用 FFmpeg 调色板流程导出 GIF，显示时长和文件体积。
- 编辑 SRT 字幕，导出字幕文件或裁剪并烧录字幕的视频。
- 通过命令行导出 GIF 或处理已有视频和 SRT 文件。

## 安装

需要 Python 3.10 或更高版本，以及可从终端运行的 `ffmpeg` 和 `ffprobe`。

Ubuntu 或 Debian：

```bash
sudo apt-get update
sudo apt-get install -y ffmpeg fonts-noto-cjk
```

macOS：

```bash
brew install ffmpeg
```

Windows 可从 [FFmpeg 官网](https://ffmpeg.org/download.html)安装，并将 FFmpeg 的 `bin` 目录加入 PATH。

在仓库根目录安装：

```bash
python -m pip install .
```

## 截取并导出 GIF

启动本地网页：

```bash
captioncut serve
# 或：python -m captioncut serve
```

打开终端显示的地址（默认 `http://127.0.0.1:8765/`），选择视频，调整片段范围、宽度和帧率，生成预览后下载 GIF。服务默认只监听本机地址，按 `Ctrl-C` 停止。

仓库附带原创几何动画 `examples/gif_export/sample.mp4`。可用命令行导出该视频第 1 至 5 秒的片段：

```bash
python -m captioncut.gif_export examples/gif_export/sample.mp4 \
  --output /tmp/captioncut-片段.gif --start 1 --end 5 --width 480 --fps 12
```

GIF 的输出宽度以像素为单位，帧率以帧/秒为单位。查看参数：

```bash
python -m captioncut.gif_export --help
```

## 编辑字幕并导出视频

网页可导入视频与 SRT 字幕，编辑文本和时间后，下载新 SRT 或导出烧录字幕的视频。命令行可处理已有视频和 SRT：

```bash
captioncut render input.mp4 \
  --subtitles captions.srt \
  --output captioned.mp4 \
  --srt-output captioned.srt \
  --start 2 --end 18 \
  --offset 0.25 --font-size 36 --position 8
```

`--start` 和 `--end` 指定可选的裁剪范围；`--offset` 设置字幕整体偏移秒数，正数延后、负数提前。`--position` 设置字幕距画面底边的百分比，也可填 `top`、`center` 或 `bottom`。省略裁剪范围可处理整段视频。添加 `--no-burn` 可只裁剪视频而不烧录字幕。查看完整参数：

```bash
captioncut --help
captioncut render --help
captioncut serve --help
```

## 开发与持续集成

```bash
uv sync --group dev
uv run pytest -q
```

测试使用仓库内的真实视频样例与 FFmpeg 验证 GIF、字幕和网页导出流程。

## 许可证

本项目遵循仓库中的 [LICENSE](LICENSE) 许可。
