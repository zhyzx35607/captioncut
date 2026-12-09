# 横屏视频比例裁切示例

本示例由 FFmpeg 本地生成，不需要下载视频素材。视频为 1280×720、8 秒，左侧使用红色标记，右侧使用青绿色标记，中间图形缓慢移动，并带有合成音轨和可切换的中文字幕轨道。配套 SRT 展示裁切前后的构图说明，网页工作台通过这份旁置 SRT 预览并烧录字幕。

## 生成示例视频

确保 `ffmpeg` 和 `ffprobe` 已安装并可在终端中运行，然后在仓库根目录执行：

```bash
python3 examples/aspect_crop/generate_sample.py --output /tmp/captioncut-aspect-demo.mp4
```

## 在网页中预览并导出

启动 CaptionCut 网页工作台：

```bash
captioncut serve
```

在浏览器打开终端显示的地址，选择刚生成的视频，导入本目录的 `sample.srt`。选择 9:16、1:1 或 16:9，然后拖动取景框，或使用水平、垂直位置控制调整保留区域。预览显示最终裁切效果、字幕位置和输出分辨率。设置片段起止时间后导出视频。红色与青绿色区域可以帮助确认取景框移动后的保留范围。

## 命令行导出

下面的示例裁切 1 至 7 秒，选择画面靠右的 9:16 区域，保留音轨并将中文 SRT 字幕烧录到最终画布：

```bash
captioncut crop /tmp/captioncut-aspect-demo.mp4 \
  --ratio 9:16 --horizontal 78 --vertical 50 \
  --subtitles examples/aspect_crop/sample.srt \
  --output /tmp/captioncut-aspect-portrait.mp4 \
  --start 1 --end 7 --font-size 32 --position 8
```

`--horizontal` 和 `--vertical` 的范围为 0 到 100。水平位置从左到右，垂直位置从上到下。可将 `--ratio` 改为 `1:1` 或 `16:9` 导出方形或横屏画面。运行 `captioncut crop --help` 查看完整参数。
