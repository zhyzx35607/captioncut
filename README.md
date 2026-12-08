# CaptionCut

CaptionCut 是一个在本机运行的视频字幕与片段剪辑工具。它可以导入视频，使用本地 Whisper 兼容模型生成带时间戳的字幕，在浏览器中逐条校对文字和时间，按时间范围裁剪视频，并通过 FFmpeg 将字幕烧录到成片。视频、音频和字幕都留在本机，CPU 环境也可以运行。

## 功能

- `transcribe` 命令导入视频并生成 SRT 字幕，支持 `faster-whisper` 或 `openai-whisper`。
- 简洁的本地网页编辑器，逐条修改字幕文字和起止时间，预览当前片段并导出成片。
- `export` 命令按起止秒数裁剪视频并烧录字幕，输出 MP4。
- `smoke` 命令使用真实视频样例一次跑通输入、字幕生成和成片导出流程。
- 默认 CPU 推理，可通过 `--device cuda` 使用 CUDA；识别模型可按机器性能选择。

## 安装依赖

需要 Python 3.10 或更高版本、[uv](https://docs.astral.sh/uv/) 和 FFmpeg（包含 `ffmpeg`、`ffprobe`）。

Ubuntu/Debian：

```bash
sudo apt-get update && sudo apt-get install -y ffmpeg
```

macOS（Homebrew）：

```bash
brew install ffmpeg
```

Windows 可从 [ffmpeg.org](https://ffmpeg.org/download.html) 安装 FFmpeg，并将 `bin` 目录加入 PATH。

在项目根目录安装项目：

```bash
uv sync
```

基础安装提供 CLI、网页入口和媒体处理。要启用本地语音识别并安装 faster-whisper：

```bash
uv sync --extra asr
```

`faster-whisper` 会在首次运行时下载所选模型。模型文件由对应库缓存到本机，不会上传视频内容。CUDA 用户还需要安装与显卡驱动匹配的 CUDA 运行库，并把设备参数设为 `cuda`。项目也兼容已安装的 `openai-whisper`。

## 一键生成字幕并导出

将输入视频替换为自己的文件：

```bash
uv run captioncut transcribe input.mp4 -o work/captions.srt --model base --device cpu --language zh
uv run captioncut export input.mp4 -s work/captions.srt -o work/captioned.mp4 --start 0 --end 30
```

`--start` 和 `--end` 单位是秒，省略时导出完整视频。`--model` 可以填写 Whisper 模型名称（如 `tiny`、`base`、`small`）或本地模型路径。GPU 环境示例：

```bash
uv run captioncut transcribe input.mp4 -o work/captions.srt --model medium --device cuda --language zh
```

转写命令需要安装 `faster-whisper` 或 `openai-whisper`。`smoke` 在未安装识别后端时会明确标记并使用测试字幕验证真实视频解码、SRT 写入和 FFmpeg 烧录。要在冒烟流程中验证本地语音识别，请先安装上述识别后端。

## 网页字幕编辑器

启动本地网页服务：

```bash
uv run captioncut web --host 127.0.0.1 --port 8765
```

浏览器打开 <http://127.0.0.1:8765/>，上传视频并生成字幕，或点击“新增字幕”手动录入。编辑器会显示每条字幕的文字、开始时间和结束时间，视频预览可跳转到当前条目的时间。编辑完成后填写可选的裁剪起止时间，点击导出即可下载烧录字幕的 MP4。服务默认只监听本机地址，终端按 `Ctrl-C` 停止。网页默认为本机 CPU 识别，可在页面选择设备和模型。

## 实跑冒烟验证

仓库提供真实媒体样例 `tests/fixtures/sample.mp4`。以下命令不使用 Mock，会调用本机 FFmpeg 完成完整流程：

```bash
uv run captioncut smoke --fixture tests/fixtures/sample.mp4 --output /tmp/captioncut-smoke
```

成功后，`/tmp/captioncut-smoke/` 中包含 `captions.srt`、`captioned.mp4` 和 `smoke.json`。也可以指定 `--start`、`--end` 验证片段裁剪。安装了语音识别后端时会使用本地模型生成字幕，未安装时报告会注明使用测试字幕。

## 常用命令

```text
uv run captioncut --help
uv run captioncut transcribe --help
uv run captioncut export --help
uv run captioncut web --help
uv run captioncut smoke --help
```

导出的字幕是 UTF-8 编码的 SRT 文件，时间格式为 `时:分:秒,毫秒`。FFmpeg 使用 `libx264` 编码视频、AAC 编码音频，并启用快速开始标记，适合在常见播放器中直接播放。

## 开发与 CI

运行精简检查：

```bash
uv run python -m compileall captioncut
uv sync --group dev
uv run pytest -q
```

GitHub Actions 会执行同一组检查。提交说明请使用简体中文。

## 许可证

本项目按仓库中的 [LICENSE](LICENSE) 文件发布。
