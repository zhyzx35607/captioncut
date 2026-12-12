# 字幕精华样例

`generate_sample.py` 会用 FFmpeg 生成 9 秒的原创短片。视频由三段各 3 秒的彩色画面和不同频率的合成声音组成，便于确认选中片段后画面、声音和顺序都正确。`sample.srt` 对应三段画面中的对白。

```bash
python3 examples/highlight_reel/generate_sample.py \
  --output /tmp/captioncut-highlight-reel.mp4
captioncut serve
```

在网页中导入 `/tmp/captioncut-highlight-reel.mp4` 和本目录的 `sample.srt`。勾选第一条和第三条字幕，片段前后保留时长可以先设为 `0`，确认预览摘要显示两段、预计时长约 4 秒后点击“导出精华视频和字幕”。导出的 MP4 会按第一段、第三段的原视频顺序拼接，SRT 会从 0 秒重新计时，第三段字幕会从约 2 秒开始。

增加统一的前后保留时长后，网页会在预计合集时长中计入留白，并自动合并相互重叠的区间。导出结果中的视频包含原音轨，字幕文件可以继续用于现有的字幕烧录入口。
