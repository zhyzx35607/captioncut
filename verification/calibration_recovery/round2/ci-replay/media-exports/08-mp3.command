uv run python examples/audio_export/generate_sample.py --output "$RUNNER_TEMP/captioncut-audio-demo.mp4"
uv run captioncut audio-export "$RUNNER_TEMP/captioncut-audio-demo.mp4" \
  --output "$RUNNER_TEMP/captioncut-audio-demo.mp3" --format mp3
uv run python - "$RUNNER_TEMP/captioncut-audio-demo.mp3" <<'PY'
import json
import subprocess
import sys

output = sys.argv[1]
result = subprocess.run(
    ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name,duration",
     "-show_entries", "format=duration", "-of", "json", output],
    check=True, capture_output=True, text=True,
)
metadata = json.loads(result.stdout)
audio = next(stream for stream in metadata["streams"] if stream["codec_type"] == "audio")
duration = float(audio.get("duration") or metadata["format"]["duration"])
assert audio["codec_name"] == "mp3", f"输出不是 MP3：{audio}"
assert abs(duration - 6) < 0.25, f"音轨时长错误：{duration:.3f} 秒"
subprocess.run(["ffmpeg", "-v", "error", "-i", output, "-f", "null", "-"], check=True)
print(f"MP3 音轨可完整解码：{duration:.3f} 秒")
PY
