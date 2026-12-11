# 静音剪辑示例

样例视频由脚本生成，包含三句普通话合成语音，语句之间留有多段明显静音。生成需要 `ffmpeg` 和 `espeak-ng`；也可使用带 `flite` 滤镜的 FFmpeg。

```bash
python3 examples/silence_trimmer/generate_sample.py \
  --output examples/silence_trimmer/sample.mp4
```

启动 `captioncut serve` 并导入样例，设置最短静音为 1.5 秒、音量阈值为 -35 dB。“前保留（秒）”和“后保留（秒）”默认各为 0.15 秒，可在 0 至 5 秒间以 0.05 秒步进调整。点击检测后，时间轴会标出候选静音。点击“试听本段”检查内容，将一段改为保留，再预览并导出紧凑视频。字幕会按剪后时间轴调整，导出使用现有 FFmpeg 流程。

命令行 `captioncut silence-cut` 也可在生成检测计划时设置静音区间前后的保留时长。`--keep-before` 和 `--keep-after` 默认各为 0.15 秒。下面将前保留设为 0.2 秒、后保留设为 0.25 秒，并保存可编辑的检测计划：

```bash
captioncut silence-cut examples/silence_trimmer/sample.mp4 \
  --min-duration 1.5 --noise-db -35 \
  --keep-before 0.2 --keep-after 0.25 \
  --plan-output examples/silence_trimmer/plan.json --dry-run
```

编辑计划 JSON，将一段的 `remove` 改为 `false`，再通过 `--segments` 导出。计划中编辑后的区间边界视为最终选择，导出时不会再次应用前后保留时长：

```bash
captioncut silence-cut examples/silence_trimmer/sample.mp4 \
  --segments examples/silence_trimmer/plan.json \
  --output examples/silence_trimmer/compact.mp4
```

在网页中检查时间轴是否显示多段候选静音，逐段试听并导出。命令行导出后，可查看输出文件的音视频流并完整解码，确认成片可用：

```bash
ffprobe -v error -show_entries stream=codec_type,codec_name,duration \
  -show_entries format=duration -of json examples/silence_trimmer/compact.mp4
ffmpeg -v error -xerror -i examples/silence_trimmer/compact.mp4 -f null -
```
