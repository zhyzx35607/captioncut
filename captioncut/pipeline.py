"""视频转写、字幕文件和 FFmpeg 导出流水线。

外部语音模型是可选依赖。安装 ``faster-whisper`` 后，
``transcribe_video`` 会生成模型识别的带时间戳字幕。没有安装模型时，
仍然可以导入已有字幕或在编辑页面录入字幕后完成剪辑和烧录。
"""

from __future__ import annotations

import importlib.util
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


class PipelineError(RuntimeError):
    """可直接展示给 CLI 用户的流水线错误。"""


@dataclass(slots=True)
class SubtitleCue:
    """一条字幕及其在视频中的时间范围，单位为秒。"""

    start: float
    end: float
    text: str

    def __post_init__(self) -> None:
        self.start = max(0.0, float(self.start))
        self.end = max(self.start, float(self.end))
        self.text = str(self.text).strip()


_TIMECODE = re.compile(
    r"^(?P<hours>\d{1,2}):(?P<minutes>\d{2}):(?P<seconds>\d{2})[,.](?P<millis>\d{3})$"
)


def _time_to_seconds(value: str) -> float:
    match = _TIMECODE.match(value.strip())
    if not match:
        raise ValueError(f"无效的字幕时间码：{value}")
    return (
        int(match.group("hours")) * 3600
        + int(match.group("minutes")) * 60
        + int(match.group("seconds"))
        + int(match.group("millis")) / 1000
    )


