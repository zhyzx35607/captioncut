#!/usr/bin/env python3
"""校验双锚点网页导出的字幕可用于正式视频渲染。"""

from __future__ import annotations

import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOT = PROJECT_ROOT / "src"
BASE_SMOKE = PROJECT_ROOT / "scripts" / "smoke_subtitle_two_anchor_sync.py"
VIDEO_DURATION = 15.0
FRAME_WIDTH = 160
FRAME_HEIGHT = 90
EVIDENCE: Path | None = None
COMMANDS: list[dict[str, Any]] = []


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def evidence_directory() -> Path:
    configured = os.environ.get("CAPTIONCUT_VERIFY_DIR")
    directory = (
        Path(configured).expanduser()
        if configured
        else Path(tempfile.mkdtemp(prefix="captioncut-two-anchor-render-evidence-"))
    )
    directory.mkdir(parents=True, exist_ok=True)
    return directory.resolve()


def make_environment() -> dict[str, str]:
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        path for path in (str(SOURCE_ROOT), environment.get("PYTHONPATH")) if path
    )
    return environment


def write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def save_commands() -> None:
    if EVIDENCE is not None:
        write_json(EVIDENCE / "video-render-command-log.json", COMMANDS)


def run(command: list[str], *, timeout: int = 300) -> subprocess.CompletedProcess[str]:
    try:
        result = subprocess.run(
            command,
            cwd=PROJECT_ROOT,
            env=make_environment(),
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as error:
        COMMANDS.append(
            {
                "command": command,
                "cwd": str(PROJECT_ROOT),
                "returncode": None,
                "timed_out_after_seconds": timeout,
                "stdout": str(error.stdout or ""),
                "stderr": str(error.stderr or ""),
            }
        )
        save_commands()
        raise
    COMMANDS.append(
        {
            "command": command,
            "cwd": str(PROJECT_ROOT),
            "returncode": result.returncode,
            "stdout": result.stdout.strip(),
            "stderr": result.stderr.strip(),
        }
    )
    save_commands()
    require(
        result.returncode == 0,
        f"命令执行失败（退出码 {result.returncode}）：{shlex.join(command)}\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}",
    )
    return result


def check_rendered_video(path: Path) -> dict[str, Any]:
    metadata = json.loads(
        run(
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
        ).stdout
    )
    streams = metadata.get("streams", [])
    video_streams = [stream for stream in streams if stream.get("codec_type") == "video"]
    audio_streams = [stream for stream in streams if stream.get("codec_type") == "audio"]
    require(len(video_streams) == 1, f"成片视频流数量异常：{metadata}")
    require(len(audio_streams) == 1, f"成片音频流数量异常：{metadata}")
    require(
        video_streams[0].get("width") == FRAME_WIDTH
        and video_streams[0].get("height") == FRAME_HEIGHT,
        f"成片尺寸异常：{metadata}",
    )
    duration = float(metadata["format"]["duration"])
    require(abs(duration - VIDEO_DURATION) < 0.1, f"成片时长异常：{metadata}")

    decode = run(["ffmpeg", "-v", "error", "-i", str(path), "-f", "null", "-"])
    require(not decode.stderr.strip(), f"FFmpeg 完整解码时报告错误：{decode.stderr}")
    return {"metadata": metadata, "full_decode_returncode": decode.returncode}


def main() -> int:
    global EVIDENCE
    EVIDENCE = evidence_directory()
    save_commands()
    for binary in ("ffmpeg", "ffprobe"):
        require(shutil.which(binary) is not None, f"找不到 {binary}，请安装 FFmpeg 并确保它在 PATH 中")

    environment = make_environment()
    environment["CAPTIONCUT_VERIFY_DIR"] = str(EVIDENCE)
    base_command = [sys.executable, str(BASE_SMOKE)]
    base_result = subprocess.run(
        base_command,
        cwd=PROJECT_ROOT,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=900,
    )
    COMMANDS.append(
        {
            "command": base_command,
            "cwd": str(PROJECT_ROOT),
            "returncode": base_result.returncode,
            "stdout": base_result.stdout.strip(),
            "stderr": base_result.stderr.strip(),
        }
    )
    save_commands()
    require(
        base_result.returncode == 0,
        "双锚点校正基础冒烟失败：\n"
        f"stdout:\n{base_result.stdout}\nstderr:\n{base_result.stderr}",
    )

    video = EVIDENCE / "source.mp4"
    original_srt = EVIDENCE / "source.srt"
    calibrated_srt = EVIDENCE / "web-retimed.srt"
    for path in (video, original_srt, calibrated_srt):
        require(path.is_file(), f"基础冒烟未生成所需证据文件：{path}")
    input_hashes = {
        "video": sha256(video),
        "source_srt": sha256(original_srt),
        "calibrated_srt": sha256(calibrated_srt),
    }

    output = EVIDENCE / "two-anchor-render.mp4"
    run(
        [
            sys.executable,
            "-m",
            "captioncut",
            "render",
            str(video),
            "--subtitles",
            str(calibrated_srt),
            "--output",
            str(output),
        ],
        timeout=600,
    )
    require(output.is_file() and output.stat().st_size > 0, f"CLI 未生成成片：{output}")
    rendered_metadata = check_rendered_video(output)

    input_hashes_after = {
        "video": sha256(video),
        "source_srt": sha256(original_srt),
        "calibrated_srt": sha256(calibrated_srt),
    }
    require(input_hashes_after == input_hashes, "视频渲染流程修改了输入视频或字幕文件")

    report = {
        "status": "passed",
        "execution_command": f"CAPTIONCUT_VERIFY_DIR={shlex.quote(str(EVIDENCE))} "
        f"{shlex.join([sys.executable, *sys.argv])}",
        "cwd": str(PROJECT_ROOT),
        "base_smoke": {
            "script": str(BASE_SMOKE),
            "returncode": base_result.returncode,
            "stdout": base_result.stdout.strip(),
            "stderr": base_result.stderr.strip(),
        },
        "render": {
            "command": [
                sys.executable,
                "-m",
                "captioncut",
                "render",
                str(video),
                "--subtitles",
                str(calibrated_srt),
                "--output",
                str(output),
            ],
            "video": str(video),
            "calibrated_srt": str(calibrated_srt),
            "input_sha256": input_hashes,
            "inputs_unchanged": True,
            "output": str(output),
            "output_sha256": sha256(output),
            **rendered_metadata,
        },
    }
    write_json(EVIDENCE / "two-anchor-render-sync.json", report)
    save_commands()
    print("双锚点字幕同步视频渲染冒烟通过：CLI 成片通过 ffprobe 与完整解码。")
    print(f"验证证据目录：{EVIDENCE}")
    print(f"验收摘要：{EVIDENCE / 'two-anchor-render-sync.json'}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        if EVIDENCE is not None:
            write_json(
                EVIDENCE / "two-anchor-render-failure.json",
                {"status": "failed", "error": str(error), "commands": COMMANDS},
            )
            print(f"失败证据目录：{EVIDENCE}", file=sys.stderr)
        print(f"错误：{error}", file=sys.stderr)
        raise SystemExit(1) from error
