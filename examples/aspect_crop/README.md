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

在浏览器打开终端显示的地址，按以下步骤预览并导出：

1. 在“选择本地视频”中打开刚生成的视频，再用“导入 SRT 字幕”载入本目录的 `sample.srt`。
2. 在“输出比例”中选择 9:16、1:1 或 16:9；拖动取景框，或使用“水平位置”和“垂直位置”控制调整保留区域。红色与青绿色区域可以帮助确认取景范围。
3. 检查最终画面预览、字幕位置和输出分辨率；按需填写片段起点和终点（秒，留空表示使用完整视频），然后点击“导出裁切视频”。

网页会将导入的 SRT 字幕绘制在最终画布上，并保留所选时间范围内的音轨。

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

## 实际导出与验证记录

仓库附有本示例生成的[竖屏成片](portrait-9x16.mp4)。验证时使用上面的原创视频生成器创建 1280×720、8 秒的横屏源片，再按 9:16、水平位置 78%、垂直位置 50%、第 1 至 7 秒导出；此命令未指定字幕文件：

```bash
python3 examples/aspect_crop/generate_sample.py --output /tmp/captioncut-aspect-source.mp4
PYTHONPATH=src python3 -m captioncut crop /tmp/captioncut-aspect-source.mp4 \
  --ratio 9:16 --horizontal 78 --vertical 50 \
  --output examples/aspect_crop/portrait-9x16.mp4 --start 1 --end 7
ffprobe -v error \
  -show_entries stream=codec_type,codec_name,width,height,duration \
  -show_entries format=duration,size -of json \
  examples/aspect_crop/portrait-9x16.mp4
ffmpeg -v error -i examples/aspect_crop/portrait-9x16.mp4 -f null -
```

`ffprobe` 实测输出为 H.264 视频流 396×704（严格 9:16），AAC 音频流，容器时长 6.000 秒、大小 62,468 字节；FFmpeg 完整解码检查通过。
