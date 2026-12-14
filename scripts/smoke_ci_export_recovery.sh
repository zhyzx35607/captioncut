#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
: "${TMPDIR:?请先将 TMPDIR 设置为临时目录}"
mkdir -p -- "$TMPDIR"
WORK_DIR="$(mktemp -d "$TMPDIR/captioncut-ci-export.XXXXXX")"

cleanup() {
    local status=$?
    trap - EXIT
    rm -rf -- "$WORK_DIR"
    exit "$status"
}
trap cleanup EXIT

export UV_PROJECT_ENVIRONMENT="$WORK_DIR/venv"
export UV_CACHE_DIR="$TMPDIR/uv-cache"
export UV_HTTP_TIMEOUT="${UV_HTTP_TIMEOUT:-300}"
export UV_LOCK_TIMEOUT="${UV_LOCK_TIMEOUT:-600}"
export PYTHONPYCACHEPREFIX="$WORK_DIR/python-cache"

command -v uv >/dev/null
command -v ffmpeg >/dev/null
command -v ffprobe >/dev/null
command -v python >/dev/null

uv sync --project "$ROOT" --locked --no-default-groups

input_video="$WORK_DIR/input.mp4"
input_srt="$WORK_DIR/input.srt"
output_video="$WORK_DIR/output.mp4"
output_srt="$WORK_DIR/output.srt"

python "$ROOT/examples/audio_export/generate_sample.py" --output "$input_video"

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

uv run --project "$ROOT" --no-sync captioncut render "$input_video" \
    --subtitles "$input_srt" \
    --output "$output_video" \
    --srt-output "$output_srt" \
    --start 1 \
    --end 5 \
    --offset 0.2 \
    --font-size 36 \
    --position bottom

[[ -s "$output_video" ]]
[[ -s "$output_srt" ]]

python - "$output_srt" <<'PY'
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
PY

python - "$output_video" <<'PY'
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
if (video.get("width"), video.get("height")) != (640, 360):
    raise SystemExit(f"输出画幅错误：{video}")
if audio_streams[0].get("codec_name") != "aac":
    raise SystemExit(f"输出音频编码错误：{audio_streams[0]}")
duration = float(metadata["format"]["duration"])
if abs(duration - 4) >= 0.2:
    raise SystemExit(f"输出时长错误：{duration:.3f} 秒")
print(f"ffprobe 验证通过：640×360，{duration:.3f} 秒，含 AAC 音轨")
PY

ffmpeg -v error -i "$output_video" -f null -

printf '字幕视频导出冒烟通过；ffprobe 和完整解码均通过。临时文件位于 %s，退出时已清理。\n' "$WORK_DIR"
