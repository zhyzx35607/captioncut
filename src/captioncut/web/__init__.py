"""本地字幕编辑器的轻量 HTTP 入口。"""

from __future__ import annotations

import json
import mimetypes
import re
import secrets
from email.parser import BytesParser
from email.policy import default
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlparse


def _safe_filename(value: str, fallback: str = "video") -> str:
    name = Path(value.replace("\\", "/")).name
    name = re.sub(r"[^\w.()\-\u4e00-\u9fff]+", "_", name, flags=re.UNICODE).strip("._")
    return name or fallback


def _uploaded_file(payload: bytes, content_type: str):
    message = BytesParser(policy=default).parsebytes(
        b"Content-Type: " + content_type.encode("ascii")
        + b"\r\nMIME-Version: 1.0\r\n\r\n" + payload
    )
    return next((part for part in message.iter_parts() if part.get_filename()), None)


def _cues_from_json(data: object):
    from ..subtitles import SubtitleCue

    if not isinstance(data, list) or not data:
        raise ValueError("字幕列表不能为空")
    cues = []
    for item in data:
        if not isinstance(item, dict):
            raise ValueError("字幕条目格式无效")
        try:
            cues.append(SubtitleCue(float(item["start"]), float(item["end"]), str(item["text"])))
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError("字幕条目需要有效的开始时间、结束时间和文本") from error
    return cues


def serve(host: str = "127.0.0.1", port: int = 8765, workspace: str | Path | None = None) -> None:
    """启动本地字幕编辑网页。"""
    static_dir = Path(__file__).parent / "static"
    root = Path(workspace or Path.cwd() / ".captioncut").resolve()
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
            data = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(data, dict):
                raise ValueError("请求内容格式无效")
            return data

        def _video(self, name: object) -> Path:
            safe = _safe_filename(str(name or ""))
            path = (uploads / safe).resolve()
            if path.parent != uploads.resolve() or not path.is_file():
                raise ValueError("请先上传视频文件")
            return path

        def _download(self, filename: str) -> None:
            name = _safe_filename(filename)
            path = (projects / name).resolve()
            if path.parent != projects.resolve() or not path.is_file():
                self._json({"error": "文件不存在"}, 404)
                return
            body = path.read_bytes()
            content_type = "application/x-subrip; charset=utf-8" if path.suffix.lower() == ".srt" else "video/mp4"
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(path.name)}")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _media(self, filename: str) -> None:
            path = self._video(unquote(filename))
            size = path.stat().st_size
            range_header = self.headers.get("Range", "")
            start, end, status = 0, size - 1, 200
            if range_header.startswith("bytes=") and "," not in range_header:
                bounds = range_header[6:].split("-", 1)
                if bounds[0]:
                    start = int(bounds[0])
                elif len(bounds) > 1 and bounds[1]:
                    start = max(size - int(bounds[1]), 0)
                if len(bounds) > 1 and bounds[1] and bounds[0]:
                    end = int(bounds[1])
                if start > end or start >= size:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.end_headers()
                    return
                end = min(end, size - 1)
                status = 206
            with path.open("rb") as media:
                media.seek(start)
                body = media.read(end - start + 1)
            self.send_response(status)
            self.send_header("Content-Type", mimetypes.guess_type(path.name)[0] or "application/octet-stream")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Accept-Ranges", "bytes")
            if status == 206:
                self.send_header("Content-Range", f"bytes {start}-{start + len(body) - 1}/{size}")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            try:
                if parsed.path in ("/", "/index.html"):
                    body = (static_dir / "index.html").read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if parsed.path.startswith("/media/"):
                    self._media(parsed.path.removeprefix("/media/"))
                    return
                if parsed.path.startswith("/download/"):
                    self._download(unquote(parsed.path.removeprefix("/download/")))
                    return
                self._json({"error": "未找到页面"}, 404)
            except (OSError, ValueError) as error:
                self._json({"error": str(error)}, 400)

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            try:
                if parsed.path in ("/api/upload", "/api/subtitles"):
                    length = int(self.headers.get("Content-Length", "0"))
                    part = _uploaded_file(self.rfile.read(length), self.headers.get("Content-Type", ""))
                    if part is None:
                        raise ValueError("请选择文件")
                    filename = _safe_filename(part.get_filename())
                    suffix = Path(filename).suffix.lower()
                    content = part.get_payload(decode=True) or b""
                    if parsed.path == "/api/upload":
                        if suffix not in {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}:
                            raise ValueError("视频格式支持 MP4、MOV、MKV、WebM、AVI 和 M4V")
                        path = uploads / filename
                        path.write_bytes(content)
                        self._json({"video": filename, "url": f"/media/{quote(filename)}"})
                        return
                    if suffix != ".srt":
                        raise ValueError("字幕文件请使用 SRT 格式")
                    from ..subtitles import read_srt

                    temporary = projects / f"{secrets.token_hex(8)}.srt"
                    try:
                        temporary.write_bytes(content)
                        cues = read_srt(temporary)
                    finally:
                        temporary.unlink(missing_ok=True)
                    self._json({
                        "subtitle": filename,
                        "segments": [{"start": cue.start, "end": cue.end, "text": cue.text} for cue in cues],
                    })
                    return

                data = self._body_json()
                if parsed.path == "/api/export-srt":
                    from ..subtitles import clip_cues, shift_cues, write_srt

                    video = self._video(data.get("video"))
                    cues = _cues_from_json(data.get("segments"))
                    offset = float(data.get("subtitle_offset") or 0)
                    start = float(data["start"]) if data.get("start") not in (None, "") else 0.0
                    end = float(data["end"]) if data.get("end") not in (None, "") else None
                    adjusted = clip_cues(shift_cues(cues, offset), start, end)
                    output = projects / f"{_safe_filename(video.stem)}_剪辑字幕.srt"
                    write_srt(adjusted, output)
                    self._json({"output": str(output.relative_to(root)), "url": f"/download/{quote(output.name)}"})
                    return

                if parsed.path == "/api/export":
                    from ..video import export_video
                    from ..subtitles import write_srt

                    video = self._video(data.get("video"))
                    cues = _cues_from_json(data.get("segments"))
                    subtitle = projects / f".captioncut-{secrets.token_hex(8)}.srt"
                    output = projects / f"{_safe_filename(video.stem)}_字幕成片.mp4"
                    write_srt(cues, subtitle)
                    try:
                        export_video(
                            video,
                            subtitle,
                            output,
                            start=float(data["start"]) if data.get("start") not in (None, "") else None,
                            end=float(data["end"]) if data.get("end") not in (None, "") else None,
                            font_size=int(data.get("font_size") or 32),
                            position=str(data.get("position") or "bottom"),
                            subtitle_offset=float(data.get("subtitle_offset") or 0),
                        )
                    finally:
                        subtitle.unlink(missing_ok=True)
                    self._json({"output": str(output.relative_to(root)), "url": f"/download/{quote(output.name)}"})
                    return

                self._json({"error": "未找到接口"}, 404)
            except (ValueError, KeyError, TypeError, json.JSONDecodeError) as error:
                self._json({"error": str(error)}, 400)
            except Exception as error:
                self._json({"error": str(error)}, 500)

        def log_message(self, format: str, *args: object) -> None:
            print(f"[CaptionCut] {format % args}")

    class WebServer(ThreadingHTTPServer):
        daemon_threads = True

    server = WebServer((host, port), Handler)
    print(f"字幕编辑器已启动：http://{host}:{server.server_port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
