"""使用本机 FFmpeg 裁剪视频并将中文字幕烧录到画面中。"""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import tempfile
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import NamedTuple

from ..audio_ducking import AudioDuckingError, audio_ducking_graph, probe_audio_streams
from ..audio_fade import AudioFadeError, audio_fade_filter
from ..subtitle_styles import normalize_style


class VideoError(RuntimeError):
    """可直接展示给 CLI 用户的视频处理错误。"""


class _VideoSize(NamedTuple):
    width: int
    height: int


def _binary(name: str) -> str:
    binary = shutil.which(name)
    if binary is None:
        raise VideoError(f"找不到 {name}，请先安装 FFmpeg 并确保它在 PATH 中。")
    return binary


def _video_info(video: str | os.PathLike[str]) -> tuple[float, _VideoSize]:
    source = Path(video)
    if not source.is_file():
        raise VideoError(f"视频文件不存在：{source}")
    result = subprocess.run(
        [
            _binary("ffprobe"),
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "format=duration:stream=width,height:stream_tags=rotate:stream_side_data=rotation",
            "-of",
            "json",
            str(source),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise VideoError(f"无法读取视频信息：{result.stderr.strip() or 'ffprobe 执行失败'}")
    try:
        metadata = json.loads(result.stdout)
        stream = metadata["streams"][0]
        duration = float(metadata["format"]["duration"])
        width = int(stream["width"])
        height = int(stream["height"])
        side_data = stream.get("side_data_list", [])
        rotation = next(
            (item["rotation"] for item in side_data if "rotation" in item),
            stream.get("tags", {}).get("rotate", 0),
        )
        rotation = float(rotation)
    except (IndexError, KeyError, TypeError, ValueError) as error:
        raise VideoError("ffprobe 未返回有效的视频时长或画面尺寸。") from error
    if not math.isfinite(rotation):
        raise VideoError("视频旋转角度无效。")
    nearest_quarter_turn = round(rotation / 90)
    if nearest_quarter_turn % 2 and math.isclose(
        rotation, nearest_quarter_turn * 90, abs_tol=0.1
    ):
        width, height = height, width
    size = _VideoSize(width, height)
    if not math.isfinite(duration) or duration <= 0 or size.width <= 0 or size.height <= 0:
        raise VideoError("视频时长或画面尺寸无效。")
    return duration, size


def ffprobe_duration(video: str | os.PathLike[str]) -> float:
    """使用 ffprobe 获取视频总时长，单位为秒。"""

    return _video_info(video)[0]


def _field(cue: object, name: str) -> object:
    if isinstance(cue, Mapping):
        return cue[name]
    return getattr(cue, name)


def _ass_centiseconds(seconds: float) -> int:
    return max(0, round(seconds * 100))


def _ass_time_from_centiseconds(centiseconds: int) -> str:
    hours, remainder = divmod(centiseconds, 360_000)
    minutes, remainder = divmod(remainder, 6_000)
    whole_seconds, centiseconds = divmod(remainder, 100)
    return f"{hours}:{minutes:02d}:{whole_seconds:02d}.{centiseconds:02d}"


def _ass_interval(start: float, end: float) -> tuple[str, str]:
    start_centiseconds = _ass_centiseconds(start)
    end_centiseconds = max(start_centiseconds + 1, _ass_centiseconds(end))
    return (
        _ass_time_from_centiseconds(start_centiseconds),
        _ass_time_from_centiseconds(end_centiseconds),
    )


def _ass_text(value: str) -> str:
    return value.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}").replace("\r\n", "\n").replace("\r", "\n").replace("\n", r"\N")


def _ass_contents(
    subtitles: Iterable[object],
    clip_start: float,
    clip_end: float,
    size: _VideoSize,
    font_size: int,
    position: int | str,
) -> str:
    if isinstance(position, str):
        positions = {"bottom": (2, 92), "center": (5, 50), "top": (8, 8)}
        try:
            alignment, vertical_percent = positions[position]
        except KeyError as error:
            raise VideoError("字幕位置必须是百分比数值或 bottom、center、top。") from error
    else:
        alignment, vertical_percent = 2, 100 - position
    x = size.width // 2
    y = round(size.height * vertical_percent / 100)
    lines = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {size.width}",
        f"PlayResY: {size.height}",
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Caption,Noto Sans CJK SC,{font_size},&H00FFFFFF,&H000000FF,&H00101010,&H80000000,0,0,0,0,100,100,0,0,1,2.5,0,{alignment},24,24,24,1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    for cue in subtitles:
        try:
            cue_start = float(_field(cue, "start"))
            cue_end = float(_field(cue, "end"))
            text = str(_field(cue, "text")).strip()
        except (AttributeError, KeyError, TypeError, ValueError) as error:
            raise VideoError("字幕条目必须包含有效的 start、end 和 text。") from error
        if not math.isfinite(cue_start) or not math.isfinite(cue_end) or cue_end <= cue_start:
            raise VideoError("字幕结束时间必须大于开始时间。")
        visible_start = max(cue_start, clip_start)
        visible_end = min(cue_end, clip_end)
        if visible_end <= visible_start or not text:
            continue
        local_start = visible_start - clip_start
        local_end = visible_end - clip_start
        start, end = _ass_interval(local_start, local_end)
        lines.append(
            f"Dialogue: 0,{start},{end},Caption,,0,0,0,,{{\\an{alignment}\\pos({x},{y})}}{_ass_text(text)}"
        )
    return "\n".join(lines) + "\n"


def _ass_color(color: str, transparency: int = 0) -> str:
    red, green, blue = color[1:3], color[3:5], color[5:7]
    return f"&H{transparency:02X}{blue}{green}{red}"


def _wrap_styled_text(text: str, width: int, font_size: int) -> str:
    # 与网页预览使用相同的字符宽度估计，显式换行避免依赖 libass 字体换行策略。
    capacity = width * 0.9 / font_size
    wrapped: list[str] = []
    for paragraph in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = ""
        line_width = 0.0
        for character in paragraph:
            character_width = 0.6 if ord(character) <= 255 else 1
            if line and line_width + character_width > capacity:
                wrapped.append(line)
                line = ""
                line_width = 0.0
            line += character
            line_width += character_width
        wrapped.append(line)
    return "\n".join(wrapped)


def _styled_ass_contents(
    subtitles: Iterable[object],
    clip_start: float,
    clip_end: float,
    size: _VideoSize,
    style: Mapping[str, str | int | float],
) -> str:
    font_family = str(style["font_family"])
    font_size = int(style["font_size"])
    outline_width = float(style["outline_width"])
    has_background = int(style["background_opacity"]) > 0
    background_color = _ass_color(
        str(style["background_color"]),
        round((100 - int(style["background_opacity"])) * 255 / 100),
    )
    outline_color = _ass_color(str(style["outline_color"]))
    primary_color = _ass_color(str(style["color"]))
    transparent_white = _ass_color("#FFFFFF", 255)
    margin_horizontal = int(style["margin_horizontal"])
    margin_vertical = int(style["margin_vertical"])
    x = round(size.width * int(style["position_x"]) / 100)
    y = round(size.height * int(style["position_y"]) / 100)
    lines = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {size.width}",
        f"PlayResY: {size.height}",
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
    ]
    if has_background:
        # ASS BorderStyle 3 uses OutlineColour for its rectangular background.
        lines.append(
            f"Style: CaptionBackground,{font_family},{font_size},{transparent_white},&H000000FF,{background_color},{background_color},-1,0,0,0,100,100,0,0,3,{max(margin_horizontal, margin_vertical)},0,5,24,24,24,1"
        )
    lines.extend(
        [
            f"Style: Caption,{font_family},{font_size},{primary_color},&H000000FF,{outline_color},&HFF000000,-1,0,0,0,100,100,0,0,1,{outline_width:g},0,5,24,24,24,1",
            "",
            "[Events]",
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
        ]
    )
    for cue in subtitles:
        try:
            cue_start = float(_field(cue, "start"))
            cue_end = float(_field(cue, "end"))
            text = str(_field(cue, "text")).strip()
        except (AttributeError, KeyError, TypeError, ValueError) as error:
            raise VideoError("字幕条目必须包含有效的 start、end 和 text。") from error
        if not math.isfinite(cue_start) or not math.isfinite(cue_end) or cue_end <= cue_start:
            raise VideoError("字幕结束时间必须大于开始时间。")
        visible_start = max(cue_start, clip_start)
        visible_end = min(cue_end, clip_end)
        if visible_end <= visible_start or not text:
            continue
        start, end = _ass_interval(visible_start - clip_start, visible_end - clip_start)
        escaped_text = _ass_text(_wrap_styled_text(text, size.width, font_size))
        positioning = f"{{\\an5\\pos({x},{y})}}"
        if has_background:
            background_positioning = (
                f"{{\\an5\\pos({x},{y})\\xbord{margin_horizontal}"
                f"\\ybord{margin_vertical}}}"
            )
            lines.append(
                f"Dialogue: 0,{start},{end},CaptionBackground,,0,0,0,,{background_positioning}{escaped_text}"
            )
        foreground_layer = 1 if has_background else 0
        lines.append(
            f"Dialogue: {foreground_layer},{start},{end},Caption,,0,0,0,,{positioning}{escaped_text}"
        )
    return "\n".join(lines) + "\n"


