# 双锚点渐进漂移示例

此示例只用小型 SRT 文件即可演示双锚点校准，不需要先准备视频。原字幕开头比视频中的对应台词早 1 秒，中间早 2 秒，结尾早 3 秒；这类逐渐拉大的时差不能只靠整体平移修正。

从仓库根目录运行正式 CLI：

```bash
export TMPDIR="${TMPDIR:-$(mktemp -d)}"
mkdir -p "$TMPDIR"
WORK_DIR="$(mktemp -d "$TMPDIR/captioncut-two-anchor.XXXXXX")"

captioncut retime examples/two_anchor_sync/渐进漂移.srt \
  --source-a 2 --target-a 3 --source-b 12 --target-b 15 \
  --preview-only
captioncut retime examples/two_anchor_sync/渐进漂移.srt \
  --source-a 2 --target-a 3 --source-b 12 --target-b 15 \
  --output "$WORK_DIR/校准后.srt"
```

`source-a/source-b` 是原字幕中的秒数，`target-a/target-b` 是视频中的对应秒数。这里用前后两处对白作锚点：原第 2 秒对齐到视频第 3 秒，原第 12 秒对齐到视频第 15 秒。映射倍率为 `1.2`，所以中间第 7 秒会移动到第 9 秒，三条字幕起点依次从 2、7、12 秒变为 3、9、15 秒；字幕时长也按相同比例从 1 秒变为 1.2 秒。

导出文件应与随附的 [`校准结果.srt`](校准结果.srt) 一致。预览模式只显示映射和整轨跨度，不写文件；导出会写入新文件，不会覆盖原字幕。CLI 也可读取 `.vtt`；将输出路径改成 `.vtt` 即可导出 WebVTT。

要烧录视频片段检查校准后的字幕，可把 `VIDEO` 替换为自己的视频路径（视频需覆盖第 2 至 16.2 秒），再运行正式 `captioncut preview` 命令：

```bash
VIDEO="/path/to/your/video.mp4"
captioncut preview "$VIDEO" \
  -s "$WORK_DIR/校准后.srt" --start 2 --duration 14.2 \
  -o "$WORK_DIR/校准预览.mp4"
```
