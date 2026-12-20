"""为本机浏览器提供字幕编辑与视频导出接口。"""

from __future__ import annotations

import hashlib
import json
import math
import mimetypes
import re
import secrets
import tempfile
import threading
from dataclasses import asdict
from collections.abc import Mapping
from email.parser import BytesParser
from email.policy import default
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

from ..aspect_crop import calculate_crop, export_crop
from ..audio_ducking import (
    AudioDuckingError,
    probe_audio_streams,
    render_audio_ducking_preview,
)
from ..audio_export import AudioExportError, audio_duration, export_audio
from ..audio_fade import AudioFadeError, render_audio_preview
from ..batch_caption_replace import apply_replacements, preview_replacements
from ..bilingual_tracks import BilingualTrack, project_overlapping_cues
from ..caption_search import search_captions
from ..caption_style_presets import PresetStore
from ..caption_styles import available_fonts, list_styles
from ..quote_clips import export_quote_clips
from ..region_blur import (
    BlurRegion,
)
from ..region_blur import (
    export_video as export_region_blur,
)
from ..region_blur import (
    preview_frame as preview_region_blur,
)
from ..silence_cut import detect_silence, export_kept_segments, select_keep_segments
from ..silence_trim import trim_silence_segments
from ..subject_reframe import ReframeTrajectory, analyze_subject
from ..subtitle_chapters import (
    Segment,
    export_segments,
    generate_segments,
    normalize_segments,
)
from ..subtitle_styles import DEFAULT_STYLE, normalize_style
from ..subtitle_quality import check_subtitle_quality
from ..subtitle_translation import LANGUAGES, translate_cues
from ..subtitles import (
    SubtitleCue,
    clip_cues,
    merge_srt_parts,
    read_srt,
    read_vtt,
    serialize_srt,
    shift_cues,
    shift_selected_cues,
    write_srt,
    write_vtt,
)
from ..subtitles.excerpt import excerpt_cues, parse_excerpt_time
from ..subtitles.readability import split_long_srt_lines
from ..subtitles.split import split_cues_by_count
from ..transcript_montage import MontageError, export_montage, preview_montage
from ..two_point_retiming import TwoPointMapping, apply_two_point_retiming
from ..vertical_reframe import (
    ASPECT_RATIOS,
    calculate_reframe,
    export_reframe,
    probe_video,
)
from ..video.render import VideoError, ffprobe_duration, render_video

_VIDEO_SUFFIXES = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}
_AUDIO_SUFFIXES = {".mp3", ".m4a", ".aac", ".wav", ".flac", ".ogg", ".opus", ".wma"}
_MAX_FILENAME_BYTES = 180
_SUBTITLE_FORMATS = {
    "srt": (".srt", read_srt, write_srt, "SRT"),
    "vtt": (".vtt", read_vtt, write_vtt, "WebVTT"),
}


def _safe_filename(value: str, fallback: str = "文件") -> str:
    """只保留用户可见的文件名部分，去掉路径和不安全字符。"""
    name = Path(value.replace("\\", "/")).name
    name = re.sub(r"[^\w.()\-\u4e00-\u9fff]+", "_", name, flags=re.UNICODE).strip("._")
    name = name.encode("utf-8")[:_MAX_FILENAME_BYTES].decode("utf-8", errors="ignore").strip("._")
    return name or fallback


def _unique_path(directory: Path, stem: str, suffix: str) -> Path:
    token = secrets.token_hex(4)
    suffix_bytes = len(f"_{token}{suffix}".encode("utf-8"))
    stem_limit = max(_MAX_FILENAME_BYTES - suffix_bytes, 1)
    safe_stem = _safe_filename(stem)
    safe_stem = safe_stem.encode("utf-8")[:stem_limit].decode("utf-8", errors="ignore").strip("._")
    return directory / f"{safe_stem or '文件'}_{token}{suffix}"


def _seconds(value: object, label: str, default: float | None = None) -> float | None:
    if value in (None, ""):
        return default
    try:
        number = float(value)
    except (TypeError, ValueError) as error:
        raise ValueError(f"{label}必须是数字") from error
    if not math.isfinite(number):
        raise ValueError(f"{label}必须是有限数值")
    return number


def _audio_track_index(value: object, label: str = "旁白轨道") -> int | None:
    if value in (None, ""):
        return None
    if isinstance(value, bool):
        raise ValueError(f"{label}序号必须是大于或等于 0 的整数")
    if isinstance(value, int):
        index = value
    elif isinstance(value, str) and value.isdecimal():
        index = int(value)
    else:
        raise ValueError(f"{label}序号必须是大于或等于 0 的整数")
    if index < 0:
        raise ValueError(f"{label}序号必须是大于或等于 0 的整数")
    return index


def _project_ducking(value: Mapping[str, object]) -> dict[str, object]:
    voice_track = _audio_track_index(value.get("duck_voice_track"))
    amount = _seconds(value.get("duck_amount_db"), "压低幅度", 12)
    recovery = _seconds(value.get("duck_recovery_seconds"), "恢复时长", 0.6)
    amount = 12 if amount is None else amount
    recovery = 0.6 if recovery is None else recovery
    if not 0 <= amount <= 30:
        raise ValueError("压低幅度必须在 0 到 30 dB 之间")
    if not 0.05 <= recovery <= 9:
        raise ValueError("恢复时长必须在 0.05 到 9 秒之间")
    return {
        "duck_voice_track": voice_track,
        "duck_amount_db": amount,
        "duck_recovery_seconds": recovery,
    }


def _project_music(value: Mapping[str, object]) -> dict[str, object]:
    volume = _seconds(value.get("music_volume"), "背景音乐音量", 1)
    fade_in = _seconds(value.get("music_fade_in"), "背景音乐淡入时长", 0)
    fade_out = _seconds(value.get("music_fade_out"), "背景音乐淡出时长", 0)
    volume = 1 if volume is None else volume
    fade_in = 0 if fade_in is None else fade_in
    fade_out = 0 if fade_out is None else fade_out
    if not 0 <= volume <= 2:
        raise ValueError("背景音乐音量必须在 0 到 2 之间")
    if fade_in < 0 or fade_out < 0:
        raise ValueError("背景音乐淡入淡出时长不能小于 0 秒")
    music = value.get("music")
    music_key = _safe_filename(str(music)) if music not in (None, "") else None
    music_name = _safe_filename(str(value.get("music_name") or ""), "") if music_key else ""
    return {
        "music": music_key,
        "music_name": music_name,
        "music_volume": volume,
        "music_fade_in": fade_in,
        "music_fade_out": fade_out,
    }


def _percent(value: object, label: str, default: float) -> float:
    if value in (None, ""):
        return default
    try:
        number = float(value)
    except (TypeError, ValueError) as error:
        raise ValueError(f"{label}必须是 0 到 100 之间的数字") from error
    if not math.isfinite(number) or not 0 <= number <= 100:
        raise ValueError(f"{label}必须是 0 到 100 之间的数字")
    return number


def _project_reframe(value: object = None) -> dict[str, object]:
    if value is None:
        value = {}
    if not isinstance(value, dict):
        raise TypeError("项目取景设置格式无效")
    aspect_ratio = value.get("aspect_ratio", "9:16")
    mode = value.get("mode", "crop")
    if aspect_ratio not in ASPECT_RATIOS:
        raise ValueError("输出比例请选择 9:16、1:1 或保留原比例")
    if mode not in ("crop", "auto", "blur"):
        raise ValueError("取景方式请选择固定位置裁切、自动跟随主体或完整画面加模糊背景")
    return {
        "aspect_ratio": aspect_ratio,
        "mode": mode,
        "horizontal": _percent(value.get("horizontal"), "水平位置", 50),
        "vertical": _percent(value.get("vertical"), "垂直位置", 50),
    }


def _segments(values: object):
    if not isinstance(values, list):
        raise TypeError("字幕列表格式无效")
    result = []
    for index, value in enumerate(values, 1):
        if not isinstance(value, dict):
            raise TypeError(f"第 {index} 条字幕格式无效")
        start = _seconds(value.get("start"), f"第 {index} 条字幕起点")
        end = _seconds(value.get("end"), f"第 {index} 条字幕终点")
        if start is None or end is None or end <= start:
            raise ValueError(f"第 {index} 条字幕结束时间必须晚于开始时间")
        text = str(value.get("text", "")).strip()
        if text:
            result.append(SubtitleCue(start, end, text))
    return result


def _shifted(cues, offset: float):
    source_cues = list(cues)
    shifted = shift_cues(source_cues, offset)
    if source_cues and not shifted:
        raise ValueError("字幕偏移后没有可用字幕，请减小负偏移量或调整字幕时间。")
    return shifted


def _validate_cues_within_duration(cues, duration: float) -> None:
    for index, cue in enumerate(cues, 1):
        if cue.end > duration:
            raise ValueError(
                f"字幕偏移后的第 {index} 条时间范围为 {cue.start:.3f}–{cue.end:.3f} 秒，"
                f"超出源视频时长 {duration:.3f} 秒。请缩小整体偏移或调整该条字幕时间。"
            )


def _validate_export_range(start: float | None, end: float | None, duration: float) -> None:
    if start is not None and start >= duration:
        raise ValueError(
            f"导出起点 {start:.3f} 秒必须早于源视频时长 {duration:.3f} 秒，请调整导出范围。"
        )
    if end is not None and end > duration:
        raise ValueError(
            f"导出终点 {end:.3f} 秒超出源视频时长 {duration:.3f} 秒，请调整导出范围。"
        )