def _filter_path(path: Path) -> str:
    # Escape filter separators so a custom temporary directory can contain
    # punctuation without changing the FFmpeg filter expression.
    return str(path.resolve()).replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'").replace(",", "\\,").replace("[", "\\[").replace("]", "\\]")


def render_video(
    video: str | os.PathLike[str],
    subtitles: Iterable[object],
    output: str | os.PathLike[str],
    start: float | None = None,
    end: float | None = None,
    font_size: int = 40,
    position: int | str = 8,
    burn_subtitles: bool = True,
    crf: int = 18,
    style: Mapping[str, object] | None = None,
    audio_fade_in: float = 0,
    audio_fade_out: float = 0,
    duck_voice_track: int | None = None,
    duck_amount_db: float = 12,
    duck_recovery_seconds: float = 0.6,
    music_file: str | os.PathLike[str] | None = None,
    music_volume: float = 1.0,
    music_fade_in: float = 0,
    music_fade_out: float = 0,
) -> Path:
    """裁剪并导出 H.264/AAC 视频，可按时间范围将字幕烧录进画面。

    ``start`` 和 ``end`` 使用输入视频时间轴，整数 ``position`` 为字幕基线
    距画面底边的百分比，也可使用 ``bottom``、``center`` 或 ``top``。字幕
    条目可为属性对象或包含 ``start``、``end``、``text`` 的字典。输入文件
    始终保留，输出在成功后才替换目标文件。
    """

    source = Path(video)
    target = Path(output)
    duration, size = _video_info(source)
    if target.resolve() == source.resolve() or (
        target.exists() and os.path.samefile(source, target)
    ):
        raise VideoError("成片输出路径不能与输入视频相同，以免覆盖源文件。")
    try:
        clip_start = 0.0 if start is None else float(start)
        clip_end = duration if end is None else float(end)
    except (TypeError, ValueError) as error:
        raise VideoError("裁剪时间必须是数字。") from error
    if not math.isfinite(clip_start) or clip_start < 0:
        raise VideoError("裁剪起点必须是大于或等于 0 的有效秒数。")
    if not math.isfinite(clip_end) or clip_end <= clip_start or clip_end > duration + 0.001:
        raise VideoError(f"裁剪终点必须大于起点且不超过视频时长 {duration:.3f} 秒。")
    external_music = Path(music_file).expanduser() if music_file is not None else None
    if external_music is not None:
        if not external_music.is_file():
            raise VideoError(f"背景音乐文件不存在：{external_music}")
        if external_music.resolve() == source.resolve():
            raise VideoError("背景音乐文件不能与输入视频相同。")
        if external_music.resolve() == target.resolve():
            raise VideoError("成片输出路径不能与背景音乐文件相同，以免覆盖背景音乐。")

    try:
        audio_filter = audio_fade_filter(clip_end - clip_start, audio_fade_in, audio_fade_out)
    except AudioFadeError as error:
        raise VideoError(str(error)) from error
    duck_graph = None
    if external_music is not None or duck_voice_track is not None:
        try:
            audio_streams = probe_audio_streams(source)
            # When a music file is supplied, use the first source audio track as
            # the voice sidechain by default. Existing callers can still opt in
            # to ducking the video's own additional audio tracks explicitly.
            voice_track = 0 if duck_voice_track is None else duck_voice_track
            if voice_track >= len(audio_streams):
                raise AudioDuckingError("选择的旁白音轨不存在，请重新选择旁白音轨。")
            music_streams = (
                probe_audio_streams(external_music)
                if external_music is not None
                else audio_streams
            )
            music_tracks = (
                [stream.index for stream in music_streams]
                if external_music is not None
                else [stream.index for stream in music_streams if stream.index != voice_track]
            )
            duck_graph = audio_ducking_graph(
                voice_track,
                music_tracks,
                duck_amount_db,
                duck_recovery_seconds,
                music_input_index=1 if external_music is not None else 0,
                music_volume=music_volume,
                music_fade_in=music_fade_in,
                music_fade_out=music_fade_out,
                clip_duration=clip_end - clip_start,
                output_label="audio_ducked_base" if audio_filter else "audio_ducked",
            )
        except AudioDuckingError as error:
            raise VideoError(str(error)) from error
        if audio_filter:
            duck_graph += f";[audio_ducked_base]{audio_filter}[audio_ducked]"
    if not isinstance(font_size, int) or not 8 <= font_size <= 200:
        raise VideoError("字号必须是 8 到 200 之间的整数。")
    if isinstance(position, str):
        if position not in {"bottom", "center", "top"}:
            raise VideoError("字幕位置必须是百分比数值或 bottom、center、top。")
    elif not isinstance(position, int) or not 0 <= position <= 100:
        raise VideoError("字幕垂直位置必须是 0 到 100 之间的整数。")
    if not isinstance(crf, int) or not 0 <= crf <= 51:
        raise VideoError("CRF 必须是 0 到 51 之间的整数。")
    normalized_style = None
    if style is not None:
        try:
            normalized_style = normalize_style(style)
        except ValueError as error:
            raise VideoError(str(error)) from error

    target.parent.mkdir(parents=True, exist_ok=True)
    command = [_binary("ffmpeg"), "-y", "-hide_banner", "-loglevel", "error"]
    if clip_start:
        command.extend(["-ss", f"{clip_start:.3f}"])
    command.extend(["-i", str(source.resolve())])
    if external_music is not None:
        # An independent looped input keeps short music tracks playing through
        # the whole selected video range without changing the source file.
        command.extend(["-stream_loop", "-1", "-i", str(external_music.resolve())])
    command.extend(
        [
            "-t",
            f"{clip_end - clip_start:.3f}",
            "-map",
            "0:v:0",
        ]
    )
    if duck_graph:
        command.extend(["-filter_complex", duck_graph, "-map", "[audio_ducked]"])
    else:
        command.extend(["-map", "0:a?"])
    if audio_filter and not duck_graph:
        command.extend(["-af", audio_filter])
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{target.stem}-", suffix=target.suffix or ".mp4", dir=target.parent
    )
    os.close(descriptor)
    temporary_output = Path(temporary_name)
    try:
        if burn_subtitles:
            ass = (
                _ass_contents(subtitles, clip_start, clip_end, size, font_size, position)
                if normalized_style is None
                else _styled_ass_contents(subtitles, clip_start, clip_end, size, normalized_style)
            )
            with tempfile.TemporaryDirectory(prefix="captioncut-") as temporary_dir:
                ass_path = Path(temporary_dir) / "captions.ass"
                ass_path.write_text(ass, encoding="utf-8")
                command.extend(
                    [
                        "-vf",
                        f"ass='{_filter_path(ass_path)}'",
                        "-c:v",
                        "libx264",
                        "-crf",
                        str(crf),
                        "-preset",
                        "medium",
                    ]
                )
                command.extend(["-c:a", "aac", "-movflags", "+faststart", str(temporary_output)])
                result = subprocess.run(command, check=False, capture_output=True, text=True)
        else:
            command.extend(
                [
                    "-c:v",
                    "libx264",
                    "-crf",
                    str(crf),
                    "-preset",
                    "veryfast",
                    "-c:a",
                    "aac",
                    "-movflags",
                    "+faststart",
                    str(temporary_output),
                ]
            )
            result = subprocess.run(command, check=False, capture_output=True, text=True)
        if result.returncode != 0:
            detail = result.stderr.strip() or result.stdout.strip()
            if detail:
                raise VideoError(f"FFmpeg 导出失败（退出码 {result.returncode}）：{detail}")
            raise VideoError(
                f"FFmpeg 导出失败，FFmpeg 返回退出码 {result.returncode}，未提供错误详情。"
            )
        if not temporary_output.is_file() or temporary_output.stat().st_size == 0:
            raise VideoError("FFmpeg 没有生成有效的视频文件。")
        os.replace(temporary_output, target)
    finally:
        temporary_output.unlink(missing_ok=True)
    return target


def preview_video(
    video: str | os.PathLike[str],
    subtitles: Iterable[object],
    output: str | os.PathLike[str],
    start: float = 0,
    duration: float = 3,
    style: Mapping[str, object] | None = None,
) -> Path:
    """导出一段带字幕预览的短视频，时间参数使用输入视频时间轴。"""

    try:
        preview_start = float(start)
        preview_duration = float(duration)
    except (TypeError, ValueError) as error:
        raise VideoError("预览起点和时长必须是数字。") from error
    if not math.isfinite(preview_start) or preview_start < 0:
        raise VideoError("预览起点必须是大于或等于 0 的有效秒数。")
    if not math.isfinite(preview_duration) or preview_duration <= 0:
        raise VideoError("预览时长必须是大于 0 的有效秒数。")

    return render_video(
        video,
        subtitles,
        output,
        start=preview_start,
        end=preview_start + preview_duration,
        style=style,
    )
