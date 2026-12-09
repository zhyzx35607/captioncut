# 单独导出视频音轨示例

`sample.mp4` 是用 FFmpeg 绘制的原创短片，几何图案的色相会随时间变化。画面为 640×360，时长 6 秒，并含有 440 Hz 合成音轨。它无需网络下载、外部素材或额外 Python 依赖。

需要重新生成示例时，在仓库根目录运行：

```bash
python3 examples/audio_export/generate_sample.py --output /tmp/captioncut-audio-demo.mp4
```

运行 `captioncut serve` 并在网页中打开视频。视频加载后，“导出完整音轨”区域会显示音轨时长和目标格式；选择 WAV、MP3 或 AAC 后即可导出并下载完整音轨。

命令行导出 WAV：

```bash
captioncut audio-export examples/audio_export/sample.mp4 \
  --output /tmp/captioncut-audio-demo.wav --format wav
```

也可以将输出格式换为 MP3 或 AAC：

```bash
captioncut audio-export examples/audio_export/sample.mp4 \
  --output /tmp/captioncut-audio-demo.mp3 --format mp3
captioncut audio-export examples/audio_export/sample.mp4 \
  --output /tmp/captioncut-audio-demo.m4a --format aac
```

批量处理时，输出路径指定为目录：

```bash
captioncut audio-export clips/*.mp4 clips/*.mov \
  --output exported-audio/ --format mp3
```

查看完整参数：

```bash
captioncut audio-export --help
```