def _seconds_to_time(value: float) -> str:
    total_millis = max(0, round(float(value) * 1000))
    hours, remainder = divmod(total_millis, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    seconds, millis = divmod(remainder, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


def read_srt(path: str | os.PathLike[str]) -> list[SubtitleCue]:
    """读取 UTF-8 SRT 文件，允许编号缺失并保留多行字幕。"""

    content = Path(path).read_text(encoding="utf-8-sig")
    cues: list[SubtitleCue] = []
    for block in re.split(r"\n\s*\n", content.replace("\r\n", "\n").strip()):
        lines = [line.strip() for line in block.splitlines()]
        if not lines:
            continue
        timing_index = 0 if "-->" in lines[0] else 1
        if timing_index >= len(lines) or "-->" not in lines[timing_index]:
            continue
        start, end = (part.strip() for part in lines[timing_index].split("-->", 1))
        text = "\n".join(lines[timing_index + 1 :]).strip()
        if text:
            cues.append(SubtitleCue(_time_to_seconds(start), _time_to_seconds(end), text))
    return cues


def write_srt(cues: Iterable[SubtitleCue], path: str | os.PathLike[str]) -> Path:
    """将字幕写成标准 UTF-8 SRT 文件并返回目标路径。"""

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    blocks = []
    for index, cue in enumerate(cues, 1):
        blocks.append(
            f"{index}\n{_seconds_to_time(cue.start)} --> {_seconds_to_time(cue.end)}\n{cue.text.strip()}"
        )
    target.write_text("\n\n".join(blocks) + ("\n" if blocks else ""), encoding="utf-8")
    return target


def _binary(name: str) -> str:
    path = shutil.which(name)
    if path is None:
        raise PipelineError(f"找不到 {name}，请先安装 FFmpeg 并确保它在 PATH 中。")
    return path


def ffprobe_duration(video: str | os.PathLike[str]) -> float:
    """使用 ffprobe 获取视频总时长。"""

    source = Path(video)
    if not source.is_file():
        raise PipelineError(f"视频文件不存在：{source}")
    result = subprocess.run(
        [_binary("ffprobe"), "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(source)],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise PipelineError(f"无法读取视频时长：{result.stderr.strip()}")
    try:
        return float(result.stdout.strip())
    except ValueError as exc:
        raise PipelineError("ffprobe 返回了无效的视频时长。") from exc


def _load_segments(
    video: Path,
    model: str,
    language: str | None,
    device: str,
    compute_type: str | None,
) -> list[SubtitleCue]:
    """加载 faster-whisper 或 openai-whisper，优先使用 faster-whisper。"""

    if importlib.util.find_spec("faster_whisper") is not None:
        from faster_whisper import WhisperModel  # type: ignore

        kwargs = {"device": device, "compute_type": compute_type or ("float16" if device != "cpu" else "int8")}
        recognizer = WhisperModel(model, **kwargs)
        segments, _ = recognizer.transcribe(str(video), language=language, vad_filter=True)
        return [SubtitleCue(segment.start, segment.end, segment.text) for segment in segments if segment.text.strip()]

    if importlib.util.find_spec("whisper") is not None:
        import whisper  # type: ignore

        recognizer = whisper.load_model(model, device=device)
        result = recognizer.transcribe(str(video), language=language, fp16=device != "cpu")
        return [SubtitleCue(item["start"], item["end"], item["text"]) for item in result.get("segments", []) if item.get("text", "").strip()]

    raise PipelineError(
        "未安装语音识别模型。请执行 `uv sync --extra asr` 安装 faster-whisper 后重试，"
        "或安装 openai-whisper。已有 SRT 字幕时可使用 `captioncut export` 完成视频剪辑。"
    )


def transcribe_video(
    video: str | os.PathLike[str],
    output_srt: str | os.PathLike[str],
    model: str = "base",
    language: str | None = None,
    device: str = "cpu",
    compute_type: str | None = None,
    allow_placeholder: bool = False,
) -> Path:
    """使用本地模型生成带时间戳字幕，不上传视频内容。

    ``allow_placeholder`` 仅用于无模型环境下的冒烟验证或先行编辑，生成的
    字幕会明确标注为待编辑内容，不代表语音识别结果。
    """

    source = Path(video)
    if not source.is_file():
        raise PipelineError(f"视频文件不存在：{source}")
    try:
        cues = _load_segments(source, model, language, device, compute_type)
        if not cues:
            raise PipelineError("语音识别没有返回字幕片段，请检查音轨或语言参数。")
    except PipelineError as error:
        if not allow_placeholder or not str(error).startswith("未安装语音识别模型。"):
            raise
        duration = ffprobe_duration(source)
        cues = [SubtitleCue(0, min(max(duration, 0.001), 3), "（请编辑此处字幕）")]
    return write_srt(cues, output_srt)


def _subtitle_filter(path: Path) -> str:
    # FFmpeg filter 对 Windows 路径的冒号和反斜杠有特殊含义。
    escaped = str(path.resolve()).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")
    return f"subtitles='{escaped}'"


def export_video(
    video: str | os.PathLike[str],
    subtitle_file: str | os.PathLike[str] | None,
    output: str | os.PathLike[str],
    start: float | None = None,
    end: float | None = None,
    burn_subtitles: bool = True,
    crf: int = 18,
) -> Path:
    """按时间范围裁剪并可选烧录字幕，输出 H.264 MP4。"""

    source = Path(video)
    target = Path(output)
    if not source.is_file():
        raise PipelineError(f"视频文件不存在：{source}")
    if target.resolve() == source.resolve() or (
        target.exists() and os.path.samefile(source, target)
    ):
        raise PipelineError("成片输出路径不能与输入视频相同，以免覆盖源文件。")
    if subtitle_file is not None and not Path(subtitle_file).is_file():
        raise PipelineError(f"字幕文件不存在：{subtitle_file}")
    if start is not None and start < 0:
        raise PipelineError("裁剪起点不能小于 0。")
    if end is not None and end <= (start or 0):
        raise PipelineError("裁剪终点必须大于起点。")

    target.parent.mkdir(parents=True, exist_ok=True)
    command = [_binary("ffmpeg"), "-y", "-hide_banner", "-loglevel", "error"]
    if start is not None:
        command += ["-ss", f"{start:.3f}"]
    command += ["-i", str(source)]
    if end is not None:
        command += ["-t", f"{end - (start or 0):.3f}"]
    temporary_subtitle: Path | None = None
    if burn_subtitles and subtitle_file is not None:
        subtitle_path = Path(subtitle_file)
        if start is not None:
            # seek 会把片段时间轴移到 0，字幕时间也要同步平移并裁掉片段外内容。
            visible_cues = []
            for cue in read_srt(subtitle_path):
                cue_end = min(cue.end, end) if end is not None else cue.end
                cue_start = max(cue.start, start)
                if cue_end > cue_start:
                    visible_cues.append(SubtitleCue(cue_start - start, cue_end - start, cue.text))
            descriptor, temporary_name = tempfile.mkstemp(
                prefix=".captioncut-clip-", suffix=".srt", dir=target.parent
            )
            os.close(descriptor)
            temporary_subtitle = Path(temporary_name)
            subtitle_path = temporary_subtitle
            write_srt(visible_cues, subtitle_path)
        command += ["-vf", _subtitle_filter(subtitle_path), "-c:v", "libx264", "-crf", str(crf), "-preset", "medium", "-c:a", "aac", "-movflags", "+faststart"]
    else:
        command += ["-c:v", "libx264", "-crf", str(crf), "-preset", "veryfast", "-c:a", "aac", "-movflags", "+faststart"]
    command.append(str(target))
    try:
        result = subprocess.run(command, check=False, capture_output=True, text=True)
    finally:
        if temporary_subtitle is not None:
            temporary_subtitle.unlink(missing_ok=True)
    if result.returncode != 0:
        raise PipelineError(f"FFmpeg 导出失败：{result.stderr.strip()}")
    return target


def run_pipeline(
    video: str | os.PathLike[str],
    output_dir: str | os.PathLike[str],
    model: str = "base",
    language: str | None = None,
    device: str = "cpu",
    start: float | None = None,
    end: float | None = None,
    burn_subtitles: bool = True,
    subtitle_file: str | os.PathLike[str] | None = None,
    skip_transcribe: bool = False,
    allow_placeholder: bool = False,
) -> dict[str, Path]:
    """一键完成字幕生成和成片导出，返回各产物路径。"""

    source = Path(video)
    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    srt = Path(subtitle_file) if subtitle_file else destination / f"{source.stem}.srt"
    if not skip_transcribe and subtitle_file is None:
        transcribe_video(
            source,
            srt,
            model=model,
            language=language,
            device=device,
            allow_placeholder=allow_placeholder,
        )
    elif not srt.is_file():
        raise PipelineError(f"字幕文件不存在：{srt}")
    output = destination / f"{source.stem}_成片.mp4"
    export_video(source, srt if burn_subtitles else None, output, start=start, end=end, burn_subtitles=burn_subtitles)
    return {"subtitle": srt, "video": output}
