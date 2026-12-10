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

## 实测记录

使用仓库中的 `sample.mp4` 验证。源文件含 13.500 秒 H.264 视频流和 13.500 秒 AAC 音轨。设置最短静音为 1.5 秒、音量阈值为 -35 dB 后，CLI 与网页界面都检测到下列三段，网页时间轴显示 3 个候选标记。

| 区间 | 时长 | 处理 |
| --- | ---: | --- |
| 1.22980–4.21197 秒 | 2.98217 秒 | 剪除 |
| 5.69655–8.03134 秒 | 2.33479 秒 | 保留 |
| 8.75773–13.50000 秒 | 4.74227 秒 | 剪除 |

在网页中点击第二段的“保留此段”后，时间轴显示 1 个已保留标记，预计缩短 7.72444 秒，预计成片为 5.77556 秒。网页和 CLI 均通过现有 FFmpeg 导出流程生成成片。两份成片的 MP4 容器和 AAC 音轨时长均为 5.796009 秒，H.264 视频流为 5.791667 秒。容器实际缩短 7.703991 秒，比预计成片时长长 0.020449 秒。两份成片均通过 FFmpeg 完整解码检查。

以下命令可复现 CLI 检测、保留第二段并导出：

```bash
PYTHONPATH=src python3 -m captioncut silence-cut examples/silence_trimmer/sample.mp4 \
  --min-duration 1.5 --noise-db -35 \
  --plan-output /tmp/captioncut-silence-plan.json --dry-run

python3 - <<'PY'
import json
from pathlib import Path

plan_path = Path("/tmp/captioncut-silence-plan.json")
plan = json.loads(plan_path.read_text(encoding="utf-8"))
plan["segments"][1]["remove"] = False
plan_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
PY

PYTHONPATH=src python3 -m captioncut silence-cut examples/silence_trimmer/sample.mp4 \
  --segments /tmp/captioncut-silence-plan.json \
  --output /tmp/captioncut-silence-compact.mp4

ffprobe -v error -show_entries stream=codec_type,codec_name,duration \
  -show_entries format=duration -of json /tmp/captioncut-silence-compact.mp4
ffmpeg -v error -xerror -i /tmp/captioncut-silence-compact.mp4 -f null -
```

网页复现时启动 `captioncut serve` 并导入同一源文件，设置相同检测参数，点击“检测静音”，再将第二段设为保留并导出。检测接口与导出接口均返回 HTTP 200，下载的成片大小为 51,436 字节。