def _clip_to_srt(cues, start: float | None, end: float | None):
    return clip_cues(cues, 0.0 if start is None else start, end)


def _project_segments(values: object) -> list[dict[str, object]]:
    if not isinstance(values, list):
        raise TypeError("字幕列表格式无效")
    result = []
    for index, value in enumerate(values, 1):
        if not isinstance(value, dict):
            raise TypeError(f"第 {index} 条字幕格式无效")
        start = _seconds(value.get("start"), f"第 {index} 条字幕起点")
        end = _seconds(value.get("end"), f"第 {index} 条字幕终点")
        if start is None or end is None or start < 0 or end <= start:
            raise ValueError(f"第 {index} 条字幕结束时间必须晚于有效的开始时间")
        result.append({"start": start, "end": end, "text": str(value.get("text", ""))})
    return result


def _bilingual_track(data: Mapping[str, object]) -> BilingualTrack:
    """生成可输出的字幕，跳过编辑中的空行并换算配对索引。"""
    settings = _bilingual_settings(data)
    primary = _project_segments(data.get("segments", []))
    secondary = settings["secondary_segments"]
    primary_indices = {index: new for new, index in enumerate(
        index for index, cue in enumerate(primary) if str(cue["text"]).strip()
    )}
    secondary_indices = {index: new for new, index in enumerate(
        index for index, cue in enumerate(secondary) if str(cue["text"]).strip()
    )}
    return BilingualTrack(
        _segments(primary),
        _segments(secondary),
        pairs={
            primary_indices[int(left)]: secondary_indices[right]
            for left, right in settings["pairs"].items()
            if int(left) in primary_indices and right in secondary_indices
        },
    )


def _bilingual_conflicts(
    data: Mapping[str, object], track: BilingualTrack
) -> list[dict[str, object]]:
    primary = _project_segments(data.get("segments", []))
    secondary = _project_segments(data.get("secondary_segments", []))
    primary_indices = [index for index, cue in enumerate(primary) if str(cue["text"]).strip()]
    secondary_indices = [index for index, cue in enumerate(secondary) if str(cue["text"]).strip()]
    result = []
    for conflict in track.conflicts:
        primary_index = conflict.primary_indices[0]
        secondary_index = conflict.secondary_indices[0]
        kind = (
            "matched"
            if track.pairs.get(primary_index) == secondary_index
            else "same_index_candidate"
        )
        primary_cues = [
            {"index": primary_indices[index], **primary[primary_indices[index]]}
            for index in conflict.primary_indices
        ]
        secondary_cues = [
            {"index": secondary_indices[index], **secondary[secondary_indices[index]]}
            for index in conflict.secondary_indices
        ]
        sides = [
            f"{label} #{cue['index'] + 1}：{cue['start']:.3f}–{cue['end']:.3f} 秒"
            for label, cues in (("主字幕", primary_cues), ("第二语言", secondary_cues))
            for cue in cues
        ]
        label = {
            "matched": "当前匹配时间不一致",
            "same_index_candidate": "同序号候选时间不一致",
            "ambiguous_overlap": "多候选时间重叠冲突",
        }[kind]
        message = " · ".join([label, *sides])
        if conflict.start_delta is not None and conflict.end_delta is not None:
            message += (
                f" · 第二语言起点差 {conflict.start_delta:+.3f} 秒，"
                f"终点差 {conflict.end_delta:+.3f} 秒"
            )
        result.append({
            "kind": kind,
            "primary_indices": [cue["index"] for cue in primary_cues],
            "secondary_indices": [cue["index"] for cue in secondary_cues],
            "primary_cues": primary_cues,
            "secondary_cues": secondary_cues,
            "start": conflict.start,
            "end": conflict.end,
            "start_delta": conflict.start_delta,
            "end_delta": conflict.end_delta,
            "message": message,
        })
    return result


def _bilingual_settings(data: Mapping[str, object]) -> dict[str, object]:
    """项目保存保留空文本行，配对序号始终对应编辑器中的原始行。"""
    primary = _project_segments(data.get("segments", []))
    secondary = _project_segments(data.get("secondary_segments", []))
    mode = data.get("subtitle_mode", "bilingual")
    if mode not in ("primary", "secondary", "bilingual"):
        raise ValueError("字幕显示模式请选择主字幕、第二语言或双语")
    raw_pairs = data.get("pairs")
    if raw_pairs is None:
        primary_indices = [index for index, cue in enumerate(primary) if str(cue["text"]).strip()]
        secondary_indices = [index for index, cue in enumerate(secondary) if str(cue["text"]).strip()]
        track = BilingualTrack(_segments(primary), _segments(secondary))
        pairs = {str(primary_indices[left]): secondary_indices[right] for left, right in track.pairs.items()}
    else:
        if not isinstance(raw_pairs, dict):
            raise TypeError("双语字幕配对格式无效")
        pairs = {}
        for left, right in raw_pairs.items():
            if not str(left).isdecimal() or isinstance(right, bool) or not isinstance(right, int):
                raise ValueError("双语字幕配对序号必须是有效整数")
            if not 0 <= int(left) < len(primary) or not 0 <= right < len(secondary):
                raise ValueError("双语字幕配对序号超出范围")
            if right in pairs.values():
                raise ValueError("每条第二语言字幕只能匹配一条主字幕")
            pairs[str(int(left))] = right
    return {
        "secondary_segments": secondary,
        "pairs": pairs,
        "subtitle_mode": mode,
    }


def _project_chapters(values: object) -> list[dict[str, object]]:
    if not isinstance(values, list):
        raise TypeError("片段列表格式无效")
    result = []
    for index, value in enumerate(values, 1):
        if not isinstance(value, dict):
            raise TypeError(f"第 {index} 个片段格式无效")
        start = _seconds(value.get("start"), f"第 {index} 个片段起点")
        end = _seconds(value.get("end"), f"第 {index} 个片段终点")
        name = re.sub(r"[\x00-\x1f\x7f]", "", str(value.get("name", ""))).strip()
        if not name or start is None or end is None or start < 0 or end <= start:
            raise ValueError(f"第 {index} 个片段名称或时间范围无效")
        result.append({"name": name[:120], "start": start, "end": end})
    return result


def _project_title(value: object, fallback: str) -> str:
    title = re.sub(r"[\x00-\x1f\x7f]", "", str(value or "")).strip()
    return title[:120] or fallback


def _compact_subtitles(cues: list[SubtitleCue], keep_segments: list[tuple[float, float]]) -> list[SubtitleCue]:
    result: list[SubtitleCue] = []
    offset = 0.0
    for start, end in keep_segments:
        for cue in cues:
            visible_start = max(cue.start, start)
            visible_end = min(cue.end, end)
            if visible_end > visible_start:
                result.append(SubtitleCue(
                    offset + visible_start - start,
                    offset + visible_end - start,
                    cue.text,
                ))
        offset += end - start
    return result


