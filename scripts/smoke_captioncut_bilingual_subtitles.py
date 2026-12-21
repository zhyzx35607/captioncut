#!/usr/bin/env python3
"""用真实 CaptionCut CLI 和 FFmpeg 检查双语字幕合并及预览。"""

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
EXAMPLE_ROOT = PROJECT_ROOT / "examples" / "bilingual_subtitles"
FRAME_WIDTH = 640
FRAME_HEIGHT = 360
MAX_VIDEO_DURATION = 30.0
ACTIVE_LOG_PATH: Path | None = None


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def append_log(log_path: Path, content: str) -> None:
    with log_path.open("a", encoding="utf-8") as log:
        log.write(content)
        if not content.endswith("\n"):
            log.write("\n")


def run_logged(
    command: list[str],
    log_path: Path,
    *,
    cwd: Path = PROJECT_ROOT,
    env: dict[str, str] | None = None,
    timeout: float = 180,
) -> subprocess.CompletedProcess[str]:
    command_line = shlex.join(command)
    append_log(log_path, f"\n$ {command_line}\ncwd: {cwd}\n")
    try:
        result = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            cwd=cwd,
            env=env,
        )
    except subprocess.TimeoutExpired as error:
        stdout = error.stdout or ""
        stderr = error.stderr or ""
        if isinstance(stdout, bytes):
            stdout = stdout.decode("utf-8", errors="replace")
        if isinstance(stderr, bytes):
            stderr = stderr.decode("utf-8", errors="replace")
        append_log(
            log_path,
            f"exit: TIMEOUT after {timeout:g}s\nstdout:\n{stdout}\nstderr:\n{stderr}\n",
        )
        raise RuntimeError(f"命令超时（{timeout:g} 秒）：{command_line}") from error

    append_log(
        log_path,
        f"exit: {result.returncode}\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}\n",
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"命令退出码为 {result.returncode}：{command_line}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result


def cli_environment() -> dict[str, str]:
    environment = os.environ.copy()
    pythonpath = environment.get("PYTHONPATH")
    environment["PYTHONPATH"] = os.pathsep.join(
        path for path in (str(SOURCE_ROOT), pythonpath) if path
    )
    return environment


def find_example_inputs() -> tuple[Path, Path]:
    primary = EXAMPLE_ROOT / "primary_english.srt"
    secondary = EXAMPLE_ROOT / "secondary_chinese_drift.srt"
    missing = [path for path in (primary, secondary) if not path.is_file()]
    if missing:
        expected = ", ".join(str(path.relative_to(PROJECT_ROOT)) for path in missing)
        raise RuntimeError(
            f"双语冒烟样例不完整：缺少 {expected}；"
            f"请在 {EXAMPLE_ROOT.relative_to(PROJECT_ROOT)} 中提供英文主字幕和漂移中文第二字幕样例。"
        )
    return primary, secondary


def assert_merged_cues(primary_cues, secondary_cues, merged_cues) -> tuple[int, int]:
    require(bool(primary_cues), "主字幕样例不能为空。")
    require(
        len(merged_cues) == len(primary_cues),
        f"合并输出条数为 {len(merged_cues)}，应与主字幕条数 {len(primary_cues)} 一致。",
    )

    matched_count = 0
    unmatched_count = 0
    for index, (primary, merged) in enumerate(
        zip(primary_cues, merged_cues, strict=True), start=1
    ):
        matches = [
            secondary
            for secondary in secondary_cues
            if min(primary.end, secondary.end) - max(primary.start, secondary.start) > 0
        ]
        if matches:
            matched_count += 1
        else:
            unmatched_count += 1

        expected_text = "\n".join([primary.text, *(cue.text for cue in matches)])
        require(
            abs(merged.start - primary.start) <= 0.001
            and abs(merged.end - primary.end) <= 0.001,
            f"第 {index} 条输出时间未保留主字幕时间："
            f"{merged.start:.3f}–{merged.end:.3f}，"
            f"预期 {primary.start:.3f}–{primary.end:.3f}。",
        )
        require(
            merged.text == expected_text,
            f"第 {index} 条文本或双语行序错误：{merged.text!r}；预期 {expected_text!r}。",
        )

    require(matched_count > 0, "样例应至少包含一条与第二语言正时长重叠的主字幕。")
    require(
        unmatched_count > 0,
        "样例应至少包含一条未匹配主字幕，以验证其原文和时间被保留。",
    )
    return matched_count, unmatched_count


def probe_video(
    path: Path,
    *,
    expected_duration: float,
    ffprobe: str,
    ffmpeg: str,
    log_path: Path,
) -> None:
    require(path.is_file() and path.stat().st_size > 0, f"未生成有效视频：{path}")
    result = run_logged(
        [
            ffprobe,
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type,width,height:format=duration",
            "-of",
            "json",
            str(path),
        ],
        log_path,
    )
    metadata = json.loads(result.stdout)
    video_streams = [
        stream
        for stream in metadata.get("streams", [])
        if stream.get("codec_type") == "video"
    ]
    require(len(video_streams) == 1, f"{path} 应包含一个视频流：{metadata}")
    require(
        video_streams[0].get("width") == FRAME_WIDTH
        and video_streams[0].get("height") == FRAME_HEIGHT,
        f"{path} 分辨率错误：{metadata}",
    )
    duration = float(metadata["format"]["duration"])
    require(
        abs(duration - expected_duration) < 0.25,
        f"{path} 时长为 {duration:.3f} 秒，预期约 {expected_duration:.3f} 秒。",
    )
    run_logged(
        [ffmpeg, "-v", "error", "-xerror", "-i", str(path), "-f", "null", "-"],
        log_path,
    )


def main() -> int:
    global ACTIVE_LOG_PATH

    if str(SOURCE_ROOT) not in sys.path:
        sys.path.insert(0, str(SOURCE_ROOT))
    from captioncut.subtitles import read_srt

    temp_root = Path(os.environ.get("TMPDIR", tempfile.gettempdir())).expanduser()
    temp_root.mkdir(parents=True, exist_ok=True)
    artifacts = Path(
        tempfile.mkdtemp(prefix="captioncut-bilingual-subtitles-", dir=temp_root)
    )
    log_path = artifacts / "command.log"
    ACTIVE_LOG_PATH = log_path
    append_log(log_path, f"CaptionCut bilingual subtitle smoke\nArtifacts: {artifacts}\n")

    try:
        primary_source, secondary_source = find_example_inputs()
    except RuntimeError as error:
        append_log(log_path, f"FAIL: {error}\n")
        raise

    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    if ffmpeg is None or ffprobe is None:
        missing = [name for name, path in (("ffmpeg", ffmpeg), ("ffprobe", ffprobe)) if path is None]
        message = f"缺少必需依赖：{', '.join(missing)}；请安装 FFmpeg 并确保命令在 PATH 中。"
        append_log(log_path, f"FAIL: {message}\n")
        raise RuntimeError(message)

    cli_path = shutil.which("captioncut")
    captioncut = [cli_path] if cli_path else [sys.executable, "-m", "captioncut"]
    environment = cli_environment()

    inputs_dir = artifacts / "inputs"
    inputs_dir.mkdir()
    primary_path = inputs_dir / primary_source.name
    secondary_path = inputs_dir / secondary_source.name
    shutil.copy2(primary_source, primary_path)
    shutil.copy2(secondary_source, secondary_path)

    merged_path = artifacts / "merged.srt"
    aligned_secondary_path = artifacts / "secondary-aligned.srt"
    source_video = artifacts / "source.mp4"
    preview_video = artifacts / "preview.mp4"
    preview_frame = artifacts / "preview-frame.png"

    original_hashes = {
        path: sha256(path)
        for path in (primary_source, secondary_source, primary_path, secondary_path)
    }
    primary_cues = read_srt(primary_path)
    secondary_cues = read_srt(secondary_path)
    require(bool(primary_cues), "主字幕样例不能为空。")
    require(bool(secondary_cues), "第二语言字幕样例不能为空。")
    duration = max(2.0, max(cue.end for cue in primary_cues) + 0.5)
    require(duration <= MAX_VIDEO_DURATION, f"样例时长 {duration:g} 秒过长，不再视为短片。")

    run_logged([ffmpeg, "-version"], log_path)
    run_logged([ffprobe, "-version"], log_path)
    help_output = run_logged([*captioncut, "--help"], log_path, env=environment)
    require(
        "bilingual-align" in help_output.stdout and "preview" in help_output.stdout,
        "注册 CLI 帮助未同时列出 bilingual-align 和 preview 子命令。",
    )

    primary_help = run_logged(
        [*captioncut, "bilingual-align", "--help"], log_path, env=environment
    )
    require(
        "--secondary-subtitles" in primary_help.stdout and "--overlap-output" in primary_help.stdout,
        "bilingual-align CLI 未提供本 smoke 所需的输入和重叠输出参数。",
    )

    run_logged(
        [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"color=c=0x263746:s={FRAME_WIDTH}x{FRAME_HEIGHT}:r=24:d={duration:g}",
            "-an",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(source_video),
        ],
        log_path,
    )
    probe_video(
        source_video,
        expected_duration=duration,
        ffprobe=ffprobe,
        ffmpeg=ffmpeg,
        log_path=log_path,
    )

    retime_result = run_logged(
        [
            *captioncut,
            "retime",
            str(secondary_path),
            "--source-a",
            "0",
            "--target-a",
            "1",
            "--source-b",
            "5",
            "--target-b",
            "7",
            "--output",
            str(aligned_secondary_path),
        ],
        log_path,
        env=environment,
    )
    require(
        aligned_secondary_path.is_file()
        and "调整后的字幕已导出" in retime_result.stdout,
        "retime 未创建双锚点校准后的第二语言字幕。",
    )
    aligned_secondary_cues = read_srt(aligned_secondary_path)
    require(
        len(aligned_secondary_cues) == len(secondary_cues),
        "retime 改变了第二语言字幕条数。",
    )
    original_hashes[aligned_secondary_path] = sha256(aligned_secondary_path)
    matched_primary = [
        cue
        for cue in primary_cues
        if any(
            min(cue.end, secondary.end) - max(cue.start, secondary.start) > 0
            for secondary in aligned_secondary_cues
        )
    ]

    merge_result = run_logged(
        [
            *captioncut,
            "bilingual-align",
            str(primary_path),
            "--secondary-subtitles",
            str(aligned_secondary_path),
            "--overlap-output",
            str(merged_path),
        ],
        log_path,
        env=environment,
    )
    require(merged_path.is_file(), "bilingual-align 未创建重叠投影字幕文件。")
    require(
        "重叠投影字幕已导出" in merge_result.stdout,
        f"bilingual-align 未确认投影输出：{merge_result.stdout}",
    )
    merged_cues = read_srt(merged_path)
    matched_count, unmatched_count = assert_merged_cues(
        primary_cues, aligned_secondary_cues, merged_cues
    )
    require(
        f"重叠配对主字幕：{matched_count} 条；未匹配主字幕：{unmatched_count} 条。"
        in merge_result.stdout,
        f"bilingual-align CLI 配对数量与合并输出不一致：{merge_result.stdout}",
    )

    run_logged(
        [
            *captioncut,
            "preview",
            str(source_video),
            "-s",
            str(merged_path),
            "--start",
            "0",
            "--duration",
            f"{duration:g}",
            "--font-size",
            "28",
            "--color",
            "#FFFFFF",
            "--position-x",
            "50",
            "--position-y",
            "84",
            "-o",
            str(preview_video),
        ],
        log_path,
        env=environment,
    )
    probe_video(
        preview_video,
        expected_duration=duration,
        ffprobe=ffprobe,
        ffmpeg=ffmpeg,
        log_path=log_path,
    )

    screenshot_time = matched_primary[0].start + min(
        0.25, (matched_primary[0].end - matched_primary[0].start) / 2
    )
    run_logged(
        [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-ss",
            f"{screenshot_time:.3f}",
            "-i",
            str(preview_video),
            "-frames:v",
            "1",
            "-f",
            "image2",
            str(preview_frame),
        ],
        log_path,
    )
    require(
        preview_frame.is_file()
        and preview_frame.stat().st_size > 100
        and preview_frame.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"),
        f"未生成有效的预览检查截图：{preview_frame}",
    )

    changed_inputs = [
        path for path, initial_hash in original_hashes.items() if sha256(path) != initial_hash
    ]
    require(not changed_inputs, f"CLI 修改了输入字幕：{changed_inputs}")

    summary = (
        f"PASS: {matched_count} 条有匹配的主字幕，{unmatched_count} 条未匹配主字幕均保留；"
        "主字幕时间、文本行序和输入 SHA-256 均通过。\n"
        f"Artifacts: {artifacts}\n"
        f"Merged subtitles: {merged_path}\n"
        f"Preview video: {preview_video}\n"
        f"Preview frame: {preview_frame}\n"
        f"Command log: {log_path}\n"
    )
    append_log(log_path, summary)
    print(summary, end="")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (RuntimeError, OSError, ValueError, json.JSONDecodeError) as error:
        if ACTIVE_LOG_PATH is not None:
            append_log(ACTIVE_LOG_PATH, f"FAIL: {error}\n")
        print(f"双语字幕冒烟失败：{error}", file=sys.stderr)
        raise SystemExit(1) from error
