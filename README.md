# CaptionCut

CaptionCut 是一个本地视频字幕与片段剪辑工具。它使用本地 Whisper 兼容模型生成带时间戳的 SRT 字幕，提供浏览器编辑页面，并通过 FFmpeg 裁剪视频和烧录字幕。CPU 可运行，安装合适的 CUDA 环境后也可使用 GPU。

## 快速开始

需要 Python 3.10 或更高版本、[uv](https://docs.astral.sh/uv/) 和包含 `ffmpeg`、`ffprobe` 的 FFmpeg。Ubuntu/Debian 可执行：

```bash
sudo apt-get update && sudo apt-get install -y ffmpeg
uv sync --extra asr
uv run captioncut transcribe input.mp4 -o work/captions.srt --model base --language zh
uv run captioncut export input.mp4 -s work/captions.srt -o work/captioned.mp4 --start 0 --end 30
```

将 `input.mp4` 替换为待处理视频。首次使用会下载所选的 Whisper 模型。暂不安装转写依赖时，可执行 `uv sync`，再用已有 SRT 运行 `export`。macOS 可用 `brew install ffmpeg` 安装 FFmpeg。Windows 请安装 FFmpeg，并将包含 `ffmpeg`、`ffprobe` 的 `bin` 目录加入 PATH。

## 功能

- `transcribe` 导入视频并生成带时间戳的 SRT，支持 faster-whisper，也兼容已安装的 openai-whisper。
- `web` 启动本机字幕编辑器，可上传视频、转写、逐条修改字幕文本和时间、预览视频并导出成片。
- `export` 按时间范围裁剪视频，可将字幕烧录到 H.264/AAC MP4。
- `smoke` 使用仓库内的真实视频样例验证视频输入、SRT 生成和 FFmpeg 成片导出。

## 安装

在仓库根目录安装基础工具：

```bash
uv sync
```

安装本地语音识别后端：

```bash
uv sync --extra asr
```

`faster-whisper` 默认使用 CPU。CUDA 环境需安装与显卡驱动匹配的 CUDA 运行库，然后指定 `--device cuda`。转写命令也接受 `--device auto` 和 `--compute-type`，模型可填 `tiny`、`base`、`small` 等名称或本地模型路径。模型由识别后端下载并缓存在本机，视频不会上传。

## 命令行

生成字幕：

```bash
uv run captioncut transcribe input.mp4 -o work/captions.srt --model base --language zh
```

GPU 转写示例：

```bash
uv run captioncut transcribe input.mp4 -o work/captions.srt --model small --language zh --device cuda
```

裁剪并烧录字幕。时间单位为秒，省略 `--start`、`--end` 时处理完整视频：

```bash
uv run captioncut export input.mp4 -s work/captions.srt -o work/captioned.mp4 --start 10 --end 40
```

只裁剪、不烧录字幕可加 `--no-burn`。常用帮助命令：

```bash
uv run captioncut --help
uv run captioncut transcribe --help
uv run captioncut export --help
```

## 网页字幕编辑器

启动本机服务：

```bash
uv run captioncut web --host 127.0.0.1 --port 8765
```

打开 <http://127.0.0.1:8765/>，上传视频后可启动本地转写，或手动新增字幕。选择字幕条目可跳转预览对应时间，修改每条字幕的文本、开始时间和结束时间，再填写可选的裁剪范围并导出 MP4。服务默认监听本机地址，按 `Ctrl-C` 停止。页面的模型和设备选项默认为 `base` 与 CPU。

## 实跑验证

仓库提供真实媒体样例 `tests/fixtures/sample.mp4`。执行以下命令会调用本机 FFmpeg：

```bash
uv run captioncut smoke --fixture tests/fixtures/sample.mp4 --output /tmp/captioncut-smoke
```

验证产物包括 `captions.srt`、`captioned.mp4` 和 `smoke.json`。安装了识别后端时使用本地模型；没有可用模型时，SRT 会写入明确标记的待编辑字幕，仍可验证媒体处理与字幕烧录流程。测试字幕不代表语音识别结果。

## 开发

```bash
uv sync --group dev
uv run python -m compileall captioncut
uv run pytest -q
```

GitHub Actions 会运行精简检查和实跑媒体冒烟验证。提交说明使用简体中文。

## 许可证

本项目按仓库中的 [LICENSE](LICENSE) 文件发布。
