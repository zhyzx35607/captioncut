#!/usr/bin/env python3
"""用真实 FFmpeg CLI 验证字幕预览与成片导出。"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import tempfile
from pathlib import Path


def run(
    command: list[str], *, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        command,
        check=False,
        capture_output=True,
        text=True,
        env=env,
        timeout=120,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"命令执行失败（退出码 {result.returncode}）：{' '.join(command)}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result


def find_captioncut() -> str:
    executable = shutil.which("captioncut")
    if executable is None:
        raise RuntimeError(
            "找不到已安装的 captioncut 命令；请先运行 `uv sync --locked --group dev`。"
        )
    return executable


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def probe_video(path: Path, *, expected_duration: float) -> None:
    result = run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type,width,height:format=duration",
            "-of",
            "json",
            str(path),
        ]
    )
    metadata = json.loads(result.stdout)
    video_streams = [
        stream for stream in metadata.get("streams", []) if stream.get("codec_type") == "video"
    ]
    require(len(video_streams) == 1, f"{path} 应包含一个视频流：{metadata}")
    require(video_streams[0].get("width", 0) > 0, f"{path} 视频宽度无效：{metadata}")
    require(video_streams[0].get("height", 0) > 0, f"{path} 视频高度无效：{metadata}")
    duration = float(metadata["format"]["duration"])
    require(
        abs(duration - expected_duration) < 0.2,
        f"{path} 时长错误：{duration:.3f} 秒，预期 {expected_duration:.3f} 秒",
    )
    run(["ffmpeg", "-v", "error", "-i", str(path), "-f", "null", "-"])


def main() -> int:
    for binary in ("ffmpeg", "ffprobe"):
        if shutil.which(binary) is None:
            raise RuntimeError(f"找不到 {binary}，请先安装 FFmpeg 并确保它在 PATH 中。")

    captioncut = find_captioncut()
    help_result = run([captioncut, "--help"])
    require(
        "preview" in help_result.stdout and "render" in help_result.stdout,
        "captioncut --help 未列出 preview 和 render 命令",
    )

    with tempfile.TemporaryDirectory(prefix="captioncut-subtitle-burn-") as temporary:
        work_dir = Path(temporary)
        source = work_dir / "source.mp4"
        subtitles = work_dir / "captions.srt"
        preview = work_dir / "preview.mp4"
        rendered = work_dir / "rendered.mp4"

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
                "color=c=0x263746:s=320x240:r=24:d=4",
                "-an",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-movflags",
                "+faststart",
                str(source),
            ]
        )
        subtitles.write_text(
            "1\n00:00:00,000 --> 00:00:04,000\n字幕预览与成片冒烟测试\n",
            encoding="utf-8",
        )
        original_hash = sha256(source)

        shared_options = [
            "-s",
            str(subtitles),
            "--font-size",
            "32",
            "--color",
            "#FFD54F",
            "--position-x",
            "50",
            "--position-y",
            "78",
        ]
        preview_result = run(
            [
                captioncut,
                "preview",
                str(source),
                *shared_options,
                "-o",
                str(preview),
                "--start",
                "0.5",
                "--duration",
                "1.5",
            ]
        )
        require(
            f"预览视频已导出：{preview}" in preview_result.stdout,
            f"预览命令未确认导出：{preview_result.stdout}",
        )
        probe_video(preview, expected_duration=1.5)

        render_result = run(
            [
                captioncut,
                "render",
                str(source),
                *shared_options,
                "-o",
                str(rendered),
                "--start",
                "0.5",
                "--end",
                "2.5",
            ]
        )
        require(
            f"视频已导出：{rendered}" in render_result.stdout,
            f"烧录命令未确认导出：{render_result.stdout}",
        )
        probe_video(rendered, expected_duration=2.0)

        missing_subtitles = work_dir / "missing.srt"
        failure = subprocess.run(
            [
                captioncut,
                "preview",
                str(source),
                "-s",
                str(missing_subtitles),
                "-o",
                str(work_dir / "failure.mp4"),
                "--start",
                "0",
                "--duration",
                "1",
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=120,
        )
        require(failure.returncode != 0, "缺少字幕文件时 CLI 应返回失败")
        require("错误：" in failure.stderr, f"缺少错误提示：{failure.stderr}")
        require(
            str(missing_subtitles) in failure.stderr,
            f"错误信息未包含缺失字幕路径：{failure.stderr}",
        )

        require(sha256(source) == original_hash, "预览或成片导出修改了输入视频")

    print("字幕预览与成片 CLI 冒烟通过：两种视频均可解码，输入视频未改变，失败信息符合预期。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
