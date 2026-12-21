from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[1]
EXPECTED_SRT = (
    "1\n00:00:00,000 --> 00:00:01,600\n海岸线上的灯火渐次亮起。\n\n"
    "2\n00:00:01,700 --> 00:00:03,800\n远方的列车穿过静默的山谷。\n\n"
    "3\n00:00:03,800 --> 00:00:04,000\n晨光沿着窗沿慢慢移动。\n"
)
INPUT_SRT = (
    "1\n00:00:00,500 --> 00:00:02,400\n海岸线上的灯火渐次亮起。\n\n"
    "2\n00:00:02,500 --> 00:00:04,600\n远方的列车穿过静默的山谷。\n\n"
    "3\n00:00:04,600 --> 00:00:05,800\n晨光沿着窗沿慢慢移动。\n"
)


class SmokeFailure(RuntimeError):
    pass


class Evidence:
    def __init__(self, work_dir: Path) -> None:
        self.work_dir = work_dir
        self.logs_dir = work_dir / "logs"
        self.logs_dir.mkdir()
        self.commands: list[dict[str, Any]] = []
        self.checks: list[dict[str, Any]] = []
        self.report_path = work_dir / "report.json"
        self.status = "running"
        self.failure: str | None = None
        self.write_report()

    def write_report(self) -> None:
        report = {
            "status": self.status,
            "project_root": str(PROJECT_ROOT),
            "evidence_directory": str(self.work_dir),
            "created_at_utc": datetime.now(timezone.utc).isoformat(),
            "commands": self.commands,
            "checks": self.checks,
            "failure": self.failure,
            "artifacts": sorted(
                str(path.relative_to(self.work_dir))
                for path in self.work_dir.rglob("*")
                if path.is_file() and path != self.report_path
            ),
        }
        self.report_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

    def run(
        self,
        name: str,
        command: list[str],
        cwd: Path,
        env: dict[str, str],
        timeout: int = 900,
    ) -> subprocess.CompletedProcess[str]:
        index = len(self.commands) + 1
        stdout_path = self.logs_dir / f"{index:02d}-{name}.stdout.log"
        stderr_path = self.logs_dir / f"{index:02d}-{name}.stderr.log"
        record: dict[str, Any] = {
            "name": name,
            "command": command,
            "cwd": str(cwd),
            "started_at_utc": datetime.now(timezone.utc).isoformat(),
            "stdout_log": str(stdout_path.relative_to(self.work_dir)),
            "stderr_log": str(stderr_path.relative_to(self.work_dir)),
        }
        try:
            result = subprocess.run(
                command,
                cwd=cwd,
                env=env,
                check=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
            )
            stdout_path.write_text(result.stdout, encoding="utf-8")
            stderr_path.write_text(result.stderr, encoding="utf-8")
            record.update(
                {
                    "returncode": result.returncode,
                    "finished_at_utc": datetime.now(timezone.utc).isoformat(),
                }
            )
            self.commands.append(record)
            self.write_report()
            return result
        except (OSError, subprocess.TimeoutExpired) as error:
            stdout = error.stdout or ""
            stderr = error.stderr or ""
            if isinstance(stdout, bytes):
                stdout = stdout.decode("utf-8", errors="replace")
            if isinstance(stderr, bytes):
                stderr = stderr.decode("utf-8", errors="replace")
            stdout_path.write_text(stdout, encoding="utf-8")
            stderr_path.write_text(stderr, encoding="utf-8")
            record.update(
                {
                    "returncode": None,
                    "finished_at_utc": datetime.now(timezone.utc).isoformat(),
                    "launch_error": str(error),
                }
            )
            self.commands.append(record)
            self.write_report()
            raise SmokeFailure(f"命令 {name} 无法完成：{error}") from error

    def require_success(self, name: str, result: subprocess.CompletedProcess[str]) -> None:
        if result.returncode != 0:
            raise SmokeFailure(
                f"{name} 失败，退出码 {result.returncode}；详见 {self.report_path}"
            )

    def check(self, name: str, passed: bool, details: Any) -> None:
        self.checks.append({"name": name, "passed": passed, "details": details})
        self.write_report()
        if not passed:
            raise SmokeFailure(f"{name} 未通过：{details}")


