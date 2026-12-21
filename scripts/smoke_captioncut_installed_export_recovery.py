#!/usr/bin/env python3
"""验证普通 wheel 安装后的正式 CLI 可真实烧录并导出字幕视频。"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import venv
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
FRAME_WIDTH = 320
FRAME_HEIGHT = 180
EXPECTED_DURATION = 4.0


def run(
    command: list[str | Path],
    *,
    cwd: Path,
    environment: dict[str, str],
) -> subprocess.CompletedProcess[str]:
    rendered_command = [str(part) for part in command]
    result = subprocess.run(
        rendered_command,
        check=False,
        capture_output=True,
        text=True,
        timeout=180,
        cwd=cwd,
        env=environment,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"命令执行失败（退出码 {result.returncode}）：{' '.join(rendered_command)}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def executable_path(venv_root: Path, name: str) -> Path:
    if os.name == "nt":
        return venv_root / "Scripts" / f"{name}.exe"
    return venv_root / "bin" / name


def frame_bright_pixel_count(video: Path, timestamp: float, *, cwd: Path, environment: dict[str, str]) -> int:
    command = [
        "ffmpeg",
        "-v",
        "error",
        "-ss",
        f"{timestamp:.3f}",
        "-i",
        str(video),
        "-frames:v",
        "1",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-",
    ]
    result = subprocess.run(
        command,
        check=False,
        capture_output=True,
        timeout=180,
        cwd=cwd,
        env=environment,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"无法抽取 {timestamp:.3f} 秒的视频帧："
            f"{result.stderr.decode(errors='replace')}"
        )
    expected_bytes = FRAME_WIDTH * FRAME_HEIGHT * 3
    require(len(result.stdout) == expected_bytes, "抽取的视频帧大小无效")
    frame = result.stdout
    return sum(
        red > 180 and green > 180 and blue > 180
        for red, green, blue in zip(
            frame[0::3], frame[1::3], frame[2::3], strict=True
        )
    )


def probe_export(video: Path, *, cwd: Path, environment: dict[str, str]) -> float:
    result = run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type,codec_name,width,height:format=duration",
            "-of",
            "json",
            video,
        ],
        cwd=cwd,
        environment=environment,
    )
    metadata = json.loads(result.stdout)
    streams = metadata.get("streams", [])
    videos = [stream for stream in streams if stream.get("codec_type") == "video"]
    subtitles = [stream for stream in streams if stream.get("codec_type") == "subtitle"]
    require(len(videos) == 1, f"导出文件应包含一个视频流：{metadata}")
    require(not subtitles, f"字幕应按现有方式烧录进画面，而非作为软字幕流：{metadata}")
    require(videos[0].get("width") == FRAME_WIDTH, f"导出宽度错误：{metadata}")
    require(videos[0].get("height") == FRAME_HEIGHT, f"导出高度错误：{metadata}")
    duration = float(metadata["format"]["duration"])
    require(
        abs(duration - EXPECTED_DURATION) < 0.2,
        f"导出时长错误：{duration:.3f} 秒，预期 {EXPECTED_DURATION:.3f} 秒",
    )
    run(
        ["ffmpeg", "-v", "error", "-xerror", "-i", video, "-f", "null", "-"],
        cwd=cwd,
        environment=environment,
    )
    return duration


def main() -> int:
    for binary in ("uv", "ffmpeg", "ffprobe"):
        if shutil.which(binary) is None:
            raise RuntimeError(f"找不到 {binary}，请安装并确保它在 PATH 中。")

    configured_tmp = os.environ.get("TMPDIR")
    if not configured_tmp:
        raise RuntimeError("请先设置 TMPDIR，所有 wheel、虚拟环境和样片都将放入该目录。")
    temp_root = Path(configured_tmp).expanduser().resolve()
    temp_root.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(
        prefix="captioncut-installed-export-", dir=temp_root
    ) as temporary:
        work_dir = Path(temporary)
        wheel_dir = work_dir / "wheel"
        wheel_dir.mkdir()
        venv_root = work_dir / "venv"
        run_dir = work_dir / "run-from-outside-source"
        run_dir.mkdir()

        environment = os.environ.copy()
        environment.pop("PYTHONPATH", None)
        environment.pop("PYTHONHOME", None)
        environment["TMPDIR"] = str(work_dir)
        configured_uv_cache = Path(
            environment.get("UV_CACHE_DIR", work_dir / "uv-cache")
        ).expanduser().resolve()
        if not configured_uv_cache.is_relative_to(temp_root):
            configured_uv_cache = work_dir / "uv-cache"
        environment["UV_CACHE_DIR"] = str(configured_uv_cache)
        environment["PIP_CACHE_DIR"] = str(work_dir / "pip-cache")
        environment["PYTHONNOUSERSITE"] = "1"

        build = run(
            ["uv", "build", "--wheel", "--out-dir", wheel_dir],
            cwd=PROJECT_ROOT,
            environment=environment,
        )
        wheels = list(wheel_dir.glob("captioncut-*.whl"))
        require(len(wheels) == 1, f"应构建一个 CaptionCut wheel，实际为：{wheels}")
        print(build.stdout.strip())

        venv.EnvBuilder(with_pip=True).create(venv_root)
        python = executable_path(venv_root, "python")
        cli = executable_path(venv_root, "captioncut")
        run(
            [
                python,
                "-m",
                "pip",
                "install",
                "--no-index",
                "--no-deps",
                "--disable-pip-version-check",
                wheels[0],
            ],
            cwd=run_dir,
            environment=environment,
        )

        module_result = run(
            [python, "-c", "import captioncut; print(captioncut.__file__)"],
            cwd=run_dir,
            environment=environment,
        )
        module_path = Path(module_result.stdout.strip()).resolve()
        require(
            module_path.is_relative_to(venv_root.resolve())
            and not module_path.is_relative_to(PROJECT_ROOT),
            f"CaptionCut 未从临时安装环境加载：{module_path}",
        )

        source = run_dir / "source.mp4"
        subtitles = run_dir / "captions.srt"
        rendered = run_dir / "installed-burned.mp4"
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
                f"color=c=0x263746:s={FRAME_WIDTH}x{FRAME_HEIGHT}:r=24:d={EXPECTED_DURATION:g}",
                "-an",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-movflags",
                "+faststart",
                source,
            ],
            cwd=run_dir,
            environment=environment,
        )
        subtitles.write_text(
            "1\n00:00:00,500 --> 00:00:03,500\n安装版字幕烧录验证\n",
            encoding="utf-8",
        )

        burn = run(
            [
                cli,
                "burn",
                source,
                "--subtitles",
                subtitles,
                "--style-preset",
                "classic",
                "--position-x",
                "50",
                "--position-y",
                "50",
                "--output",
                rendered,
            ],
            cwd=run_dir,
            environment=environment,
        )
        print(f"正式 CLI：{cli} burn {source} --subtitles {subtitles} --output {rendered}")
        print(burn.stdout.strip())

        duration = probe_export(rendered, cwd=run_dir, environment=environment)
        source_bright_pixels = frame_bright_pixel_count(
            source, 2.0, cwd=run_dir, environment=environment
        )
        active_bright_pixels = frame_bright_pixel_count(
            rendered, 2.0, cwd=run_dir, environment=environment
        )
        inactive_bright_pixels = frame_bright_pixel_count(
            rendered, 3.8, cwd=run_dir, environment=environment
        )
        require(source_bright_pixels < 10, "合成源视频意外包含亮色画面")
        require(active_bright_pixels > 20, "字幕有效时段的导出帧中未检测到烧录字幕")
        require(inactive_bright_pixels < 10, "字幕结束后的导出帧仍检测到字幕亮点")

        print(
            "安装版导出验收通过：ffprobe 检出 1 个 320×180 视频流、"
            f"时长 {duration:.3f} 秒、无软字幕流；完整解码通过，"
            f"字幕有效帧亮点 {active_bright_pixels} 个，结束后 {inactive_bright_pixels} 个。"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
