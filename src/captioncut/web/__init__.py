"""为本机浏览器提供字幕编辑与视频导出接口。"""

from __future__ import annotations

import json
import math
import mimetypes
import re
import secrets
import tempfile
from email.parser import BytesParser
from email.policy import default
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlparse

from ..subtitles import SubtitleCue, clip_cues, read_srt, shift_cues, write_srt
from ..video.render import VideoError, render_video
from ..aspect_crop import calculate_crop, export_crop, probe_video

_VIDEO_SUFFIXES = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}
_SRT_SUFFIXES = {".srt"}


def _safe_filename(value: str, fallback: str = "文件") -> str:
    """只保留用户可见的文件名部分，去掉路径和不安全字符。"""
    name = Path(value.replace("\\", "/")).name
    name = re.sub(r"[^\w.()\-\u4e00-\u9fff]+", "_", name, flags=re.UNICODE).strip("._")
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


def serve(host: str = "127.0.0.1", port: int = 8765, workspace: str | Path | None = None) -> None:
    """启动本地字幕编辑网页，项目文件写入工作区而不改动源素材。"""
    package_dir = Path(__file__).parent
    static_dir = package_dir / "static"
    root = Path(workspace or Path.cwd() / ".captioncut").expanduser().resolve()
    uploads = root / "uploads"
    projects = root / "projects"
    uploads.mkdir(parents=True, exist_ok=True)
    projects.mkdir(parents=True, exist_ok=True)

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
                    name = _safe_filename(unquote(parsed.path.removeprefix("/download/")))
                    path = (projects / name).resolve()
                    if path.parent != projects.resolve() or not path.is_file():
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

                if parsed.path == "/api/gif-export":
                    data = self._body_json()
                    from ..gif_export_ui import create_gif_export

                    result = create_gif_export(self._video(data.get("video")), projects, root, data)
                    self._json(result)
                    return

                if parsed.path == "/api/crop/info":
                    data = self._body_json()
                    video = self._video(data.get("video"))
                    ratio = data.get("aspect_ratio")
                    info = probe_video(video)
                    crop = calculate_crop(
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

                if parsed.path == "/api/crop/export":
                    data = self._body_json()
                    video = self._video(data.get("video"))
                    ratio = data.get("aspect_ratio")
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
                    output = _unique_path(projects, f"{video.stem}_裁切成片", ".mp4")
                    export_crop(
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
                    )
                    result_info = probe_video(output)
                    self._json({
                        "name": output.name,
                        "url": f"/download/{quote(output.name)}",
                        "width": result_info.width,
                        "height": result_info.height,
                    })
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
            except VideoError as error:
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
