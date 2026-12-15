#!/usr/bin/env python3
"""用真实 FFmpeg 与 CaptionCut CLI 验证双语字幕对齐、预览和导出。"""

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

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOT = PROJECT_ROOT / "src"
sys.path.insert(0, str(SOURCE_ROOT))

FRAME_WIDTH = 320
FRAME_HEIGHT = 180
VIDEO_DURATION = 4.0


def run(
    command: list[str], *, expected_returncode: int = 0
) -> subprocess.CompletedProcess[str]:
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        path for path in (str(SOURCE_ROOT), environment.get("PYTHONPATH")) if path
    )
    result = subprocess.run(
        command,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        cwd=PROJECT_ROOT,
        env=environment,
    )
    if result.returncode != expected_returncode:
        raise RuntimeError(
            f"命令退出码错误（实际 {result.returncode}，预期 {expected_returncode}）："
            f"{shlex.join(command)}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result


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
    require(path.is_file() and path.stat().st_size > 0, f"未生成有效视频文件：{path}")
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
        stream
        for stream in metadata.get("streams", [])
        if stream.get("codec_type") == "video"
    ]
    require(len(video_streams) == 1, f"{path} 应包含一个视频流：{metadata}")
    require(
        video_streams[0].get("width") == FRAME_WIDTH, f"{path} 宽度错误：{metadata}"
    )
    require(
        video_streams[0].get("height") == FRAME_HEIGHT, f"{path} 高度错误：{metadata}"
    )
    duration = float(metadata["format"]["duration"])
    require(
        abs(duration - expected_duration) < 0.2,
        f"{path} 时长错误：{duration:.3f} 秒，预期 {expected_duration:.3f} 秒",
    )
    run(["ffmpeg", "-v", "error", "-xerror", "-i", str(path), "-f", "null", "-"])


def bright_pixel_count(video: Path, timestamp: float) -> int:
    result = subprocess.run(
        [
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
        ],
        check=False,
        capture_output=True,
        timeout=120,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"无法读取 {video} 的 {timestamp:.3f} 秒视频帧："
            f"{result.stderr.decode(errors='replace')}"
        )
    expected_bytes = FRAME_WIDTH * FRAME_HEIGHT * 3
    require(
        len(result.stdout) == expected_bytes,
        f"视频帧大小无效：{len(result.stdout)} 字节",
    )
    return sum(
        red > 170 and green > 170 and blue > 170
        for red, green, blue in zip(
            result.stdout[0::3], result.stdout[1::3], result.stdout[2::3], strict=True
        )
    )