def main() -> int:
    temporary_root_value = os.environ.get("TMPDIR")
    if not temporary_root_value:
        print("请先将 TMPDIR 设置为仓库外的临时目录。", file=sys.stderr)
        return 1

    temporary_root = Path(temporary_root_value).expanduser().resolve()
    try:
        temporary_root.relative_to(PROJECT_ROOT)
    except ValueError:
        pass
    else:
        print(f"TMPDIR 不得位于源码仓库内：{temporary_root}", file=sys.stderr)
        return 1

    temporary_root.mkdir(parents=True, exist_ok=True)
    work_dir = Path(
        tempfile.mkdtemp(prefix="captioncut-install-export-", dir=temporary_root)
    ).resolve()

    evidence = Evidence(work_dir)
    environment = os.environ.copy()
    for key in ("PYTHONPATH", "PYTHONHOME", "UV_PROJECT_ENVIRONMENT"):
        environment.pop(key, None)
    environment["PYTHONNOUSERSITE"] = "1"
    environment["UV_CACHE_DIR"] = str(temporary_root / "captioncut-uv-cache")
    environment.setdefault("UV_HTTP_TIMEOUT", "300")
    environment.setdefault("UV_LOCK_TIMEOUT", "600")

    try:
        uv = shutil.which("uv")
        ffmpeg = shutil.which("ffmpeg")
        ffprobe = shutil.which("ffprobe")
        evidence.check(
            "运行依赖可用",
            bool(uv and ffmpeg and ffprobe),
            {"uv": uv, "ffmpeg": ffmpeg, "ffprobe": ffprobe},
        )
        if not uv or not ffmpeg or not ffprobe:
            raise SmokeFailure("需要 uv、ffmpeg 和 ffprobe 均位于 PATH 中。")

        wheels_dir = work_dir / "wheels"
        wheels_dir.mkdir()
        build = evidence.run(
            "build-wheel",
            [uv, "build", "--project", str(PROJECT_ROOT), "--wheel", "--out-dir", str(wheels_dir)],
            work_dir,
            environment,
        )
        evidence.require_success("构建 wheel", build)
        wheels = sorted(wheels_dir.glob("captioncut-*.whl"))
        evidence.check("唯一分发 wheel", len(wheels) == 1, [str(path) for path in wheels])

        venv_dir = work_dir / "venv"
        venv = evidence.run(
            "create-venv",
            [uv, "venv", "--python", sys.executable, str(venv_dir)],
            work_dir,
            environment,
        )
        evidence.require_success("创建干净虚拟环境", venv)
        python = venv_dir / "bin" / "python"
        cli = venv_dir / "bin" / "captioncut"
        install = evidence.run(
            "install-wheel",
            [uv, "pip", "install", "--python", str(python), str(wheels[0])],
            work_dir,
            environment,
        )
        evidence.require_success("安装分发 wheel", install)

        package_check = evidence.run(
            "verify-installed-package",
            [
                str(python),
                "-c",
                "import captioncut, pathlib; print(pathlib.Path(captioncut.__file__).resolve())",
            ],
            work_dir,
            environment,
        )
        evidence.require_success("加载已安装包", package_check)
        package_path = Path(package_check.stdout.strip()).resolve()
        evidence.check(
            "包来自隔离虚拟环境",
            package_path.is_relative_to(venv_dir.resolve()),
            str(package_path),
        )

        help_result = evidence.run(
            "cli-help",
            [str(cli), "render", "--help"],
            work_dir,
            environment,
        )
        evidence.require_success("正式 CLI 帮助", help_result)
        evidence.check(
            "CLI 帮助含渲染入口",
            "--subtitles" in help_result.stdout and "--output" in help_result.stdout,
            help_result.stdout,
        )

        input_video = work_dir / "input.mp4"
        generate = evidence.run(
            "generate-sample",
            [
                sys.executable,
                str(PROJECT_ROOT / "examples/audio_export/generate_sample.py"),
                "--output",
                str(input_video),
            ],
            work_dir,
            environment,
        )
        evidence.require_success("生成 FFmpeg 样片", generate)
        evidence.check("样片已生成", input_video.is_file() and input_video.stat().st_size > 0, str(input_video))

        input_srt = work_dir / "input.srt"
        input_srt.write_text(INPUT_SRT, encoding="utf-8")
        output_video = work_dir / "output.mp4"
        output_srt = work_dir / "output.srt"
        render = evidence.run(
            "captioncut-render",
            [
                str(cli),
                "render",
                str(input_video),
                "--subtitles",
                str(input_srt),
                "--output",
                str(output_video),
                "--srt-output",
                str(output_srt),
                "--start",
                "1",
                "--end",
                "5",
                "--offset",
                "0.2",
                "--font-size",
                "36",
                "--position",
                "bottom",
            ],
            work_dir,
            environment,
        )
        evidence.require_success("正式 CLI 视频渲染", render)

        actual_srt = output_srt.read_text(encoding="utf-8") if output_srt.is_file() else ""
        evidence.check(
            "SRT 正文与时间轴",
            actual_srt == EXPECTED_SRT,
            {"expected": EXPECTED_SRT, "actual": actual_srt},
        )
        evidence.check(
            "视频导出文件已生成",
            output_video.is_file() and output_video.stat().st_size > 0,
            {"path": str(output_video), "size": output_video.stat().st_size if output_video.exists() else 0},
        )

        probe = evidence.run(
            "ffprobe-export",
            [
                ffprobe,
                "-v",
                "error",
                "-show_entries",
                "stream=codec_type,codec_name,width,height",
                "-show_entries",
                "format=duration",
                "-of",
                "json",
                str(output_video),
            ],
            work_dir,
            environment,
        )
        evidence.require_success("ffprobe 读取导出文件", probe)
        metadata = json.loads(probe.stdout)
        streams = metadata.get("streams", [])
        video_streams = [stream for stream in streams if stream.get("codec_type") == "video"]
        audio_streams = [stream for stream in streams if stream.get("codec_type") == "audio"]
        duration = float(metadata["format"]["duration"])
        media_ok = (
            len(video_streams) == 1
            and len(audio_streams) == 1
            and (video_streams[0].get("width"), video_streams[0].get("height")) == (640, 360)
            and audio_streams[0].get("codec_name") == "aac"
            and abs(duration - 4) < 0.2
        )
        evidence.check("导出媒体流和时长", media_ok, metadata)

        decode = evidence.run(
            "decode-export",
            [ffmpeg, "-v", "error", "-i", str(output_video), "-f", "null", "-"],
            work_dir,
            environment,
        )
        evidence.require_success("完整解码导出视频", decode)
        evidence.check("导出视频完整解码", True, "FFmpeg 已完整读取全部媒体流。")
        evidence.status = "passed"
        evidence.write_report()
        print(f"隔离 wheel 安装与正式 CLI 视频导出通过；完整证据保留于 {work_dir}")
        print(f"证据报告：{evidence.report_path}")
        return 0
    except (OSError, SmokeFailure, json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
        evidence.status = "failed"
        evidence.failure = str(error)
        evidence.write_report()
        print(f"安装与导出冒烟失败：{error}", file=sys.stderr)
        print(f"完整证据保留于 {work_dir}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
