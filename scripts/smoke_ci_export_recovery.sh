#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
: "${TMPDIR:?请先将 TMPDIR 设置为临时目录}"
mkdir -p -- "$TMPDIR"
TMPDIR="$(cd -- "$TMPDIR" && pwd -P)"
export TMPDIR
WORK_DIR="$(mktemp -d "$TMPDIR/captioncut-ci-export.XXXXXX")"

cleanup() {
    local status=$?
    trap - EXIT
    rm -rf -- "$WORK_DIR"
    exit "$status"
}
trap cleanup EXIT

export UV_PROJECT_ENVIRONMENT="$WORK_DIR/venv"
export UV_CACHE_DIR="$WORK_DIR/uv-cache"
export UV_HTTP_TIMEOUT="${UV_HTTP_TIMEOUT:-300}"
export UV_LOCK_TIMEOUT="${UV_LOCK_TIMEOUT:-600}"
export PYTHONPYCACHEPREFIX="$WORK_DIR/python-cache"
unset PYTHONPATH PYTHONHOME

command -v uv >/dev/null
command -v ffmpeg >/dev/null
command -v ffprobe >/dev/null
command -v python >/dev/null

uv sync --project "$ROOT" --locked --no-default-groups --no-editable \
    --python "$(command -v python)" --no-python-downloads

venv_python="$UV_PROJECT_ENVIRONMENT/bin/python"
cd -- "$WORK_DIR"
"$venv_python" - <<'PY'
from pathlib import Path
import sys

import captioncut

module = Path(captioncut.__file__).resolve()
if not module.is_relative_to(Path(sys.prefix).resolve()):
    raise SystemExit(f"未从隔离环境导入已安装软件包：{module}")
print("独立空缓存安装通过，已从隔离环境加载非 editable 软件包")
PY

input_video="$WORK_DIR/input.mp4"
input_srt="$WORK_DIR/input.srt"
output_video="$WORK_DIR/output.mp4"
output_srt="$WORK_DIR/output.srt"

"$venv_python" "$ROOT/examples/audio_export/generate_sample.py" --output "$input_video"

cat >"$input_srt" <<'SRT'
1
00:00:00,500 --> 00:00:02,400
海岸线上的灯火渐次亮起。

2
00:00:02,500 --> 00:00:04,600
远方的列车穿过静默的山谷。

3
00:00:04,600 --> 00:00:05,800
晨光沿着窗沿慢慢移动。
SRT

"$UV_PROJECT_ENVIRONMENT/bin/captioncut" render "$input_video" \
    --subtitles "$input_srt" \
    --output "$output_video" \
    --srt-output "$output_srt" \
    --start 1 \
    --end 5 \
    --offset 0.2 \
    --font-size 36 \
    --position bottom

for output in "$output_video" "$output_srt"; do
    if [[ ! -f "$output" || ! -r "$output" || ! -s "$output" ]]; then
        printf '导出文件必须存在、可读取且非空：%s\n' "$output" >&2
        exit 1
    fi
done
printf 'MP4 与 SRT 输出均为存在、可读取的非空普通文件\n'

"$venv_python" - "$output_srt" <<'PY'
from pathlib import Path
import sys

actual = Path(sys.argv[1]).read_text(encoding="utf-8")
expected = (
    "1\n00:00:00,000 --> 00:00:01,600\n海岸线上的灯火渐次亮起。\n\n"
    "2\n00:00:01,700 --> 00:00:03,800\n远方的列车穿过静默的山谷。\n\n"
    "3\n00:00:03,800 --> 00:00:04,000\n晨光沿着窗沿慢慢移动。\n"
)
if actual != expected:
    raise SystemExit(
        "导出的 SRT 与预期不符。\n"
        f"预期：\n{expected}\n"
        f"实际：\n{actual}"
    )
print("SRT 内容验证通过：3 条字幕、中文正文、裁切与偏移时间码完全匹配")
PY

"$venv_python" - "$output_video" <<'PY'
import json
import subprocess
import sys

output = sys.argv[1]
probe = subprocess.run(
    [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "stream=codec_type,codec_name,width,height",
        "-show_entries",
        "format=duration",
        "-of",
        "json",
        output,
    ],
    check=True,
    capture_output=True,
    text=True,
)
metadata = json.loads(probe.stdout)
streams = metadata.get("streams", [])
video_streams = [stream for stream in streams if stream.get("codec_type") == "video"]
audio_streams = [stream for stream in streams if stream.get("codec_type") == "audio"]
if len(video_streams) != 1:
    raise SystemExit(f"应有一个视频流，实际为：{video_streams}")
if len(audio_streams) != 1:
    raise SystemExit(f"应有一个音频流，实际为：{audio_streams}")
video = video_streams[0]
if video.get("codec_name") != "h264":
    raise SystemExit(f"输出视频编码错误：{video}")
if (video.get("width"), video.get("height")) != (640, 360):
    raise SystemExit(f"输出画幅错误：{video}")
if audio_streams[0].get("codec_name") != "aac":
    raise SystemExit(f"输出音频编码错误：{audio_streams[0]}")
duration = float(metadata["format"]["duration"])
if abs(duration - 4) >= 0.2:
    raise SystemExit(f"输出时长错误：{duration:.3f} 秒")
print(f"ffprobe 验证通过：H.264，640×360，{duration:.3f} 秒，含 AAC 音轨")
PY

"$venv_python" - "$input_video" "$output_video" <<'PY'
import subprocess
import sys


def bottom_frame(video: str, second: str) -> bytes:
    return subprocess.run(
        [
            "ffmpeg", "-v", "error", "-xerror", "-ss", second, "-i", video,
            "-frames:v", "1", "-vf", "crop=640:100:0:260",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1",
        ],
        check=True,
        capture_output=True,
    ).stdout


plain = bottom_frame(sys.argv[1], "1.4")
burned = bottom_frame(sys.argv[2], "0.4")
if len(plain) != 640 * 100 * 3 or len(burned) != len(plain):
    raise SystemExit("无法读取完整的字幕区域画面")
changed = sum(abs(actual - original) > 40 for actual, original in zip(burned, plain))
if changed <= 1_000:
    raise SystemExit(f"未检测到字幕烧录：仅 {changed} 个颜色分量发生明显变化")
print(f"字幕烧录画面验证通过：{changed} 个颜色分量发生明显变化")
PY

ffmpeg -v error -xerror -i "$output_video" -f null -

printf '字幕视频导出冒烟通过；ffprobe 和完整解码均通过。临时文件位于 %s，退出时已清理。\n' "$WORK_DIR"