def main() -> int:
    from captioncut.subtitles import SubtitleCue, read_srt

    for binary in ("ffmpeg", "ffprobe"):
        if shutil.which(binary) is None:
            raise RuntimeError(f"找不到 {binary}，请先安装 FFmpeg 并确保它在 PATH 中。")

    captioncut = [sys.executable, "-m", "captioncut"]
    expected_merged = [
        SubtitleCue(1.0, 2.0, "你好，世界\n这是多行字幕\nHello, world"),
        SubtitleCue(
            2.05,
            3.05,
            "再见\n测试完成\nThis subtitle spans\nboth primary cues",
        ),
    ]

    with tempfile.TemporaryDirectory(
        prefix="captioncut-bilingual-subtitle-"
    ) as temporary:
        work_dir = Path(temporary)
        source = work_dir / "source.mp4"
        primary = work_dir / "主字幕.srt"
        secondary = work_dir / "第二语言.srt"
        corrected_secondary = work_dir / "第二语言_时间轴修正.srt"
        merged = work_dir / "双语字幕.srt"
        preview = work_dir / "双语预览.mp4"
        rendered = work_dir / "双语成片.mp4"
        rendered_srt = work_dir / "成片双语字幕.srt"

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
                f"color=c=0x263746:s={FRAME_WIDTH}x{FRAME_HEIGHT}:r=24:d={VIDEO_DURATION:g}",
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
        primary.write_text(
            "1\n00:00:01,000 --> 00:00:02,000\n你好，世界\n这是多行字幕\n\n"
            "2\n00:00:02,050 --> 00:00:03,050\n再见\n测试完成\n",
            encoding="utf-8",
        )
        secondary.write_text(
            "1\n00:00:01,000 --> 00:00:02,000\nHello, world\n\n"
            "2\n00:00:02,100 --> 00:00:03,050\n"
            "This subtitle spans\nboth primary cues\n",
            encoding="utf-8",
        )
        original_hashes = {path: sha256(path) for path in (source, primary, secondary)}

        alignment_command = [
            *captioncut,
            "bilingual-align",
            str(primary),
            "--secondary-subtitles",
            str(secondary),
        ]
        alignment = run(alignment_command)
        require(
            "已匹配" in alignment.stdout, f"自动对齐未报告任何匹配：{alignment.stdout}"
        )
        require(
            "主字幕 1: 你好，世界 / 这是多行字幕 | 第二语言 1: Hello, world"
            in alignment.stdout,
            f"自动对齐未并排报告第一条双语字幕：{alignment.stdout}",
        )
        require(
            "主字幕 2: 再见 / 测试完成 | 第二语言 2: This subtitle spans / both primary cues"
            in alignment.stdout,
            f"自动对齐未并排报告第二条双语字幕：{alignment.stdout}",
        )
        require(
            "时间对齐冲突：主字幕第 2 条与第二语言第 2 条时间不一致"
            "（第二语言起点差 +0.050 秒，终点差 +0.000 秒）。"
            in alignment.stdout,
            f"自动对齐未报告具体的起止时间差：{alignment.stdout}",
        )
        require(
            alignment.stdout.count("时间对齐冲突：") == 1,
            f"真实 SRT 样例应恰好报告一处时间轴冲突：{alignment.stdout}",
        )

        rejected = run(
            [*alignment_command, "--srt-output", str(merged)],
            expected_returncode=1,
        )
        require(
            "已取消合并字幕导出" in rejected.stderr,
            f"时间冲突未导致明确的导出拒绝：{rejected.stderr}",
        )
        require(not merged.exists(), "存在时间冲突时仍生成了合并字幕文件")

        merged.write_text("冲突时必须保留原有输出文件。\n", encoding="utf-8")
        existing_output_hash = sha256(merged)
        run(
            [*alignment_command, "--srt-output", str(merged)],
            expected_returncode=1,
        )
        require(
            sha256(merged) == existing_output_hash,
            "存在时间冲突时覆盖了原有合并字幕文件",
        )

        corrected_secondary.write_text(
            "1\n00:00:01,000 --> 00:00:02,000\nHello, world\n\n"
            "2\n00:00:02,050 --> 00:00:03,050\n"
            "This subtitle spans\nboth primary cues\n",
            encoding="utf-8",
        )
        original_hashes[corrected_secondary] = sha256(corrected_secondary)
        corrected = run(
            [
                *captioncut,
                "bilingual-align",
                str(primary),
                "--secondary-subtitles",
                str(corrected_secondary),
                "--srt-output",
                str(merged),
            ]
        )
        require(
            "时间对齐冲突" not in corrected.stdout and "未匹配" not in corrected.stdout,
            f"修正第二语言时间轴后仍有对齐冲突：{corrected.stdout}",
        )
        require(
            f"合并字幕已导出：{merged}" in corrected.stdout,
            f"对齐命令未确认导出合并字幕：{corrected.stdout}",
        )
        require(
            read_srt(merged) == expected_merged,
            f"合并字幕内容或时间轴错误：{read_srt(merged)}",
        )

        preview_result = run(
            [
                *captioncut,
                "preview",
                str(source),
                "-s",
                str(merged),
                "--start",
                "0",
                "--duration",
                f"{VIDEO_DURATION:g}",
                "--font-size",
                "28",
                "--color",
                "#FFFFFF",
                "--position-x",
                "50",
                "--position-y",
                "82",
                "-o",
                str(preview),
            ]
        )
        require(
            f"预览视频已导出：{preview}" in preview_result.stdout,
            f"预览命令未确认导出：{preview_result.stdout}",
        )
        probe_video(preview, expected_duration=VIDEO_DURATION)
        require(
            bright_pixel_count(preview, 1.3) > 20,
            "双语预览在首条字幕有效时间内没有可见的亮色字幕像素",
        )

        render_result = run(
            [
                *captioncut,
                "render",
                str(source),
                "-s",
                str(primary),
                "--secondary-subtitles",
                str(corrected_secondary),
                "--subtitle-mode",
                "bilingual",
                "--srt-output",
                str(rendered_srt),
                "--font-size",
                "28",
                "--position",
                "8",
                "-o",
                str(rendered),
            ]
        )
        require(
            f"视频已导出：{rendered}" in render_result.stdout,
            f"双语成片命令未确认导出视频：{render_result.stdout}",
        )
        require(
            f"字幕文件已导出：{rendered_srt}" in render_result.stdout,
            f"双语成片命令未确认导出 SRT：{render_result.stdout}",
        )
        require(
            read_srt(rendered_srt) == expected_merged,
            f"render 导出的双语 SRT 内容或时间轴错误：{read_srt(rendered_srt)}",
        )
        probe_video(rendered, expected_duration=VIDEO_DURATION)

        for path, original_hash in original_hashes.items():
            require(
                sha256(path) == original_hash, f"执行双语操作时修改了输入文件：{path}"
            )

    print(
        "双语字幕冒烟通过：具体时间冲突报告、自动及手动配对冲突拒绝导出、"
        "修正时间轴后合并 SRT、预览字幕像素、双语成片和输入文件完整性均符合预期。"
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (RuntimeError, subprocess.SubprocessError) as error:
        print(f"双语字幕冒烟失败：{error}", file=sys.stderr)
        raise SystemExit(1) from error
