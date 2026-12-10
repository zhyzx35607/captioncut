# 静音剪辑示例

样例视频由脚本生成，包含三句普通话合成语音，语句之间留有多段明显静音。生成需要 `ffmpeg` 和 `espeak-ng`；也可使用带 `flite` 滤镜的 FFmpeg。

```bash
python3 examples/silence_trimmer/generate_sample.py \
  --output examples/silence_trimmer/sample.mp4
```

启动 `captioncut serve`，导入样例，设置最短静音为 1.5 秒、音量阈值为 -35 dB 并检测。时间轴会标出多段候选静音；逐段试听，将中间一段改为保留，再预览并导出紧凑视频。

命令行可先保存检测计划：

```bash
captioncut silence-cut examples/silence_trimmer/sample.mp4 \
  --min-duration 1.5 --noise-db -35 \
  --plan-output examples/silence_trimmer/plan.json --dry-run
```

编辑计划 JSON，将一段的 `remove` 改为 `false`，再导出：

```bash
captioncut silence-cut examples/silence_trimmer/sample.mp4 \
  --segments examples/silence_trimmer/plan.json \
  --output examples/silence_trimmer/compact.mp4
```

检查输入和成片时长及音视频可解码性：

```bash
ffprobe -v error -show_entries format=duration -of default=noprint_wrappers=1:nokey=1 \
  examples/silence_trimmer/sample.mp4
ffprobe -v error -show_entries format=duration -of default=noprint_wrappers=1:nokey=1 \
  examples/silence_trimmer/compact.mp4
ffmpeg -v error -xerror -i examples/silence_trimmer/compact.mp4 -f null -
```
