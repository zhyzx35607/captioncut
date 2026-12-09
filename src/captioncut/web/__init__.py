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
import zipfile
from email.parser import BytesParser
from email.policy import default
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

from ..audio_export import AudioExportError, audio_duration, export_audio
from ..subtitle_chapters import (
    Segment,
    clip_segment_cues,
    export_segments,
    generate_segments,
    normalize_segments,
    segments_from_chapters,
    segments_from_points,
)
from ..subtitle_styles import DEFAULT_STYLE, normalize_style
from ..subtitles import SubtitleCue, clip_cues, read_srt, shift_cues, write_srt
from ..vertical_reframe import (
    ASPECT_RATIOS,
    calculate_crop,
    calculate_reframe,
    export_crop,
    export_reframe,
    probe_video,
)
from ..video.render import VideoError, ffprobe_duration, render_video

_VIDEO_SUFFIXES = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}
_SRT_SUFFIXES = {".srt"}


def _safe_filename(value: str, fallback: str = "文件") -> str:
    """只保留用户可见的文件名部分，去掉路径和不安全字符。"""
    name = Path(value.replace("\\", "/")).name
    name = re.sub(r"[^\w.()\-\u4e00-\u9fff]+", "_", name, flags=re.UNICODE).strip("._")
    name = name.encode("utf-8")[:180].decode("utf-8", errors="ignore").strip("._")
    return name or fallback


def _unique_path(directory: Path, stem: str, suffix: str) -> Path:
    return directory / f"{_safe_filename(stem)}_{secrets.token_hex(4)}{suffix}"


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
    return shift_cues(cues, offset)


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


def _preset_name(value: object) -> str:
    name = re.sub(r"[\x00-\x1f\x7f]", "", str(value or "")).strip()
    if not name or len(name) > 48:
        raise ValueError("预设名称不能为空且不能超过 48 个字符")
    return name


