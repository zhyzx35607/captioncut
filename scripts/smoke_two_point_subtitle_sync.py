#!/usr/bin/env python3
"""Exercise two-point subtitle correction through preview and video export."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOT = PROJECT_ROOT / "src"
VIDEO_DURATION = 12.0
VIDEO_WIDTH = 320
VIDEO_HEIGHT = 180
SOURCE_CUES = (
    (1.0, 1.75, "ANCHOR A"),
    (5.0, 5.75, "MIDDLE CHECK"),
    (9.0, 9.5, "ANCHOR B"),
)
EXPECTED_CUES = (
    (1.5, 2.344, "ANCHOR A"),
    (6.0, 6.844, "MIDDLE CHECK"),
    (10.5, 11.062, "ANCHOR B"),
)

sys.path.insert(0, str(SOURCE_ROOT))

from captioncut.subtitles import read_srt  # noqa: E402


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def run(command: list[str], *, timeout: int = 180) -> subprocess.CompletedProcess[str]:
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        path for path in (str(SOURCE_ROOT), environment.get("PYTHONPATH")) if path
    )
    result = subprocess.run(
        command,
        check=False,
        capture_output=True,
        text=True,
        timeout=timeout,
        cwd=PROJECT_ROOT,
        env=environment,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"Command failed ({result.returncode}): {' '.join(command)}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def create_sample_video(path: Path) -> None:
    run(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"testsrc2=size={VIDEO_WIDTH}x{VIDEO_HEIGHT}:rate=24:duration={VIDEO_DURATION:g}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:sample_rate=44100:duration={VIDEO_DURATION:g}",
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-crf",
            "30",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            "-movflags",
            "+faststart",
            str(path),
        ]
    )
    require(path.is_file() and path.stat().st_size > 0, "FFmpeg did not create the sample video")


def write_source_subtitles(path: Path) -> None:
    srt = "\n\n".join(
        f"{index}\n{format_srt_time(start)} --> {format_srt_time(end)}\n{text}"
        for index, (start, end, text) in enumerate(SOURCE_CUES, 1)
    )
    path.write_text(srt + "\n", encoding="utf-8")


def format_srt_time(seconds: float) -> str:
    total_milliseconds = round(seconds * 1000)
    hours, remainder = divmod(total_milliseconds, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    whole_seconds, milliseconds = divmod(remainder, 1000)
    return f"{hours:02d}:{minutes:02d}:{whole_seconds:02d},{milliseconds:03d}"


def assert_cues(path: Path, expected: tuple[tuple[float, float, str], ...]) -> None:
    cues = read_srt(path)
    require(len(cues) == len(expected), f"{path} has {len(cues)} cues; expected {len(expected)}")
    for index, (actual, (start, end, text)) in enumerate(
        zip(cues, expected, strict=True), 1
    ):
        require(
            abs(actual.start - start) <= 0.001
            and abs(actual.end - end) <= 0.001
            and actual.text == text,
            f"Cue {index} differs in {path}: expected {(start, end, text)}, "
            f"got {(actual.start, actual.end, actual.text)}",
        )


def probe_video(path: Path, *, expected_duration: float) -> dict[str, object]:
    require(path.is_file() and path.stat().st_size > 0, f"Video artifact is missing: {path}")
    result = run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type,codec_name,width,height:format=duration",
            "-of",
            "json",
            str(path),
        ]
    )
    metadata = json.loads(result.stdout)
    streams = metadata.get("streams", [])
    video_streams = [stream for stream in streams if stream.get("codec_type") == "video"]
    audio_streams = [stream for stream in streams if stream.get("codec_type") == "audio"]
    require(len(video_streams) == 1, f"Expected one video stream in {path}: {metadata}")
    require(len(audio_streams) == 1, f"Expected one audio stream in {path}: {metadata}")
    video_stream = video_streams[0]
    require(
        (video_stream.get("width"), video_stream.get("height"))
        == (VIDEO_WIDTH, VIDEO_HEIGHT),
        f"Unexpected video dimensions in {path}: {video_stream}",
    )
    duration = float(metadata["format"]["duration"])
    require(
        abs(duration - expected_duration) < 0.2,
        f"Unexpected duration in {path}: {duration:.3f}s; expected {expected_duration:.3f}s",
    )
    run(["ffmpeg", "-v", "error", "-xerror", "-i", str(path), "-f", "null", "-"])
    return metadata


def main() -> int:
    for binary in ("ffmpeg", "ffprobe"):
        if shutil.which(binary) is None:
            raise RuntimeError(f"Required executable {binary!r} not found on PATH")

    temporary_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir()).resolve()
    temporary_root.mkdir(parents=True, exist_ok=True)
    work_dir = Path(tempfile.mkdtemp(prefix="captioncut-two-point-sync-", dir=temporary_root))
    source_video = work_dir / "sample.mp4"
    source_subtitles = work_dir / "source.srt"
    corrected_subtitles = work_dir / "corrected.srt"
    preview_video = work_dir / "preview.mp4"
    rendered_video = work_dir / "rendered.mp4"
    rendered_subtitles = work_dir / "rendered.srt"

    create_sample_video(source_video)
    write_source_subtitles(source_subtitles)
    original_video_hash = sha256(source_video)
    original_subtitle_hash = sha256(source_subtitles)

    captioncut = [sys.executable, "-m", "captioncut"]
    alignment_arguments = [
        str(source_subtitles),
        "--source-a",
        "1",
        "--target-a",
        "1.5",
        "--source-b",
        "9",
        "--target-b",
        "10.5",
    ]
    preview = run([*captioncut, "retime", *alignment_arguments])
    expected_preview_lines = (
        "开头（第 1 条）：原时间 1.000–1.750 秒 → 校正后 1.500–2.344 秒",
        "中间（第 2 条）：原时间 5.000–5.750 秒 → 校正后 6.000–6.844 秒",
        "结尾（第 3 条）：原时间 9.000–9.500 秒 → 校正后 10.500–11.062 秒",
    )
    for expected_line in expected_preview_lines:
        require(expected_line in preview.stdout, f"CLI preview omitted timing change: {expected_line}")
    require("仅预览，未写入文件" in preview.stdout, "CLI preview unexpectedly wrote a subtitle file")
    require(not corrected_subtitles.exists(), "Preview-only CLI call created an output file")

    run([*captioncut, "retime", *alignment_arguments, "--output", str(corrected_subtitles)])
    assert_cues(corrected_subtitles, EXPECTED_CUES)

    run(
        [
            *captioncut,
            "preview",
            str(source_video),
            "--subtitles",
            str(corrected_subtitles),
            "--start",
            "0",
            "--duration",
            f"{VIDEO_DURATION:g}",
            "--font-size",
            "24",
            "--position-y",
            "90",
            "--output",
            str(preview_video),
        ]
    )
    probe_video(preview_video, expected_duration=VIDEO_DURATION)

    run(
        [
            *captioncut,
            "render",
            str(source_video),
            "--subtitles",
            str(corrected_subtitles),
            "--output",
            str(rendered_video),
            "--subtitle-output",
            str(rendered_subtitles),
            "--font-size",
            "24",
            "--position",
            "bottom",
        ]
    )
    rendered_metadata = probe_video(rendered_video, expected_duration=VIDEO_DURATION)
    assert_cues(rendered_subtitles, EXPECTED_CUES)

    require(sha256(source_video) == original_video_hash, "The source video was modified")
    require(
        sha256(source_subtitles) == original_subtitle_hash,
        "The source subtitle file was modified",
    )

    print("双点字幕校时冒烟通过：预览开头、中间、结尾均正确，正文对应关系不变。")
    print("原视频与原字幕哈希未变化；FFmpeg 视频预览和正式 render 导出均可完整解码。")
    print(f"CLI 时间预览：\n{preview.stdout.strip()}")
    print(
        f"产物目录：{work_dir}\n"
        f"短片：{source_video}\n"
        f"校正字幕：{corrected_subtitles}\n"
        f"预览视频：{preview_video}\n"
        f"成片：{rendered_video}\n"
        f"ffprobe：{VIDEO_WIDTH}×{VIDEO_HEIGHT}，{float(rendered_metadata['format']['duration']):.3f} 秒，含音轨"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
