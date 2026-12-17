uv run python examples/vertical_reframe/generate_sample.py --output "$RUNNER_TEMP/captioncut-reframe-demo.mp4"
for mode in crop blur; do
  uv run captioncut crop "$RUNNER_TEMP/captioncut-reframe-demo.mp4" \
    --ratio 9:16 --mode "$mode" --horizontal 50 --vertical 50 \
    --subtitles examples/vertical_reframe/sample.srt \
    --output "$RUNNER_TEMP/captioncut-reframe-$mode.mp4" \
    --start 1 --end 7 --font-size 32 --position 8
done
uv run python - "$RUNNER_TEMP/captioncut-reframe-crop.mp4" "$RUNNER_TEMP/captioncut-reframe-blur.mp4" <<'PY'
import json
import subprocess
import sys

for output in sys.argv[1:]:
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height",
         "-show_entries", "format=duration", "-of", "json", output],
        check=True, capture_output=True, text=True,
    )
    metadata = json.loads(result.stdout)
    video = next(stream for stream in metadata["streams"] if stream["codec_type"] == "video")
    duration = float(metadata["format"]["duration"])
    assert video["width"] * 16 == video["height"] * 9, f"输出不是 9:16：{video}"
    assert abs(duration - 6) < 0.2, f"导出时长错误：{duration:.3f} 秒"
    assert any(stream["codec_type"] == "audio" for stream in metadata["streams"])
    subprocess.run(["ffmpeg", "-v", "error", "-i", output, "-f", "null", "-"], check=True)
    print(f"{output} 可完整解码：{video['width']}×{video['height']}，{duration:.3f} 秒，含音轨")
PY
