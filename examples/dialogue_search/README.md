# 搜索台词并导出视频片段

这个示例用 FFmpeg 生成一段 8 秒的原创几何动画。视频每两秒切换一次背景、图形和提示音。随附的 `sample.srt` 包含五条字幕，其中第 1 条和第 3 条都含有“灯塔”。

## 命令行流程

在仓库根目录运行示例，终端需能执行 `captioncut`、`ffmpeg` 和 `ffprobe`。系统需安装中文字库，以便在 MP4 中烧录中文字幕。安装方法见[系统要求与安装](../../README.md#系统要求与安装)。

### Linux 和 macOS

```bash
WORK_DIR="$(mktemp -d "${TMPDIR:-/tmp}/captioncut-dialogue-search-XXXXXX")"

python3 examples/dialogue_search/generate_sample.py \
  --output "$WORK_DIR/dialogue.mp4"

captioncut subtitle-search examples/dialogue_search/sample.srt "灯塔"

captioncut dialogue-clip "$WORK_DIR/dialogue.mp4" \
  -s examples/dialogue_search/sample.srt \
  "灯塔" \
  --match 2 \
  --before 0.25 \
  --after 0.25 \
  -o "$WORK_DIR/dialogue-clip.mp4" \
  --subtitle-output "$WORK_DIR/dialogue-clip.srt"
```

`subtitle-search` 按字幕起始时间列出命中项，每项显示它在源字幕中的位置。`dialogue-clip` 同时显示匹配项序号和原字幕序号。“灯塔”命中两条字幕，`--match 2` 选择第 2 个匹配项，对应原字幕第 3 条。匹配项序号从 1 开始。省略 `--match` 时，命令会显示列表并提示输入要导出的匹配项序号。

所选台词的源时间为 3.750–5.250 秒。`--before 0.25` 和 `--after 0.25` 将视频范围扩展为 3.500–5.500 秒。导出的 SRT 保留与片段相交的字幕，按片段边界裁切并重新计时，因此示例台词在 SRT 中的时间为 0.250–1.750 秒。省略 `--subtitle-output` 时，SRT 会与 MP4 同目录且使用相同的文件名主体。两个输出路径都需指向新文件。

用 `ffprobe` 和 `cat` 检查生成结果。

```bash
ffprobe -v error -show_entries format=duration \
  -of default=noprint_wrappers=1:nokey=1 "$WORK_DIR/dialogue-clip.mp4"
cat "$WORK_DIR/dialogue-clip.srt"
```

片段时长约为 2 秒，输出字幕只有一条。

```srt
1
00:00:00,250 --> 00:00:01,750
沿着灯塔的光返航。
```

### PowerShell

```powershell
$workDir = Join-Path ([System.IO.Path]::GetTempPath()) "captioncut-dialogue-search-$([guid]::NewGuid())"
New-Item -ItemType Directory -Path $workDir | Out-Null
python examples/dialogue_search/generate_sample.py --output (Join-Path $workDir "dialogue.mp4")
captioncut subtitle-search examples/dialogue_search/sample.srt "灯塔"
captioncut dialogue-clip (Join-Path $workDir "dialogue.mp4") -s examples/dialogue_search/sample.srt "灯塔" --match 2 --before 0.25 --after 0.25 -o (Join-Path $workDir "dialogue-clip.mp4") --subtitle-output (Join-Path $workDir "dialogue-clip.srt")
```

## 网页流程

运行 `captioncut serve --workspace "$WORK_DIR/workspace"`。在 PowerShell 中运行 `captioncut serve --workspace (Join-Path $workDir "workspace")`。打开终端显示的本地地址，导入临时目录中的 `dialogue.mp4` 和随附的 `sample.srt`。

在“搜索字幕”中输入“灯塔”，点击第 2 个结果可跳到 3.75 秒。勾选这个结果并点击“将勾选字幕设为片段”，将片段起点和终点分别设为 3.50 秒和 5.50 秒。点击“试听此段”核对范围，再点击“导出 MP4 和 SRT”，从结果列表分别下载视频和字幕。字幕的时间与上方 SRT 示例一致。