def serve(host: str = "127.0.0.1", port: int = 8765, workspace: str | Path | None = None) -> None:
    """启动本地字幕编辑网页，项目文件写入工作区而不改动源素材。"""
    package_dir = Path(__file__).parent
    static_dir = package_dir / "static"
    root = Path(workspace or Path.cwd() / ".captioncut").expanduser().resolve()
    uploads = root / "uploads"
    projects = root / "projects"
    project_state = root / "project_state"
    uploads.mkdir(parents=True, exist_ok=True)
    projects.mkdir(parents=True, exist_ok=True)
    project_state.mkdir(parents=True, exist_ok=True)
    state_lock = threading.Lock()

    def write_json(path: Path, value: object) -> None:
        temporary = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
        try:
            temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)

    def read_presets() -> list[dict[str, object]]:
        path = root / "subtitle-style-presets.json"
        if not path.is_file():
            return []
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("presets"), list):
            raise TypeError("样式预设文件格式无效")
        return data["presets"]

    def project_path(video_name: str) -> Path:
        key = hashlib.sha256(video_name.encode("utf-8")).hexdigest()
        return project_state / f"{key}.json"

    def load_project(video_name: str) -> dict[str, object]:
        path = project_path(video_name)
        if not path.is_file():
            return {
                "video": video_name,
                "name": Path(video_name).stem,
                "segments": [],
                "chapters": [],
                "offset": 0,
                "style": dict(DEFAULT_STYLE),
            }
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("video") != video_name:
            raise ValueError("项目文件格式无效")
        return {
            "video": video_name,
            "name": _project_title(data.get("name"), Path(video_name).stem),
            "segments": _project_segments(data.get("segments", [])),
            "chapters": _project_chapters(data.get("chapters", [])),
            "offset": _seconds(data.get("offset"), "字幕偏移", 0) or 0,
            "style": normalize_style(data.get("style", DEFAULT_STYLE)),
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

        def _send_file(self, path: Path) -> None:
            body = path.read_bytes()
            content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(path.name)}")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            try:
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
                        presets = read_presets()
                    self._json({
                        "presets": [
                            {"id": str(item["id"]), "name": str(item["name"]), "style": normalize_style(item["style"])}
                            for item in presets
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
                    size = path.stat().st_size
                    range_header = self.headers.get("Range")
                    start, end, status = 0, size - 1, 200
                    if range_header and range_header.startswith("bytes=") and "," not in range_header:
                        bounds = re.fullmatch(r"bytes=(\d*)-(\d*)", range_header.strip())
                        if not bounds or (not bounds[1] and not bounds[2]) or size == 0:
                            self.send_response(416)
                            self.send_header("Content-Range", f"bytes */{size}")
                            self.end_headers()
                            return
                        if bounds[1]:
                            start = int(bounds[1])
                            end = int(bounds[2]) if bounds[2] else size - 1
                            if start > end or start >= size:
                                self.send_response(416)
                                self.send_header("Content-Range", f"bytes */{size}")
                                self.end_headers()
                                return
                            end = min(end, size - 1)
                        else:
                            suffix_length = int(bounds[2])
                            if suffix_length == 0:
                                self.send_response(416)
                                self.send_header("Content-Range", f"bytes */{size}")
                                self.end_headers()
                                return
                            start = max(size - suffix_length, 0)
                            end = size - 1
                        status = 206
                    with path.open("rb") as media:
                        media.seek(start)
                        body = media.read(end - start + 1)
                    self.send_response(status)
                    self.send_header("Content-Type", mimetypes.guess_type(path.name)[0] or "application/octet-stream")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Accept-Ranges", "bytes")
                    if status == 206:
                        self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                    self.end_headers()
                    self.wfile.write(body)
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
                    self._send_file(path)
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
                self._json({"error": "未找到页面"}, 404)
            except (ValueError, OSError) as error:
                self._json({"error": str(error)}, 404)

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

                if parsed.path == "/api/audio/info":
                    data = self._body_json()
                    duration = audio_duration(self._video(data.get("video")))
                    self._json({"duration": duration})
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
                    if Path(original_name).suffix.lower() not in _SRT_SUFFIXES:
                        raise ValueError("字幕文件必须使用 .srt 格式")
                    with tempfile.NamedTemporaryFile(suffix=".srt") as temporary:
                        temporary.write(payload)
                        temporary.flush()
                        cues = read_srt(temporary.name)
                    if not cues:
                        raise ValueError("SRT 文件中没有可用字幕")
                    self._json({
                        "name": original_name,
                        "segments": [{"start": cue.start, "end": cue.end, "text": cue.text} for cue in cues],
                    })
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
                            "chapters": _project_chapters(data.get("chapters", previous.get("chapters", []))),
                            "offset": _seconds(data.get("offset"), "字幕偏移", 0) or 0,
                            "style": normalize_style(data.get("style", DEFAULT_STYLE)),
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

                if parsed.path == "/api/style-presets":
                    data = self._body_json()
                    name = _preset_name(data.get("name"))
                    style = normalize_style(data.get("style", DEFAULT_STYLE))
                    with state_lock:
                        presets = read_presets()
                        if any(str(item.get("name", "")).casefold() == name.casefold() for item in presets):
                            raise ValueError("已存在同名字幕样式预设")
                        preset = {"id": secrets.token_hex(6), "name": name, "style": style}
                        presets.append(preset)
                        write_json(root / "subtitle-style-presets.json", {"presets": presets})
                    self._json({"preset": preset, "presets": presets}, 201)
                    return

                if parsed.path == "/api/gif-export":
                    data = self._body_json()
                    from ..gif_export_ui import create_gif_export

                    result = create_gif_export(self._video(data.get("video")), projects, root, data)
                    self._json(result)
                    return

                if parsed.path in ("/api/crop/info", "/api/reframe/info"):
                    data = self._body_json()
                    video = self._video(data.get("video"))
                    ratio = data.get("aspect_ratio")
                    if parsed.path == "/api/reframe/info" and ratio not in ASPECT_RATIOS:
                        raise ValueError("竖屏比例请选择 9:16、4:5 或 3:4")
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
                        raise ValueError("竖屏比例请选择 9:16、4:5 或 3:4")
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
                    export_operation(
                        video,
                        output,
                        ratio,
                        horizontal=_percent(data.get("horizontal"), "水平位置", 50),
                        vertical=_percent(data.get("vertical"), "垂直位置", 50),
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

                if parsed.path == "/api/subtitle-chapters/generate":
                    data = self._body_json()
                    video = self._video(data.get("video"))
                    cues = _shifted(
                        _segments(data.get("subtitles", [])),
                        _seconds(data.get("offset"), "字幕偏移", 0) or 0,
                    )
                    duration = ffprobe_duration(video)
                    mode = data.get("mode")
                    if mode == "chapters":
                        pattern = data.get("pattern")
                        if pattern is not None and not isinstance(pattern, str):
                            raise ValueError("章节正则必须是文本")
                        generated = segments_from_chapters(cues, duration, pattern=pattern or None)
                    elif mode == "points":
                        points = data.get("points")
                        if not isinstance(points, list):
                            raise TypeError("切分时间点必须是列表")
                        generated = segments_from_points(cues, duration, points)
                    else:
                        raise ValueError("片段生成方式请选择 chapters 或 points")
                    self._json({
                        "segments": [
                            {"title": segment.title, "start": segment.start, "end": segment.end}
                            for segment in generated
                        ]
                    })
                    return

                if parsed.path == "/api/subtitle-chapters/export":
                    data = self._body_json()
                    video = self._video(data.get("video"))
                    cues = _shifted(
                        _segments(data.get("subtitles", [])),
                        _seconds(data.get("offset"), "字幕偏移", 0) or 0,
                    )
                    values = data.get("segments")
                    if not isinstance(values, list) or not values:
                        raise ValueError("至少需要一个待导出的片段")
                    duration = ffprobe_duration(video)
                    export_items = []
                    for index, value in enumerate(values, 1):
                        if not isinstance(value, dict):
                            raise TypeError(f"第 {index} 个片段格式无效")
                        title = _project_title(value.get("title"), "")
                        if not title or not _safe_filename(title, ""):
                            raise ValueError(f"第 {index} 个片段名称不能为空")
                        start = _seconds(value.get("start"), f"第 {index} 个片段起点")
                        end = _seconds(value.get("end"), f"第 {index} 个片段终点")
                        if start is None or end is None:
                            raise ValueError(f"第 {index} 个片段缺少起止时间")
                        segment = Segment(title, start, end)
                        if segment.end > duration + 0.001:
                            raise ValueError(f"第 {index} 个片段终点超过视频时长 {duration:.3f} 秒")
                        export_items.append(segment)

                    style = normalize_style(data.get("style", DEFAULT_STYLE))
                    archive = _unique_path(projects, f"{video.stem}_字幕片段", ".zip")
                    with tempfile.TemporaryDirectory(prefix="subtitle-chapters-", dir=projects) as temporary:
                        temporary_dir = Path(temporary)
                        archive_staging = temporary_dir / "片段导出.zip"
                        used_names: set[str] = set()
                        with zipfile.ZipFile(archive_staging, "w", compression=zipfile.ZIP_STORED) as bundle:
                            for index, segment in enumerate(export_items, 1):
                                base_stem = _safe_filename(segment.title, f"片段_{index:02d}")
                                stem = base_stem
                                occurrence = 2
                                while stem in used_names:
                                    stem = f"{base_stem}_{occurrence}"
                                    occurrence += 1
                                used_names.add(stem)
                                video_output = temporary_dir / f"{stem}.mp4"
                                subtitle_output = temporary_dir / f"{stem}.srt"
                                render_video(
                                    video,
                                    cues,
                                    video_output,
                                    start=segment.start,
                                    end=segment.end,
                                    style=style,
                                )
                                write_srt(clip_segment_cues(cues, segment), subtitle_output)
                                bundle.write(video_output, arcname=video_output.name)
                                bundle.write(subtitle_output, arcname=subtitle_output.name)
                        archive_staging.replace(archive)

                    self._json({"name": archive.name, "url": f"/download/{quote(archive.name)}"})
                    return

                data = self._body_json()
                if parsed.path in ("/api/subtitles/export", "/api/video/export"):
                    video = self._video(data.get("video"))
                    cues = _shifted(_segments(data.get("segments")), _seconds(data.get("offset"), "字幕偏移", 0) or 0)
                    if not cues:
                        raise ValueError("至少需要一条有文字内容的字幕")
                    start = _seconds(data.get("start"), "裁剪起点")
                    end = _seconds(data.get("end"), "裁剪终点")
                    if start is not None and start < 0:
                        raise ValueError("裁剪起点不能小于 0")
                    if end is not None and end <= (start or 0):
                        raise ValueError("裁剪终点必须晚于起点")

                    if parsed.path == "/api/subtitles/export":
                        output = _unique_path(projects, f"{video.stem}_字幕", ".srt")
                        write_srt(_clip_to_srt(cues, start, end), output)
                        self._json({"name": output.name, "url": f"/download/{quote(output.name)}"})
                        return

                    output = _unique_path(projects, f"{video.stem}_字幕成片", ".mp4")
                    if "style" in data:
                        render_video(video, cues, output, start=start, end=end, style=normalize_style(data["style"]))
                    else:
                        render_video(
                            video,
                            cues,
                            output,
                            start=start,
                            end=end,
                            font_size=int(data.get("font_size", 40)),
                            position=int(data.get("position", 8)),
                            burn_subtitles=True,
                        )
                    self._json({"name": output.name, "url": f"/download/{quote(output.name)}"})
                    return

                self._json({"error": "未找到接口"}, 404)
            except (VideoError, AudioExportError) as error:
                self._json({"error": str(error)}, 400)
            except (TypeError, ValueError, KeyError, json.JSONDecodeError, UnicodeDecodeError) as error:
                self._json({"error": str(error)}, 400)
            except Exception as error:  # noqa: BLE001
                self._json({"error": str(error)}, 500)

        def do_PATCH(self) -> None:
            parsed = urlparse(self.path)
            prefix = "/api/style-presets/"
            if not parsed.path.startswith(prefix):
                self._json({"error": "未找到接口"}, 404)
                return
            preset_id = unquote(parsed.path.removeprefix(prefix))
            try:
                data = self._body_json()
                name = _preset_name(data.get("name"))
                with state_lock:
                    presets = read_presets()
                    preset = next((item for item in presets if item.get("id") == preset_id), None)
                    if preset is None:
                        self._json({"error": "字幕样式预设不存在"}, 404)
                        return
                    if any(item is not preset and str(item.get("name", "")).casefold() == name.casefold() for item in presets):
                        raise ValueError("已存在同名字幕样式预设")
                    preset["name"] = name
                    write_json(root / "subtitle-style-presets.json", {"presets": presets})
                self._json({"preset": preset, "presets": presets})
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
                    presets = read_presets()
                    remaining = [item for item in presets if item.get("id") != preset_id]
                    if len(remaining) == len(presets):
                        self._json({"error": "字幕样式预设不存在"}, 404)
                        return
                    write_json(root / "subtitle-style-presets.json", {"presets": remaining})
                self._json({"presets": remaining})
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
