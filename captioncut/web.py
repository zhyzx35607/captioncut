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


_TIMESTAMP = re.compile(
    r"(\d{2}):(\d{2}):(\d{2})[,.](\d{3})\s*-->\s*"
    r"(\d{2}):(\d{2}):(\d{2})[,.](\d{3})"
)


def _parse_srt(path: Path) -> list[dict[str, object]]:
    content = path.read_text(encoding="utf-8-sig")
    blocks = re.split(r"\r?\n\s*\r?\n", content.strip()) if content.strip() else []
    segments: list[dict[str, object]] = []
    for block in blocks:
        lines = block.splitlines()
        match = next((_TIMESTAMP.search(line) for line in lines if _TIMESTAMP.search(line)), None)
        if match is None:
            continue
        values = [int(value) for value in match.groups()]
        start = values[0] * 3600 + values[1] * 60 + values[2] + values[3] / 1000
        end = values[4] * 3600 + values[5] * 60 + values[6] + values[7] / 1000
        time_line = next(i for i, line in enumerate(lines) if _TIMESTAMP.search(line))
        segments.append({"start": start, "end": end, "text": "\n".join(lines[time_line + 1 :])})
    return segments


def _write_srt(segments: list[dict[str, object]], path: Path) -> None:
    def stamp(value: object) -> str:
        milliseconds = max(0, round(float(value) * 1000))
        hours, remainder = divmod(milliseconds, 3_600_000)
        minutes, remainder = divmod(remainder, 60_000)
        seconds, milliseconds = divmod(remainder, 1000)
        return f"{hours:02}:{minutes:02}:{seconds:02},{milliseconds:03}"

    blocks = []
    for index, item in enumerate(segments, 1):
        blocks.append(
            f"{index}\n{stamp(item['start'])} --> {stamp(item['end'])}\n{str(item['text'])}"
        )
    path.write_text("\n\n".join(blocks) + ("\n" if blocks else ""), encoding="utf-8")


def _safe_filename(value: str, fallback: str = "video") -> str:
    name = Path(value.replace("\\", "/")).name
    name = re.sub(r"[^\w.()\-\u4e00-\u9fff]+", "_", name, flags=re.UNICODE).strip("._")
    return name or fallback


def serve(host: str = "127.0.0.1", port: int = 8765, workspace: str | Path | None = None) -> None:
    """启动本地字幕编辑网页。"""
    package_dir = Path(__file__).parent
    static_dir = package_dir / "static"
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
            return json.loads(self.rfile.read(length) or b"{}")

        def _video(self, name: object) -> Path:
            safe = _safe_filename(str(name or ""))
            path = (uploads / safe).resolve()
            if path.parent != uploads.resolve() or not path.is_file():
                raise ValueError("请先上传视频文件")
            return path

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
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
                start, end = 0, size - 1
                status = 200
                if range_header and range_header.startswith("bytes=") and "," not in range_header:
                    bounds = range_header[6:].split("-", 1)
                    if bounds[0]:
                        start = int(bounds[0])
                    if len(bounds) > 1 and bounds[1]:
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
                    self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                self.end_headers()
                self.wfile.write(body)
                return
            if parsed.path.startswith("/download/"):
                name = _safe_filename(unquote(parsed.path.removeprefix("/download/")))
                path = (projects / name).resolve()
                if path.parent != projects.resolve() or not path.is_file():
                    self._json({"error": "文件不存在"}, 404)
                    return
                body = path.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", mimetypes.guess_type(path.name)[0] or "application/octet-stream")
                self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(path.name)}")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if parsed.path.startswith("/preview/"):
                name = _safe_filename(unquote(parsed.path.removeprefix("/preview/")))
                path = (projects / name).resolve()
                if path.parent != projects.resolve() or not path.is_file():
                    self._json({"error": "文件不存在"}, 404)
                    return
                body = path.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", mimetypes.guess_type(path.name)[0] or "application/octet-stream")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
                return
            self._json({"error": "未找到页面"}, 404)

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            try:
                if parsed.path == "/api/upload":
                    length = int(self.headers.get("Content-Length", "0"))
                    payload = self.rfile.read(length)
                    content_type = self.headers.get("Content-Type", "")
                    message = BytesParser(policy=default).parsebytes(
                        b"Content-Type: " + content_type.encode("ascii") + b"\r\nMIME-Version: 1.0\r\n\r\n" + payload
                    )
                    part = next((item for item in message.iter_parts() if item.get_filename()), None)
                    if part is None:
                        raise ValueError("请选择视频文件")
                    filename = _safe_filename(part.get_filename())
                    if Path(filename).suffix.lower() not in {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}:
                        raise ValueError("视频格式支持 MP4、MOV、MKV、WebM、AVI 和 M4V")
                    path = uploads / filename
                    path.write_bytes(part.get_payload(decode=True) or b"")
                    self._json({"video": filename, "url": f"/media/{filename}"})
                    return

                data = self._body_json()
                if parsed.path == "/api/transcribe":
                    from .pipeline import transcribe_video

                    video = self._video(data.get("video"))
                    output = projects / f"{video.stem}.srt"
                    transcribe_video(
                        video,
                        output,
                        model=str(data.get("model") or "base"),
                        language=str(data["language"]) if data.get("language") else None,
                        device=str(data.get("device") or "cpu"),
                    )
                    self._json({"video": video.name, "subtitle": output.name, "segments": _parse_srt(output)})
                    return
                if parsed.path == "/api/export":
                    from .pipeline import export_video

                    video = self._video(data.get("video"))
                    segments = data.get("segments")
                    if not isinstance(segments, list) or not segments:
                        raise ValueError("字幕列表不能为空")
                    subtitle = projects / f"{secrets.token_hex(6)}.srt"
                    _write_srt(segments, subtitle)
                    start = float(data["start"]) if data.get("start") not in (None, "") else None
                    end = float(data["end"]) if data.get("end") not in (None, "") else None
                    output = projects / f"{_safe_filename(video.stem)}_字幕成片.mp4"
                    try:
                        export_video(video, subtitle, output, start=start, end=end, burn_subtitles=True)
                    finally:
                        subtitle.unlink(missing_ok=True)
                    self._json({"output": str(output.relative_to(root)), "url": f"/download/{output.name}"})
                    return
                if parsed.path == "/api/gif-export":
                    from .gif_export_ui import create_gif_export

                    video = self._video(data.get("video"))
                    result = create_gif_export(video, projects, root, data)
                    self._json(result)
                    return
                self._json({"error": "未找到接口"}, 404)
            except (ValueError, KeyError, json.JSONDecodeError) as error:
                self._json({"error": str(error)}, 400)
            except Exception as error:
                self._json({"error": str(error)}, 500)

        def log_message(self, format: str, *args: object) -> None:
            print(f"[CaptionCut] {format % args}")

    class WebServer(ThreadingHTTPServer):
        daemon_threads = True

    server = WebServer((host, port), Handler)
    print(f"本地视频工作台已启动：http://{host}:{server.server_port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