def serve(host: str = "127.0.0.1", port: int = 8765, workspace: str | Path | None = None) -> None:
    """启动本地字幕编辑网页，项目文件写入工作区而不改动源素材。"""
    package_dir = Path(__file__).parent
    static_dir = package_dir / "static"
    root = Path(workspace or Path.cwd() / ".captioncut").expanduser().resolve()
    uploads = root / "uploads"
    music_uploads = root / "music"
    projects = root / "projects"
    project_state = root / "project_state"
    preset_store = PresetStore(root / "subtitle-style-presets.json")
    uploads.mkdir(parents=True, exist_ok=True)
    music_uploads.mkdir(parents=True, exist_ok=True)
    projects.mkdir(parents=True, exist_ok=True)
    project_state.mkdir(parents=True, exist_ok=True)
    state_lock = threading.Lock()
    trajectory_lock = threading.Lock()
    trajectory_cache: dict[Path, tuple[int, int, ReframeTrajectory]] = {}

    def subject_trajectory(video: Path) -> ReframeTrajectory:
        """Reuse the preview analysis when exporting the same uploaded source."""
        source = video.resolve()
        stat = source.stat()
        version = (stat.st_mtime_ns, stat.st_size)
        with trajectory_lock:
            cached = trajectory_cache.get(source)
            if cached is not None and cached[:2] == version:
                return cached[2]

        trajectory = analyze_subject(source)
        with trajectory_lock:
            # Uploaded videos are immutable in normal use. Keep only a small
            # recent set so switching between projects does not grow memory.
            trajectory_cache[source] = (*version, trajectory)
            while len(trajectory_cache) > 8:
                trajectory_cache.pop(next(iter(trajectory_cache)))
        return trajectory

    def write_json(path: Path, value: object) -> None:
        temporary = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
        try:
            temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)

    def project_path(video_name: str) -> Path:
        key = hashlib.sha256(video_name.encode("utf-8")).hexdigest()
        return project_state / f"{key}.json"

    def load_project(video_name: str) -> dict[str, object]:
        path = project_path(video_name)
        if not path.is_file():
            presets = preset_store.list()
            default_id = preset_store.default_id()
            default_preset = next((item for item in presets if item["id"] == default_id), None)
            return {
                "video": video_name,
                "name": Path(video_name).stem,
                "segments": [],
                "secondary_segments": [],
                "pairs": {},
                "subtitle_mode": "bilingual",
                "chapters": [],
                "offset": 0,
                "style": dict(default_preset["style"] if default_preset else DEFAULT_STYLE),
                "reframe": _project_reframe(),
                **_project_ducking({}),
                **_project_music({}),
            }
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("video") != video_name:
            raise ValueError("项目文件格式无效")
        return {
            "video": video_name,
            "name": _project_title(data.get("name"), Path(video_name).stem),
            "segments": _project_segments(data.get("segments", [])),
            **_bilingual_settings(data),
            "chapters": _project_chapters(data.get("chapters", [])),
            "offset": _seconds(data.get("offset"), "字幕偏移", 0) or 0,
            "style": normalize_style(data.get("style", DEFAULT_STYLE)),
            "reframe": _project_reframe(data.get("reframe")),
            **_project_ducking(data),
            **_project_music(data),
        }

    class Handler(BaseHTTPRequestHandler):
        server_version = "CaptionCut/1.0"

        def _json(self, data: object, status: int = 200) -> None:
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _body_json(self) -> dict[str, object]:
            length = int(self.headers.get("Content-Length", "0"))
            value = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(value, dict):
                raise TypeError("请求内容格式无效")
            return value

        def _video(self, name: object) -> Path:
            safe = _safe_filename(str(name or ""))
            path = (uploads / safe).resolve()
            if path.parent != uploads.resolve() or not path.is_file():
                raise ValueError("请先导入视频文件")
            return path

        def _music(self, name: object) -> Path | None:
            if name in (None, ""):
                return None
            safe = _safe_filename(str(name))
            path = (music_uploads / safe).resolve()
            if path.parent != music_uploads.resolve() or not path.is_file():
                raise ValueError("请先导入背景音乐文件")
            return path

        def _multipart_file(self):
            length = int(self.headers.get("Content-Length", "0"))
            content_type = self.headers.get("Content-Type", "")
            if not content_type.lower().startswith("multipart/form-data"):
                raise ValueError("请选择要导入的文件")
            raw_type = content_type.encode("ascii", errors="strict")
            message = BytesParser(policy=default).parsebytes(
                b"Content-Type: " + raw_type + b"\r\nMIME-Version: 1.0\r\n\r\n"
                + self.rfile.read(length)
            )
            part = next((item for item in message.iter_parts() if item.get_filename()), None)
            if part is None:
                raise ValueError("请选择要导入的文件")
            return _safe_filename(part.get_filename()), part.get_payload(decode=True) or b""

        def _range_not_satisfiable(self, path: Path, size: int, *, attachment: bool) -> None:
            self.send_response(416)
            self.send_header("Content-Type", mimetypes.guess_type(path.name)[0] or "application/octet-stream")
            if attachment:
                self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(path.name)}")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Range", f"bytes */{size}")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def _send_file(self, path: Path, *, attachment: bool = False, head_only: bool = False) -> None:
            size = path.stat().st_size
            start, end, status = 0, size - 1, 200
            range_header = self.headers.get("Range")
            if (
                range_header is not None
                and range_header.startswith("bytes=")
                and "," not in range_header
            ):
                bounds = re.fullmatch(r"bytes=(\d*)-(\d*)", range_header.strip())
                if (
                    not bounds
                    or (not bounds[1] and not bounds[2])
                    or size == 0
                ):
                    self._range_not_satisfiable(path, size, attachment=attachment)
                    return
                try:
                    if bounds[1]:
                        start = int(bounds[1])
                        end = int(bounds[2]) if bounds[2] else size - 1
                        if start > end or start >= size:
                            self._range_not_satisfiable(path, size, attachment=attachment)
                            return
                        end = min(end, size - 1)
                    else:
                        suffix_length = int(bounds[2])
                        if suffix_length == 0:
                            self._range_not_satisfiable(path, size, attachment=attachment)
                            return
                        start = max(size - suffix_length, 0)
                        end = size - 1
                except ValueError:
                    self._range_not_satisfiable(path, size, attachment=attachment)
                    return
                status = 206

            content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            content_length = max(end - start + 1, 0)
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            if attachment:
                self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(path.name)}")
            self.send_header("Content-Length", str(content_length))
            self.send_header("Accept-Ranges", "bytes")
            if status == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.end_headers()
            if head_only or content_length == 0:
                return
            with path.open("rb") as source:
                source.seek(start)
                remaining = content_length
                while remaining:
                    chunk = source.read(min(1024 * 1024, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            try:
                if parsed.path in ("/region-blur.js", "/region-blur.css"):
                    suffix = ".js" if parsed.path.endswith(".js") else ".css"
                    module_path = package_dir / "static" / f"region_blur{suffix}"
                    body = module_path.read_bytes()
                    content_type = "application/javascript; charset=utf-8" if suffix == ".js" else "text/css; charset=utf-8"
                    self.send_response(200)
                    self.send_header("Content-Type", content_type)
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if parsed.path == "/aspect-crop.js":
                    module_path = package_dir.parent / "aspect_crop_ui" / "crop.js"
                    body = module_path.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/javascript; charset=utf-8")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if parsed.path in ("/", "/index.html"):
                    body = (static_dir / "index.html").read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if parsed.path == "/api/style-presets":
                    with state_lock:
                        presets = preset_store.list()
                        default_id = preset_store.default_id()
                    self._json({"presets": presets, "default_id": default_id})
                    return
                if parsed.path == "/api/caption-styles":
                    self._json({"styles": list_styles(), "fonts": available_fonts()})
                    return
                if parsed.path == "/api/subtitles/languages":
                    self._json({"languages": LANGUAGES})
                    return
                if parsed.path == "/api/audio-tracks":
                    video = self._video(parse_qs(parsed.query).get("video", [""])[0])
                    tracks = probe_audio_streams(video)
                    self._json({
                        "tracks": [
                            {
                                "index": track.index,
                                "label": " · ".join(
                                    value for value in (
                                        f"音轨 {track.index + 1}",
                                        track.title,
                                        "、".join(value for value in (
                                            track.language,
                                            track.codec.upper() if track.codec else None,
                                            f"{track.channels} 声道" if track.channels else None,
                                        ) if value),
                                    ) if value
                                ),
                            }
                            for track in tracks
                        ]
                    })
                    return
                if parsed.path == "/api/projects":
                    saved = []
                    with state_lock:
                        for path in project_state.glob("*.json"):
                            data = json.loads(path.read_text(encoding="utf-8"))
                            if not isinstance(data, dict):
                                continue
                            video_name = str(data.get("video", ""))
                            if not video_name or not (uploads / _safe_filename(video_name)).is_file():
                                continue
                            saved.append({
                                "video": video_name,
                                "name": _project_title(data.get("name"), Path(video_name).stem),
                                "url": f"/media/{quote(video_name)}",
                            })
                    saved.sort(key=lambda item: str(item["name"]).casefold())
                    self._json({"projects": saved})
                    return
                if parsed.path == "/api/project":
                    video_name = _safe_filename(parse_qs(parsed.query).get("video", [""])[0])
                    self._video(video_name)
                    with state_lock:
                        project = load_project(video_name)
                    self._json(project)
                    return
                if parsed.path.startswith("/media/"):
                    path = self._video(unquote(parsed.path.removeprefix("/media/")))
                    self._send_file(path)
                    return
                if parsed.path.startswith("/download/"):
                    parts = [unquote(part) for part in parsed.path.removeprefix("/download/").split("/")]
                    if not 1 <= len(parts) <= 2 or any(not part or part in {".", ".."} for part in parts):
                        self._json({"error": "导出文件不存在"}, 404)
                        return
                    path = projects.joinpath(*(_safe_filename(part) for part in parts)).resolve()
                    try:
                        relative = path.relative_to(projects.resolve())
                    except ValueError:
                        self._json({"error": "导出文件不存在"}, 404)
                        return
                    if len(relative.parts) != len(parts) or not path.is_file():
                        self._json({"error": "导出文件不存在"}, 404)
                        return
                    self._send_file(path, attachment=True)
                    return
                if parsed.path.startswith("/audio-preview/"):
                    name = _safe_filename(unquote(parsed.path.removeprefix("/audio-preview/")))
                    path = (projects / name).resolve()
                    if path.parent != projects.resolve() or path.suffix.lower() != ".m4a" or not path.is_file():
                        self._json({"error": "试听音频不存在"}, 404)
                        return
                    body = path.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", "audio/mp4")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if parsed.path.startswith("/preview/"):
                    name = _safe_filename(unquote(parsed.path.removeprefix("/preview/")))
                    path = (projects / name).resolve()
                    if path.parent != projects.resolve() or path.suffix.lower() != ".gif" or not path.is_file():
                        self._json({"error": "预览文件不存在"}, 404)
                        return
                    body = path.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", "image/gif")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if parsed.path.startswith("/preview-frame/"):
                    name = _safe_filename(unquote(parsed.path.removeprefix("/preview-frame/")))
                    path = (projects / name).resolve()
                    if path.parent != projects.resolve() or path.suffix.lower() != ".jpg" or not path.is_file():
                        self._json({"error": "预览帧不存在"}, 404)
                        return
                    body = path.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", "image/jpeg")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self._json({"error": "未找到页面"}, 404)
            except AudioDuckingError as error:
                self._json({"error": str(error)}, 400)
            except (ValueError, OSError) as error:
                self._json({"error": str(error)}, 404)

        def do_HEAD(self) -> None:
            parsed = urlparse(self.path)
            try:
                if parsed.path.startswith("/media/"):
                    path = self._video(unquote(parsed.path.removeprefix("/media/")))
                    self._send_file(path, head_only=True)
                    return
                if parsed.path.startswith("/download/"):
                    parts = [unquote(part) for part in parsed.path.removeprefix("/download/").split("/")]
                    if not 1 <= len(parts) <= 2 or any(not part or part in {".", ".."} for part in parts):
                        self.send_response(404)
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    path = projects.joinpath(*(_safe_filename(part) for part in parts)).resolve()
                    try:
                        relative = path.relative_to(projects.resolve())
                    except ValueError:
                        self.send_response(404)
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    if len(relative.parts) != len(parts) or not path.is_file():
                        self.send_response(404)
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    self._send_file(path, attachment=True, head_only=True)
                    return
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()
            except (ValueError, OSError):
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            try:
                if parsed.path == "/api/upload":
                    original_name, payload = self._multipart_file()
                    if Path(original_name).suffix.lower() not in _VIDEO_SUFFIXES:
                        raise ValueError("视频格式支持 MP4、MOV、MKV、WebM、AVI 和 M4V")
                    if not payload:
                        raise ValueError("视频文件为空")
                    stored_name = f"{secrets.token_hex(4)}_{original_name}"
                    (uploads / stored_name).write_bytes(payload)
                    self._json({"video": stored_name, "name": original_name, "url": f"/media/{quote(stored_name)}"})
                    return

                if parsed.path == "/api/audio/upload":
                    original_name, payload = self._multipart_file()
                    if Path(original_name).suffix.lower() not in _AUDIO_SUFFIXES:
                        raise ValueError("背景音乐格式支持 MP3、M4A、AAC、WAV、FLAC、OGG、Opus 和 WMA")
                    if not payload:
                        raise ValueError("背景音乐文件为空")
                    stored_name = f"{secrets.token_hex(4)}_{original_name}"
                    (music_uploads / stored_name).write_bytes(payload)
                    self._json({"music": stored_name, "name": original_name})
                    return

                if parsed.path == "/api/silence/detect":
                    data = self._body_json()
                    video = self._video(data.get("video"))
                    noise_db = _seconds(data.get("noise_db"), "音量阈值", -35.0)
                    min_duration = _seconds(data.get("min_duration"), "最短静音时长", 1.0)
                    keep_before = _seconds(data.get("keep_before"), "静音前保留时长", 0.15)
                    keep_after = _seconds(data.get("keep_after"), "静音后保留时长", 0.15)
                    if noise_db is not None and not -90 <= noise_db <= 0:
                        raise ValueError("音量阈值必须在 -90 到 0 dB 之间")
                    if min_duration is not None and not 0.1 <= min_duration <= 600:
                        raise ValueError("最短静音时长必须在 0.1 到 600 秒之间")
                    if keep_before < 0 or keep_after < 0:
                        raise ValueError("静音前后保留时长不能小于 0 秒")
                    detected = detect_silence(
                        video,
                        noise_db=-35.0 if noise_db is None else noise_db,
                        min_duration=1.0 if min_duration is None else min_duration,
                    )
                    duration = min(ffprobe_duration(video), audio_duration(video))
                    removable = trim_silence_segments(
                        [
                            {"start": item.start, "end": min(item.end, duration)}
                            for item in detected
                            if item.start < duration and min(item.end, duration) > item.start
                        ],
                        keep_before=keep_before,
                        keep_after=keep_after,
                    )
                    self._json({
                        "duration": duration,
                        "segments": [
                            {"start": item.start, "end": item.end, "duration": item.end - item.start}
                            for item in removable
                        ],
                    })
                    return

                if parsed.path == "/api/silence/export":
                    data = self._body_json()
                    video = self._video(data.get("video"))
                    duration = min(ffprobe_duration(video), audio_duration(video))
                    remove_segments = data.get("remove_segments", [])
                    if not isinstance(remove_segments, list):
                        raise TypeError("静音区间格式无效")
                    if len(remove_segments) > 1000:
                        raise ValueError("一次最多处理 1000 个静音区间")
                    keep_segments = select_keep_segments(duration, remove_segments)
                    if "secondary_segments" in data:
                        track = _bilingual_track(data)
                        cues = track.visible_cues(data.get("subtitle_mode", "bilingual"))
                    else:
                        cues = _segments(data.get("segments", []))
                    cues = _shifted(cues, _seconds(data.get("offset"), "字幕偏移", 0) or 0)
                    fade_in = _seconds(data.get("audio_fade_in"), "淡入时长", 0) or 0
                    fade_out = _seconds(data.get("audio_fade_out"), "淡出时长", 0) or 0
                    ducking_options: dict[str, object] = {}
                    music_options = _project_music(data)
                    music_file = self._music(music_options["music"])
                    voice_track = _audio_track_index(data.get("duck_voice_track"))
                    if voice_track is None and music_file is not None:
                        voice_track = 0
                    if voice_track is not None or music_file is not None:
                        audio_tracks = probe_audio_streams(video)
                        if music_file is None and len(audio_tracks) < 2:
                            raise ValueError("至少需要两条独立音轨，才能自动压低背景音乐")
                        if music_file is not None and not audio_tracks:
                            raise ValueError("视频中没有可用于自动压低的旁白音轨")
                        if voice_track >= len(audio_tracks):
                            raise ValueError("选择的旁白音轨不存在，请重新选择")
                        ducking = _project_ducking(data)
                        ducking_options = {
                            "duck_voice_track": voice_track,
                            "duck_amount_db": ducking["duck_amount_db"],
                            "duck_recovery_seconds": ducking["duck_recovery_seconds"],
                            "music_file": music_file,
                            "music_volume": music_options["music_volume"],
                            "music_fade_in": music_options["music_fade_in"],
                            "music_fade_out": music_options["music_fade_out"],
                        }
                    label = f"{video.stem}_静音剪辑"
                    output = _unique_path(projects, f"{label}_字幕成片" if cues else f"{label}_成片", ".mp4")
                    compacted = _unique_path(projects, f"{label}_无字幕", ".mp4")
                    try:
                        export_kept_segments(video, compacted, keep_segments)
                        render_video(
                            compacted,
                            _compact_subtitles(cues, keep_segments),
                            output,
                            font_size=int(data.get("font_size", 40)),
                            position=int(data.get("position", 8)),
                            burn_subtitles=bool(cues),
                            style=normalize_style(data["style"]) if "style" in data else None,
                            audio_fade_in=fade_in,
                            audio_fade_out=fade_out,
                            **ducking_options,
                        )
                    finally:
                        compacted.unlink(missing_ok=True)
                    self._json({
                        "name": output.name,
                        "url": f"/download/{quote(output.name)}",
                        "duration": ffprobe_duration(output),
                    })
                    return

                if parsed.path == "/api/audio-fade/preview":
                    data = self._body_json()
                    video = self._video(data.get("video"))
                    start = _seconds(data.get("start"), "裁剪起点")
                    end = _seconds(data.get("end"), "裁剪终点")
                    fade_in = _seconds(data.get("audio_fade_in"), "淡入时长", 0) or 0
                    fade_out = _seconds(data.get("audio_fade_out"), "淡出时长", 0) or 0
                    output = _unique_path(projects, f"{video.stem}_片段试听", ".m4a")
                    render_audio_preview(video, output, start, end, fade_in, fade_out)
                    self._json({"name": output.name, "url": f"/audio-preview/{quote(output.name)}"})
                    return

                if parsed.path == "/api/audio-ducking/preview":
                    data = self._body_json()
                    video = self._video(data.get("video"))
                    options = _project_ducking(data)
                    music_options = _project_music(data)
                    music_file = self._music(music_options["music"])
                    voice_track = options["duck_voice_track"]
                    if voice_track is None and music_file is not None:
                        voice_track = 0
                    if voice_track is None:
                        raise ValueError("请选择旁白音轨")
                    tracks = probe_audio_streams(video)
                    if music_file is None and len(tracks) < 2:
                        raise ValueError("至少需要两条独立音轨，才能自动压低背景音乐")
                    if voice_track >= len(tracks):
                        raise ValueError("选择的旁白音轨不存在，请重新选择")
                    start = _seconds(data.get("start"), "试听起点")
                    end = _seconds(data.get("end"), "试听终点")
                    output = _unique_path(projects, f"{video.stem}_自动压低试听", ".m4a")
                    render_audio_ducking_preview(
                        video,
                        output,
                        start=start,
                        end=end,
                        voice_track=voice_track,
                        music_tracks=(
                            None if music_file is not None
                            else [track.index for track in tracks if track.index != voice_track]
                        ),
                        amount_db=options["duck_amount_db"],
                        recovery_seconds=options["duck_recovery_seconds"],
                        music_file=music_file,
                        music_volume=music_options["music_volume"],
                        music_fade_in=music_options["music_fade_in"],
                        music_fade_out=music_options["music_fade_out"],
                    )
                    self._json({"name": output.name, "url": f"/audio-preview/{quote(output.name)}"})
                    return

                if parsed.path in ("/api/region-blur/preview", "/api/region-blur/export"):
                    data = self._body_json()
                    video = self._video(data.get("video"))
                    raw_regions = data.get("regions")
                    if not isinstance(raw_regions, list) or not 1 <= len(raw_regions) <= 5:
                        raise ValueError("请设置 1 到 5 个打码区域")
                    regions = []
                    for index, item in enumerate(raw_regions, 1):
                        if not isinstance(item, dict):
                            raise TypeError(f"第 {index} 个打码区域格式无效")
                        start = _seconds(item.get("start"), f"第 {index} 个区域开始时间")
                        end = _seconds(item.get("end"), f"第 {index} 个区域结束时间")
                        x = _seconds(item.get("x"), f"第 {index} 个区域横坐标")
                        y = _seconds(item.get("y"), f"第 {index} 个区域纵坐标")
                        width = _seconds(item.get("width"), f"第 {index} 个区域宽度")
                        height = _seconds(item.get("height"), f"第 {index} 个区域高度")
                        strength = _seconds(item.get("strength"), f"第 {index} 个区域模糊强度", 12)
                        if None in (start, end, x, y, width, height):
                            raise ValueError(f"第 {index} 个打码区域信息不完整")
                        regions.append(BlurRegion(
                            x=int(x), y=int(y), width=int(width), height=int(height),
                            start=start, end=end, strength=12 if strength is None else int(strength),
                        ))

                    if parsed.path.endswith("/preview"):
                        timestamp = _seconds(data.get("timestamp"), "预览时间点")
                        if timestamp is None:
                            raise ValueError("请选择预览时间点")
                        output = _unique_path(projects, f"{video.stem}_打码预览", ".jpg")
                        preview_region_blur(video, timestamp, regions, output)
                        self._json({"name": output.name, "url": f"/preview-frame/{quote(output.name)}"})
                    else:
                        output = _unique_path(projects, f"{video.stem}_区域模糊", ".mp4")
                        export_region_blur(video, regions, output)
                        self._json({"name": output.name, "url": f"/download/{quote(output.name)}"})
                    return

                if parsed.path == "/api/audio/info":
                    data = self._body_json()
                    video = self._video(data.get("video"))
                    if not probe_audio_streams(video):
                        self._json({"duration": None, "available": False})
                        return
                    duration = audio_duration(video)
                    self._json({"duration": duration, "available": True})
                    return

                if parsed.path == "/api/audio/export":
                    data = self._body_json()
                    video = self._video(data.get("video"))
                    selected_format = str(data.get("format", "")).lower()
                    suffix = {"wav": ".wav", "mp3": ".mp3", "aac": ".m4a"}.get(selected_format)
                    if suffix is None:
                        raise ValueError("音频格式请选择 WAV、MP3 或 AAC。")
                    output = _unique_path(projects, f"{video.stem}_音轨", suffix)
                    duration = audio_duration(video)
                    export_audio(video, output, format=selected_format)
                    self._json({
                        "name": output.name,
                        "url": f"/download/{quote(output.name)}",
                        "duration": duration,
                        "format": selected_format,
                    })
                    return

                if parsed.path == "/api/subtitles/import":
                    original_name, payload = self._multipart_file()
                    selected_format = Path(original_name).suffix.lower().removeprefix(".")
                    format_info = _SUBTITLE_FORMATS.get(selected_format)
                    if format_info is None:
                        raise ValueError("字幕文件必须使用 .srt 或 .vtt 格式")
                    suffix, read_subtitles, _, format_label = format_info
                    try:
                        content = payload.decode("utf-8-sig")
                    except UnicodeDecodeError as error:
                        raise ValueError(
                            f"{format_label} 编码错误：目前仅支持 UTF-8，请将文件另存为 UTF-8 后重试"
                        ) from error
                    if not content.strip():
                        raise ValueError(f"{format_label} 文件内容为空，请选择包含字幕内容的文件")
                    with tempfile.NamedTemporaryFile(suffix=suffix) as temporary:
                        temporary.write(content.encode("utf-8"))
                        temporary.flush()
                        try:
                            cues = read_subtitles(temporary.name)
                        except ValueError as error:
                            raise ValueError(f"{format_label} 格式错误：{error}") from error
                    if not cues:
                        raise ValueError(
                            f"{format_label} 文件中没有可用字幕内容，请检查字幕时间范围和文本"
                        )
                    quality_issues = []
                    for issue in check_subtitle_quality(cues):
                        item = asdict(issue)
                        cue = cues[issue.cue_index - 1]
                        item["cue_start"] = cue.start
                        item["cue_end"] = cue.end
                        if issue.related_cue_index is not None:
                            related_cue = cues[issue.related_cue_index - 1]
                            item["related_cue_start"] = related_cue.start
                            item["related_cue_end"] = related_cue.end
                        quality_issues.append(item)
                    self._json({
                        "name": original_name,
                        "format": selected_format,
                        "segments": [{"start": cue.start, "end": cue.end, "text": cue.text} for cue in cues],
                        "quality": {"issue_count": len(quality_issues), "issues": quality_issues},
                    })
                    return

                if parsed.path == "/api/subtitles/bilingual-overlap":
                    data = self._body_json()
                    primary = _segments(data.get("segments", []))
                    secondary = _segments(data.get("secondary_segments", []))
                    if not primary:
                        raise ValueError("主字幕中没有可用的非空字幕内容")
                    if not secondary:
                        raise ValueError("辅助字幕中没有可用的非空字幕内容")
                    source_name = data.get("source_name", "字幕")
                    if not isinstance(source_name, str):
                        raise TypeError("主字幕文件名格式无效")
                    source_stem = Path(source_name.replace("\\", "/")).stem
                    projected, unmatched_count = project_overlapping_cues(primary, secondary)
                    output = _unique_path(projects, f"{source_stem}_双语重叠", ".srt")
                    output.write_text(serialize_srt(projected), encoding="utf-8")
                    self._json({
                        "name": output.name,
                        "url": f"/download/{quote(output.name)}",
                        "unmatched_count": unmatched_count,
                        "count": len(projected),
                    })
                    return

                if parsed.path == "/api/subtitles/two-point-retiming":
                    data = self._body_json()
                    cues = [SubtitleCue(**cue) for cue in _project_segments(data.get("segments", []))]
                    if not cues:
                        raise ValueError("请先导入需要校正的字幕")
                    anchors = [
                        _seconds(data.get(key), label)
                        for key, label in (
                            ("source_a", "开头对白原时间"),
                            ("target_a", "开头对白实际时间"),
                            ("source_b", "结尾对白原时间"),
                            ("target_b", "结尾对白实际时间"),
                        )
                    ]
                    if any(value is None for value in anchors):
                        raise ValueError("请填写两个对白对齐点的原时间与实际时间")
                    corrected = apply_two_point_retiming(cues, *anchors)
                    self._json({
                        "segments": [asdict(cue) for cue in corrected],
                        "scale": TwoPointMapping(*anchors).scale,
                    })
                    return

                if parsed.path == "/api/subtitles/excerpt":
                    data = self._body_json()
                    start = parse_excerpt_time(data.get("start"), "截取开始时间")
                    end = parse_excerpt_time(data.get("end"), "截取结束时间")
                    cues = excerpt_cues(_segments(data.get("segments", [])), start, end)
                    source_name = _safe_filename(str(data.get("source_name") or "字幕.srt"), "字幕.srt")
                    source_stem = Path(source_name).stem or "字幕"
                    srt = serialize_srt(cues)
                    while True:
                        output = _unique_path(projects, f"{source_stem}_截取", ".srt")
                        try:
                            with output.open("x", encoding="utf-8") as stream:
                                stream.write(srt)
                            break
                        except FileExistsError:
                            continue
                    self._json({
                        "segments": [{"start": cue.start, "end": cue.end, "text": cue.text} for cue in cues],
                        "count": len(cues),
                        "duration": end - start,
                        "name": output.name,
                        "url": f"/download/{quote(output.name)}",
                        "srt": srt,
                    })
                    return

                if parsed.path == "/api/subtitles/readability":
                    data = self._body_json()
                    content = data.get("content")
                    if not isinstance(content, str):
                        raise ValueError("SRT 内容必须是文本")
                    max_chars = data.get("max_chars")
                    if isinstance(max_chars, bool) or not isinstance(max_chars, int) or max_chars <= 0:
                        raise ValueError("每行最大字符数必须是正整数")
                    srt, changed_lines = split_long_srt_lines(content, max_chars)
                    self._json({"srt": srt, "changed_lines": changed_lines})
                    return

                if parsed.path == "/api/subtitles/merge":
                    data = self._body_json()
                    raw_parts = data.get("parts")
                    if not isinstance(raw_parts, list):
                        raise TypeError("字幕分段列表格式无效")
                    if len(raw_parts) < 2:
                        raise ValueError("至少需要两份字幕才能合并")
                    parts = []
                    for index, part in enumerate(raw_parts, 1):
                        if not isinstance(part, dict):
                            raise TypeError(f"第 {index} 份字幕分段格式无效")
                        segments = _project_segments(part.get("segments", []))
                        cues = _segments(segments)
                        if not cues:
                            raise ValueError(f"第 {index} 份字幕不能为空")
                        offset = _seconds(part.get("offset"), f"第 {index} 份字幕偏移", 0.0)
                        parts.append((cues, offset))
                    merged = merge_srt_parts(parts)
                    if not merged:
                        raise ValueError("字幕偏移后没有可用字幕，请减小负偏移量或调整字幕时间")
                    srt = serialize_srt(merged)
                    source_name = _safe_filename(str(raw_parts[0].get("name") or "字幕.srt"), "字幕.srt")
                    source_stem = Path(source_name).stem or "字幕"
                    while True:
                        output = _unique_path(projects, f"{source_stem}_合并", ".srt")
                        try:
                            with output.open("x", encoding="utf-8") as stream:
                                stream.write(srt)
                            break
                        except FileExistsError:
                            continue
                    self._json({
                        "segments": [{"start": cue.start, "end": cue.end, "text": cue.text} for cue in merged],
                        "count": len(merged),
                        "name": output.name,
                        "url": f"/download/{quote(output.name)}",
                        "srt": srt,
                    })
                    return

                if parsed.path == "/api/subtitles/split-by-count":
                    data = self._body_json()
                    cues = _segments(data.get("segments", []))
                    if not cues:
                        raise ValueError("当前主字幕没有可拆分的条目")
                    cues_per_file = data.get("cues_per_file")
                    if isinstance(cues_per_file, bool) or not isinstance(cues_per_file, int):
                        raise ValueError("每份字幕条目数必须是正整数")
                    if cues_per_file <= 0:
                        raise ValueError("每份字幕条目数必须是正整数")
                    source_name = _safe_filename(str(data.get("source_name") or "字幕.srt"), "字幕.srt")
                    source_stem = Path(source_name).stem or "字幕"
                    groups = split_cues_by_count(cues, cues_per_file)
                    batch_id = secrets.token_hex(4)
                    output_dir = projects / batch_id
                    while output_dir.exists():
                        batch_id = secrets.token_hex(4)
                        output_dir = projects / batch_id
                    output_dir.mkdir()
                    files = []
                    for index, group in enumerate(groups, 1):
                        filename = _safe_filename(f"{source_stem}_分割_{index:03d}.srt")
                        write_srt(group, output_dir / filename)
                        files.append({
                            "name": filename,
                            "count": len(group),
                            "url": f"/download/{quote(batch_id, safe='')}/{quote(filename, safe='')}",
                        })
                    self._json({
                        "total_cues": len(cues),
                        "cues_per_file": cues_per_file,
                        "files": files,
                    })
                    return

                if parsed.path == "/api/subtitles/translate":
                    data = self._body_json()
                    if data.get("consent") is not True:
                        raise ValueError("请先确认将字幕文本发送至 MyMemory 在线翻译服务。")
                    primary = _project_segments(data.get("segments", []))
                    indices = [
                        index for index, cue in enumerate(primary)
                        if str(cue["text"]).strip()
                    ]
                    result = translate_cues(
                        [
                            SubtitleCue(primary[index]["start"], primary[index]["end"], primary[index]["text"])
                            for index in indices
                        ],
                        data.get("source_language"),
                        data.get("target_language"),
                    )
                    secondary = [
                        {"start": cue["start"], "end": cue["end"], "text": ""}
                        for cue in primary
                    ]
                    for index, text in zip(indices, result.translations):
                        secondary[index]["text"] = text
                    self._json({
                        "secondary_segments": secondary,
                        "pairs": {str(index): index for index in indices},
                        "source_language": result.source_language,
                        "target_language": result.target_language,
                    })
                    return

                if parsed.path == "/api/captions/search":
                    data = self._body_json()
                    query = data.get("query")
                    if not isinstance(query, str):
                        raise TypeError("搜索内容格式无效")
                    segments = _project_segments(data.get("segments", []))
                    matches = search_captions(segments, query)
                    self._json({"count": len(matches), "matches": matches})
                    return

                if parsed.path == "/api/bilingual/align":
                    data = self._body_json()
                    settings = _bilingual_settings(data)
                    track = _bilingual_track({**data, "pairs": settings["pairs"]})
                    self._json({
                        "pairs": settings["pairs"],
                        "conflicts": _bilingual_conflicts(data, track),
                    })
                    return

                if parsed.path in (
                    "/api/subtitles/replace/preview",
                    "/api/subtitles/replace/apply",
                ):
                    data = self._body_json()
                    find = data.get("old_text")
                    replace = data.get("new_text")
                    if not isinstance(find, str) or not find:
                        raise ValueError("查找内容不能为空")
                    if not isinstance(replace, str):
                        raise TypeError("替换内容格式无效")
                    segments = _project_segments(data.get("segments", []))
                    matches = preview_replacements(segments, find, replace)
                    if parsed.path.endswith("/preview"):
                        self._json({"matches": matches, "count": len(matches)})
                        return

                    selected_indices = data.get("selected_indices")
                    if not isinstance(selected_indices, list):
                        raise TypeError("请选择要替换的字幕")
                    if any(
                        isinstance(index, bool)
                        or not isinstance(index, int)
                        or not 0 <= index < len(segments)
                        for index in selected_indices
                    ):
                        raise ValueError("所选字幕已变化，请重新查找后再试")
                    updated, applied = apply_replacements(
                        segments, find, replace, selected_indices
                    )
                    self._json({"segments": updated, "applied": applied})
                    return

                if parsed.path == "/api/project":
                    data = self._body_json()
                    video_name = _safe_filename(str(data.get("video") or ""))
                    self._video(video_name)
                    with state_lock:
                        previous = load_project(video_name)
                        project = {
                            "video": video_name,
                            "name": _project_title(data.get("name", previous["name"]), Path(video_name).stem),
                            "segments": _project_segments(data.get("segments", [])),
                            **_bilingual_settings(data),
                            "chapters": _project_chapters(data.get("chapters", previous.get("chapters", []))),
                            "offset": _seconds(data.get("offset"), "字幕偏移", 0) or 0,
                            "style": normalize_style(data.get("style", DEFAULT_STYLE)),
                            "reframe": _project_reframe(data.get("reframe", previous["reframe"])),
                            **_project_ducking({
                                "duck_voice_track": data.get("duck_voice_track", previous.get("duck_voice_track")),
                                "duck_amount_db": data.get("duck_amount_db", previous.get("duck_amount_db")),
                                "duck_recovery_seconds": data.get(
                                    "duck_recovery_seconds", previous.get("duck_recovery_seconds")
                                ),
                            }),
                            **_project_music({
                                "music": data.get("music", previous.get("music")),
                                "music_name": data.get("music_name", previous.get("music_name")),
                                "music_volume": data.get("music_volume", previous.get("music_volume")),
                                "music_fade_in": data.get("music_fade_in", previous.get("music_fade_in")),
                                "music_fade_out": data.get("music_fade_out", previous.get("music_fade_out")),
                            }),
                        }
                        write_json(project_path(video_name), project)
                    self._json(project)
                    return

                if parsed.path == "/api/subtitle-chapters/generate":
                    data = self._body_json()
                    video = self._video(data.get("video"))
                    cues = _shifted(
                        _segments(data.get("segments", [])),
                        _seconds(data.get("offset"), "字幕偏移", 0) or 0,
                    )
                    markers = data.get("markers")
                    if markers is not None and not isinstance(markers, list):
                        raise TypeError("章节时间点列表格式无效")
                    duration = probe_video(video).duration
                    chapters = generate_segments(cues, duration, markers=markers)
                    self._json({
                        "chapters": [chapter.as_dict() for chapter in chapters],
                        "duration": duration,
                    })
                    return

                if parsed.path == "/api/subtitle-chapters/export":
                    data = self._body_json()
                    video = self._video(data.get("video"))
                    duration = probe_video(video).duration
                    chapters = normalize_segments(data.get("chapters", []), duration)
                    cues = _shifted(
                        _segments(data.get("segments", [])),
                        _seconds(data.get("offset"), "字幕偏移", 0) or 0,
                    )
                    batch_id = secrets.token_hex(4)
                    output_dir = projects / batch_id
                    results = export_segments(
                        video,
                        chapters,
                        cues,
                        output_dir,
                        style=normalize_style(data["style"]) if "style" in data else None,
                    )
                    files = []
                    for item in results:
                        video_path = Path(str(item["video"]))
                        subtitle_path = Path(str(item["subtitle"]))
                        segment_start = float(item["start"])
                        segment_end = float(item["end"])
                        files.append({
                            "name": video_path.name,
                            "url": f"/download/{quote(batch_id, safe='')}/{quote(video_path.name, safe='')}",
                            "subtitle_name": subtitle_path.name,
                            "subtitle_url": f"/download/{quote(batch_id, safe='')}/{quote(subtitle_path.name, safe='')}",
                            "start": segment_start,
                            "end": segment_end,
                            "duration": segment_end - segment_start,
                        })
                    self._json({"files": files})
                    return

                if parsed.path in ("/api/transcript-montage/export", "/api/transcript-montage/preview"):
                    data = self._body_json()
                    video = self._video(data.get("video"))
                    rows = _project_segments(data.get("segments"))
                    selected_indices = data.get("selected_indices")
                    if not isinstance(selected_indices, list) or not selected_indices:
                        raise ValueError("请先勾选要保留的字幕片段")
                    offset = _seconds(data.get("offset"), "字幕偏移", 0) or 0
                    cues = [
                        {"start": row["start"] + offset, "end": row["end"] + offset, "text": str(row["text"])}
                        for row in rows
                    ]
                    pre_roll = _seconds(data.get("pre_roll"), "片段前保留", 0) or 0
                    post_roll = _seconds(data.get("post_roll"), "片段后保留", 0) or 0
                    if parsed.path.endswith("/preview"):
                        output = _unique_path(projects, f"{video.stem}_字幕精华烧录预览", ".jpg")
                        preview = preview_montage(
                            video, cues, selected_indices, output,
                            pre_roll=pre_roll, post_roll=post_roll,
                            style=data.get("style"), font_path=data.get("font_path"),
                        )
                        self._json({
                            "preview": {"name": output.name, "url": f"/preview-frame/{quote(output.name)}"},
                            "time": preview.time,
                            "text": preview.text,
                        })
                        return
                    burn_subtitles = data.get("burn_subtitles", False)
                    if not isinstance(burn_subtitles, bool):
                        raise ValueError("字幕烧录选项必须是布尔值。")
                    output = _unique_path(projects, f"{video.stem}_字幕精华", ".mp4")
                    subtitle = output.with_suffix(".srt")
                    burned_output = (
                        _unique_path(projects, f"{video.stem}_字幕精华_烧录字幕", ".mp4")
                        if burn_subtitles else None
                    )
                    plan = export_montage(
                        video,
                        cues,
                        selected_indices,
                        output,
                        subtitle,
                        pre_roll=pre_roll,
                        post_roll=post_roll,
                        burn_subtitles=burn_subtitles,
                        burned_output_video=burned_output,
                        style=data.get("style"),
                        font_path=data.get("font_path"),
                    )
                    result = {
                        "duration": plan.duration,
                        "video": {"name": output.name, "url": f"/download/{quote(output.name)}"},
                        "subtitle": {"name": subtitle.name, "url": f"/download/{quote(subtitle.name)}"},
                        "segments": [
                            {"start": segment.start, "end": segment.end, "output_start": segment.output_start}
                            for segment in plan.segments
                        ],
                        "subtitle_count": len(plan.subtitles),
                    }
                    if burned_output is not None:
                        result["burned_video"] = {
                            "name": burned_output.name, "url": f"/download/{quote(burned_output.name)}",
                        }
                    self._json(result)
                    return

                if parsed.path == "/api/quote-clips/export":
                    data = self._body_json()
                    video = self._video(data.get("video"))
                    duration = ffprobe_duration(video)
                    offset = _seconds(data.get("offset"), "字幕偏移", 0) or 0
                    raw_segments = data.get("segments")
                    raw_clips = data.get("clips")
                    if not isinstance(raw_clips, list) or not raw_clips:
                        raise ValueError("请先添加要导出的字幕片段")
                    if len(raw_clips) > 100:
                        raise ValueError("一次最多导出 100 个字幕片段")
                    subtitle_range = data.get("subtitle_range")
                    if subtitle_range is not None:
                        if not isinstance(subtitle_range, dict) or not isinstance(raw_segments, list):
                            raise TypeError("字幕序号范围格式无效")
                        first = subtitle_range.get("start")
                        last = subtitle_range.get("end")
                        if (
                            type(first) is not int or type(last) is not int
                            or first < 1 or last < first or last > len(raw_segments)
                        ):
                            raise ValueError("字幕序号须为从 1 开始、包含首尾的有效连续范围")
                        if len(raw_clips) != 1 or not isinstance(raw_clips[0], dict):
                            raise ValueError("按字幕序号截取时只能导出一个连续片段")
                        raw_segments = raw_segments[first - 1:last]
                        selected_cues = _segments(raw_segments)
                        if not selected_cues:
                            raise ValueError("所选范围内没有有效字幕")
                        raw_clips = [{
                            **raw_clips[0],
                            "start": raw_segments[0]["start"],
                            "end": raw_segments[-1]["end"],
                        }]
                    source_cues = _shifted(_segments(raw_segments), offset)
                    clips = []
                    for index, value in enumerate(raw_clips, 1):
                        if not isinstance(value, dict):
                            raise TypeError(f"第 {index} 个片段格式无效")
                        start = _seconds(value.get("start"), f"第 {index} 个片段起点")
                        end = _seconds(value.get("end"), f"第 {index} 个片段终点")
                        if start is None or end is None or start < 0 or end <= start:
                            raise ValueError(f"第 {index} 个片段时间范围无效")
                        source_start = max(0.0, start + offset)
                        source_end = end + offset
                        if source_end <= source_start:
                            raise ValueError(f"第 {index} 个片段偏移后没有有效时长")
                        if source_end > duration:
                            raise ValueError(f"第 {index} 个片段超出视频时长")
                        name = _project_title(value.get("name"), f"片段 {index:02d}")
                        clips.append(Segment(name, source_start, source_end))

                    batch_id = secrets.token_hex(4)
                    output_dir = projects / batch_id
                    with tempfile.TemporaryDirectory(prefix=".quote-clips-", dir=projects) as staging:
                        exported = export_quote_clips(
                            video,
                            clips,
                            source_cues,
                            staging,
                            style=normalize_style(data["style"]) if "style" in data else None,
                        )
                        Path(staging).rename(output_dir)
                    files = []
                    for item in exported:
                        video_path = Path(str(item["video"]))
                        subtitle_path = Path(str(item["subtitle"]))
                        start = float(item["start"])
                        end = float(item["end"])
                        files.append({
                            "name": video_path.name,
                            "url": f"/download/{quote(batch_id, safe='')}/{quote(video_path.name, safe='')}",
                            "subtitle_name": subtitle_path.name,
                            "subtitle_url": f"/download/{quote(batch_id, safe='')}/{quote(subtitle_path.name, safe='')}",
                            "start": start,
                            "end": end,
                            "duration": end - start,
                        })
                    self._json({"files": files})
                    return

                if parsed.path == "/api/style-presets":
                    data = self._body_json()
                    with state_lock:
                        preset = preset_store.save(data.get("name"), data.get("style", DEFAULT_STYLE))
                        presets = preset_store.list()
                        default_id = preset_store.default_id()
                    self._json({"preset": preset, "presets": presets, "default_id": default_id}, 201)
                    return

                if parsed.path == "/api/gif-export":
                    data = self._body_json()
                    from ..gif_export_ui import create_gif_export

                    result = create_gif_export(self._video(data.get("video")), projects, root, data)
                    self._json(result)
                    return

                if parsed.path == "/api/reframe/analyze":
                    data = self._body_json()
                    video = self._video(data.get("video"))
                    ratio = data.get("aspect_ratio")
                    if ratio not in ASPECT_RATIOS:
                        raise ValueError("输出比例请选择 9:16、1:1 或保留原比例")
                    info = probe_video(video)
                    trajectory = subject_trajectory(video)
                    self._json({
                        "source_width": info.width,
                        "source_height": info.height,
                        "duration": info.duration,
                        "points": [
                            {"time": point.time, "x": point.x, "y": point.y}
                            for point in trajectory.points
                        ],
                    })
                    return

                if parsed.path in ("/api/crop/info", "/api/reframe/info"):
                    data = self._body_json()
                    video = self._video(data.get("video"))
                    ratio = data.get("aspect_ratio")
                    if parsed.path == "/api/reframe/info" and ratio not in ASPECT_RATIOS:
                        raise ValueError("输出比例请选择 9:16、1:1 或保留原比例")
                    info = probe_video(video)
                    calculate_geometry = (
                        calculate_reframe
                        if parsed.path == "/api/reframe/info"
                        else calculate_crop
                    )
                    crop = calculate_geometry(
                        info.width,
                        info.height,
                        ratio,
                        _percent(data.get("horizontal"), "水平位置", 50),
                        _percent(data.get("vertical"), "垂直位置", 50),
                    )
                    self._json({
                        "source_width": info.width,
                        "source_height": info.height,
                        "duration": info.duration,
                        "x": crop.x,
                        "y": crop.y,
                        "crop_width": crop.width,
                        "crop_height": crop.height,
                        "output_width": crop.width,
                        "output_height": crop.height,
                    })
                    return

                if parsed.path in ("/api/crop/export", "/api/reframe/export"):
                    data = self._body_json()
                    video = self._video(data.get("video"))
                    ratio = data.get("aspect_ratio")
                    if parsed.path == "/api/reframe/export" and ratio not in ASPECT_RATIOS:
                        raise ValueError("输出比例请选择 9:16、1:1 或保留原比例")
                    cues = _shifted(
                        _segments(data.get("segments", [])),
                        _seconds(data.get("offset"), "字幕偏移", 0) or 0,
                    )
                    start = _seconds(data.get("start"), "裁剪起点")
                    end = _seconds(data.get("end"), "裁剪终点")
                    if start is not None and start < 0:
                        raise ValueError("裁剪起点不能小于 0")
                    if end is not None and end <= (start or 0):
                        raise ValueError("裁剪终点必须晚于起点")
                    output_stem = (
                        f"{video.stem}_竖屏短视频"
                        if parsed.path == "/api/reframe/export"
                        else f"{video.stem}_裁切成片"
                    )
                    output = _unique_path(projects, output_stem, ".mp4")
                    export_operation = (
                        export_reframe
                        if parsed.path == "/api/reframe/export"
                        else export_crop
                    )
                    auto_follow = parsed.path == "/api/reframe/export" and (
                        data.get("auto_follow") is True or data.get("mode") == "auto"
                    )
                    reframe_options = {}
                    if parsed.path == "/api/reframe/export":
                        reframe_options = {
                            "mode": "crop" if auto_follow else str(data.get("mode", "crop")),
                            "trajectory": subject_trajectory(video) if auto_follow else None,
                        }
                    export_operation(
                        video,
                        output,
                        ratio,
                        horizontal=_percent(data.get("horizontal"), "水平位置", 50),
                        vertical=_percent(data.get("vertical"), "垂直位置", 50),
                        **reframe_options,
                        subtitles=cues,
                        start=start,
                        end=end,
                        font_size=int(data.get("font_size", 40)),
                        position=int(data.get("position", 8)),
                        burn_subtitles=bool(cues),
                        style=normalize_style(data["style"]) if "style" in data else None,
                    )
                    result_info = probe_video(output)
                    self._json({
                        "name": output.name,
                        "url": f"/download/{quote(output.name)}",
                        "width": result_info.width,
                        "height": result_info.height,
                        "duration": result_info.duration,
                    })
                    return

                data = self._body_json()
                if parsed.path in ("/api/subtitles/export", "/api/video/export"):
                    video = self._video(data.get("video"))
                    duration = ffprobe_duration(video)
                    if "secondary_segments" in data:
                        track = _bilingual_track(data)
                        mode = data.get("subtitle_mode", "bilingual")
                        cues = track.visible_cues(mode)
                        if mode == "bilingual" and track.secondary:
                            conflicts = _bilingual_conflicts(data, track)
                            if conflicts:
                                self._json({
                                    "error": "存在时间对齐冲突，已取消导出；请先修正冲突后重试。",
                                    "code": "alignment_conflicts",
                                    "conflicts": conflicts,
                                }, 409)
                                return
                            unmatched = [row for row in track.rows if not row.matched]
                            if unmatched:
                                self._json({
                                    "error": "存在未匹配字幕，已取消双语导出；请先完成逐条匹配。",
                                    "code": "unmatched_segments",
                                    "unmatched": [
                                        {
                                            "primary_index": (
                                                row.primary_index + 1
                                                if row.primary_index is not None
                                                else None
                                            ),
                                            "secondary_index": (
                                                row.secondary_index + 1
                                                if row.secondary_index is not None
                                                else None
                                            ),
                                        }
                                        for row in unmatched
                                    ],
                                }, 409)
                                return
                    else:
                        cues = _segments(data.get("segments"))
                    offset = _seconds(data.get("offset"), "字幕偏移", 0) or 0
                    offset_scope = data.get("offset_scope", "all")
                    if offset_scope == "selected":
                        selected_indexes = data.get("offset_indexes")
                        if not isinstance(selected_indexes, list):
                            raise TypeError("指定字幕偏移的条目索引格式无效")
                        cues = shift_selected_cues(cues, offset, selected_indexes)
                    elif offset_scope == "all":
                        cues = _shifted(cues, offset)
                    else:
                        raise ValueError("字幕偏移范围请选择全部字幕或指定字幕")
                    if cues:
                        _validate_cues_within_duration(cues, duration)
                    start = _seconds(data.get("start"), "裁剪起点")
                    end = _seconds(data.get("end"), "裁剪终点")
                    _validate_export_range(start, end, duration)
                    if parsed.path == "/api/subtitles/export" and not cues:
                        raise ValueError("至少需要一条有文字内容的字幕")
                    fade_in = _seconds(data.get("audio_fade_in"), "淡入时长", 0) or 0
                    fade_out = _seconds(data.get("audio_fade_out"), "淡出时长", 0) or 0
                    ducking_options: dict[str, object] = {}
                    music_options = _project_music(data)
                    music_file = self._music(music_options["music"])
                    voice_track = _audio_track_index(data.get("duck_voice_track"))
                    if voice_track is None and music_file is not None:
                        voice_track = 0
                    if voice_track is not None or music_file is not None:
                        audio_tracks = probe_audio_streams(video)
                        if music_file is None and len(audio_tracks) < 2:
                            raise ValueError("至少需要两条独立音轨，才能自动压低背景音乐")
                        if music_file is not None and not audio_tracks:
                            raise ValueError("视频中没有可用于自动压低的旁白音轨")
                        if voice_track >= len(audio_tracks):
                            raise ValueError("选择的旁白音轨不存在，请重新选择")
                        ducking = _project_ducking(data)
                        ducking_options = {
                            "duck_voice_track": voice_track,
                            "duck_amount_db": ducking["duck_amount_db"],
                            "duck_recovery_seconds": ducking["duck_recovery_seconds"],
                            "music_file": music_file,
                            "music_volume": music_options["music_volume"],
                            "music_fade_in": music_options["music_fade_in"],
                            "music_fade_out": music_options["music_fade_out"],
                        }
                    if start is not None and start < 0:
                        raise ValueError("裁剪起点不能小于 0")
                    if end is not None and end <= (start or 0):
                        raise ValueError("裁剪终点必须晚于起点")

                    if parsed.path == "/api/subtitles/export":
                        selected_format = str(data.get("format", "srt")).strip().lower()
                        format_info = _SUBTITLE_FORMATS.get(selected_format)
                        if format_info is None:
                            raise ValueError("字幕格式请选择 SRT 或 WebVTT。")
                        clipped_cues = _clip_to_srt(cues, start, end)
                        if not clipped_cues:
                            raise ValueError("裁剪后没有可用字幕，请调整裁剪范围或字幕时间。")
                        suffix, _, write_subtitles, _ = format_info
                        output = _unique_path(projects, f"{video.stem}_字幕", suffix)
                        write_subtitles(clipped_cues, output)
                        self._json({
                            "name": output.name,
                            "url": f"/download/{quote(output.name)}",
                            "format": selected_format,
                        })
                        return

                    output_label = f"{video.stem}_字幕成片" if cues else f"{video.stem}_视频成片"
                    output = _unique_path(projects, output_label, ".mp4")
                    if "style" in data:
                        render_video(
                            video,
                            cues,
                            output,
                            start=start,
                            end=end,
                            burn_subtitles=bool(cues),
                            style=normalize_style(data["style"]),
                            audio_fade_in=fade_in,
                            audio_fade_out=fade_out,
                            **ducking_options,
                        )
                    else:
                        render_video(
                            video,
                            cues,
                            output,
                            start=start,
                            end=end,
                            font_size=int(data.get("font_size", 40)),
                            position=int(data.get("position", 8)),
                            burn_subtitles=bool(cues),
                            audio_fade_in=fade_in,
                            audio_fade_out=fade_out,
                            **ducking_options,
                        )
                    self._json({"name": output.name, "url": f"/download/{quote(output.name)}"})
                    return

                self._json({"error": "未找到接口"}, 404)
            except (VideoError, AudioExportError, AudioFadeError, AudioDuckingError, MontageError) as error:
                self._json({"error": str(error)}, 400)
            except (TypeError, ValueError, KeyError, IndexError, json.JSONDecodeError, UnicodeDecodeError) as error:
                self._json({"error": str(error)}, 400)
            except Exception as error:  # noqa: BLE001
                self._json({"error": str(error)}, 500)

        def do_PATCH(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path == "/api/style-presets":
                try:
                    data = self._body_json()
                    default_id = data.get("default_id")
                    if default_id is not None and not isinstance(default_id, str):
                        raise TypeError("默认字幕样式预设编号格式无效")
                    with state_lock:
                        preset_store.set_default(default_id)
                        presets = preset_store.list()
                    self._json({"presets": presets, "default_id": default_id})
                except (TypeError, ValueError, KeyError, json.JSONDecodeError, UnicodeDecodeError) as error:
                    self._json({"error": str(error)}, 400)
                except Exception as error:  # noqa: BLE001
                    self._json({"error": str(error)}, 500)
                return
            prefix = "/api/style-presets/"
            if not parsed.path.startswith(prefix):
                self._json({"error": "未找到接口"}, 404)
                return
            preset_id = unquote(parsed.path.removeprefix(prefix))
            try:
                data = self._body_json()
                with state_lock:
                    preset = preset_store.rename(preset_id, data.get("name"))
                    presets = preset_store.list()
                    default_id = preset_store.default_id()
                self._json({"preset": preset, "presets": presets, "default_id": default_id})
            except ValueError as error:
                if str(error) == "字幕样式预设不存在":
                    self._json({"error": str(error)}, 404)
                else:
                    self._json({"error": str(error)}, 400)
            except (TypeError, ValueError, KeyError, json.JSONDecodeError, UnicodeDecodeError) as error:
                self._json({"error": str(error)}, 400)
            except Exception as error:  # noqa: BLE001
                self._json({"error": str(error)}, 500)

        def do_DELETE(self) -> None:
            parsed = urlparse(self.path)
            prefix = "/api/style-presets/"
            if not parsed.path.startswith(prefix):
                self._json({"error": "未找到接口"}, 404)
                return
            preset_id = unquote(parsed.path.removeprefix(prefix))
            try:
                with state_lock:
                    remaining = preset_store.delete(preset_id)
                    default_id = preset_store.default_id()
                self._json({"presets": remaining, "default_id": default_id})
            except ValueError as error:
                if str(error) == "字幕样式预设不存在":
                    self._json({"error": str(error)}, 404)
                else:
                    self._json({"error": str(error)}, 400)
            except (TypeError, ValueError, KeyError, json.JSONDecodeError, UnicodeDecodeError) as error:
                self._json({"error": str(error)}, 400)
            except Exception as error:  # noqa: BLE001
                self._json({"error": str(error)}, 500)

        def log_message(self, format: str, *args: object) -> None:
            print(f"[CaptionCut] {format % args}")

    class WebServer(ThreadingHTTPServer):
        daemon_threads = True

    server = WebServer((host, port), Handler)
    print(f"字幕剪辑台已启动：http://{host}:{server.server_port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
