# 首次导出样例

本目录提供一段无需下载素材的短视频和简体中文字幕，适合第一次验证 CaptionCut 的字幕烧录导出。视频由 `generate_sample.py` 调用安装包内的 `captioncut.first_export` 生成器，通过 FFmpeg 的 `lavfi` 输入生成，包含颜色随时间变化的几何图案和 440 Hz 合成音轨（不是对白）；字幕是 UTF-8 编码的旁置 SRT。网页与本目录共用同一套生成逻辑，安装后的网页不依赖仓库中的 `examples` 目录。除 Python 标准库和 FFmpeg 外不需要额外依赖。

## 生成素材

在仓库根目录执行：

```bash
example_dir="$(mktemp -d "${TMPDIR:-/tmp}/captioncut-first-export.XXXXXX")"
python3 examples/first-export/generate_sample.py \
  --output "$example_dir/sample.mp4" \
  --subtitles "$example_dir/sample.srt"
printf '样例目录：%s\n' "$example_dir"
```

脚本会创建两个文件，并用 `ffprobe`（若在 `PATH` 中）打印实际容器、编码、分辨率和时长。预期源片规格为：MP4 容器、H.264 `960×540`、`24 fps`、AAC `48 kHz`，时长约 `8` 秒。运行时只需要能找到支持 `libx264` 编码的 `ffmpeg`；没有 `ffprobe` 时脚本仍会生成文件并打印预期规格。重复运行会覆盖指定的样例输出文件。

首次生成后保留同一个终端中的 `example_dir` 变量，供后续导出及复查命令使用；所有产物均保存在 `${TMPDIR:-/tmp}` 下的专属临时目录。安装 CaptionCut 后也可以不依赖源码仓库，调用相同的生成入口：

```bash
python3 -m captioncut.first_export \
  --output "$example_dir/sample.mp4" \
  --subtitles "$example_dir/sample.srt"
```

## 导出带字幕视频

先确保 CaptionCut 已安装，然后在仓库根目录运行：

```bash
captioncut render "$example_dir/sample.mp4" \
  --subtitles "$example_dir/sample.srt" \
  --output "$example_dir/captioned.mp4" \
  --font-size 36
```

导出的成片仍是 MP4/H.264，视频时长约 `8` 秒；字幕会烧录在画面底部，原始源片和 SRT 不会被覆盖。中文烧录需要系统中存在可用的中文字体；Ubuntu 或 Debian 可安装 `fonts-noto-cjk`。

可用以下命令复查产物并完整解码：

```bash
ffprobe -v error \
  -show_entries stream=codec_type,codec_name,width,height,duration \
  -show_entries format=format_name,duration \
  -of default=noprint_wrappers=1 \
  "$example_dir/captioned.mp4"
ffmpeg -v error -xerror -i "$example_dir/captioned.mp4" -f null -
```
