from __future__ import annotations

import copy
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

import pytest

from captioncut.subtitle_styles import DEFAULT_STYLE
from captioncut.subtitles import parse_srt
from captioncut.transcript_montage import create_plan


ROOT = Path(__file__).resolve().parents[1]
WIDTH = 320
HEIGHT = 180
SOURCE_SUBTITLES = (
    "1\n00:00:00,300 --> 00:00:00,800\n首段字幕\n\n"
    "2\n00:00:01,150 --> 00:00:01,450\n未选字幕\n\n"
    "3\n00:00:02,000 --> 00:00:02,500\n末段字幕\n"
)


@dataclass
class _Editor:
    base_url: str
    workspace: Path
    video: str
    segments: list[dict[str, object]]
    original_files: dict[Path, bytes]

    def post(self, endpoint: str, payload: dict, status: int = 200) -> dict:
        request = urllib.request.Request(
            self.base_url + endpoint,
            json.dumps(payload).encode("utf-8"),
            {"Content-Type": "application/json"},
        )
        try:
            response = urllib.request.urlopen(request, timeout=60)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            result = json.load(response)
            assert response.status == status, result
            return result

    def fetch(self, url: str) -> bytes:
        with urllib.request.urlopen(self.base_url + url, timeout=15) as response:
            return response.read()

    def payload(self, **overrides: object) -> dict:
        return {
            "video": self.video,
            "segments": copy.deepcopy(self.segments),
            "selected_indices": [2, 0],
            "offset": 0.1,
            "pre_roll": 0.1,
            "post_roll": 0.1,
            "style": DEFAULT_STYLE | {"font_size": 26, "position_y": 50},
        } | overrides

    def assert_originals_unchanged(self) -> None:
        for path, contents in self.original_files.items():
            assert path.read_bytes() == contents, path


def _upload(base_url: str, endpoint: str, path: Path, content_type: str) -> dict:
    boundary = "CaptionCutMontageBurnRegression"
    body = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
        f'filename="{path.name}"\r\nContent-Type: {content_type}\r\n\r\n'
    ).encode("utf-8") + path.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
    request = urllib.request.Request(
        base_url + endpoint,
        body,
        {"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    with urllib.request.urlopen(request, timeout=15) as response:
        return json.load(response)


@pytest.fixture(scope="module")
def editor(tmp_path_factory: pytest.TempPathFactory):
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("需要本机 FFmpeg 和 ffprobe")
    root = tmp_path_factory.mktemp("montage-burn")
    source = root / "源视频.mp4"
    subtitles = root / "原始字幕.srt"
    subtitles.write_text(SOURCE_SUBTITLES, encoding="utf-8")
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", f"color=c=0x263746:s={WIDTH}x{HEIGHT}:r=25:d=3",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=3",
            "-c:v", "libx264", "-threads", "1", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-shortest", str(source),
        ],
        check=True, capture_output=True, timeout=30,
    )
    workspace = root / "workspace"
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    base_url = f"http://127.0.0.1:{port}"
    with (root / "server.log").open("w", encoding="utf-8") as log:
        server = subprocess.Popen(
            [
                sys.executable, "-m", "captioncut", "serve",
                "--port", str(port), "--workspace", str(workspace),
            ],
            cwd=root,
            env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
            stdout=log, stderr=subprocess.STDOUT,
        )
        try:
            deadline = time.monotonic() + 10
            while True:
                assert server.poll() is None, (root / "server.log").read_text()
                try:
                    urllib.request.urlopen(base_url + "/", timeout=1).close()
                    break
                except (OSError, urllib.error.URLError):
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(0.05)
            video = _upload(base_url, "/api/upload", source, "video/mp4")["video"]
            imported = _upload(base_url, "/api/subtitles/import", subtitles, "application/x-subrip")
            client = _Editor(base_url, workspace, video, imported["segments"], {})
            client.post("/api/project", {"video": video, "segments": client.segments})
            originals = [source, subtitles, workspace / "uploads" / video]
            originals.extend((workspace / "project_state").glob("*.json"))
            client.original_files = {path: path.read_bytes() for path in originals}
            yield client
        finally:
            server.terminate()
            server.wait(timeout=10)


@pytest.fixture(scope="module")
def chinese_font() -> Path:
    candidates = [
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"),
        Path("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"),
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    pytest.skip("需要中文字体，例如 fonts-noto-cjk")


def _download(editor: _Editor, item: dict, directory: Path) -> Path:
    output = directory / item["name"]
    output.write_bytes(editor.fetch(item["url"]))
    return output


def _metadata(video: Path) -> dict:
    result = subprocess.run(
        [
            "ffprobe", "-v", "error", "-show_entries",
            "format=duration:stream=codec_type", "-of", "json", str(video),
        ],
        check=True, capture_output=True, text=True, timeout=15,
    )
    return json.loads(result.stdout)


def _decoded_audio_samples(video: Path) -> list[float]:
    decoded = subprocess.check_output(
        [
            "ffmpeg", "-v", "error", "-i", str(video), "-map", "0:a:0", "-vn",
            "-ac", "1", "-ar", "48000", "-f", "f32le", "pipe:1",
        ],
        timeout=15,
    )
    return [sample for (sample,) in struct.iter_unpack("<f", decoded)]


def _frame(path: Path, timestamp: float = 0) -> bytes:
    seek = ["-ss", str(timestamp)] if timestamp else []
    result = subprocess.run(
        [
            "ffmpeg", "-v", "error", *seek, "-i", str(path),
            "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1",
        ],
        check=True, capture_output=True, timeout=15,
    )
    assert len(result.stdout) == WIDTH * HEIGHT * 3
    return result.stdout


def _bright_pixels(frame: bytes) -> set[int]:
    return {
        index // 3
        for index in range(0, len(frame), 3)
        if min(frame[index:index + 3]) > 180
    }


def _assert_remapped_subtitles(editor: _Editor, result: dict):
    cues = parse_srt(editor.fetch(result["subtitle"]["url"]).decode("utf-8"))
    assert [cue.text for cue in cues] == ["首段字幕", "末段字幕"]
    assert [cue.start for cue in cues] == pytest.approx([0.1, 0.8])
    assert [cue.end for cue in cues] == pytest.approx([0.6, 1.3])
    assert result["duration"] == pytest.approx(1.4)
    assert [segment["start"] for segment in result["segments"]] == pytest.approx([0.3, 2.0])
    assert [segment["output_start"] for segment in result["segments"]] == pytest.approx([0, 0.7])
    return cues


def test_plan_keeps_source_cues_unchanged_when_reordering_and_rebasing() -> None:
    cues = [
        {"start": cue.start, "end": cue.end, "text": cue.text}
        for cue in parse_srt(SOURCE_SUBTITLES)
    ]
    original = copy.deepcopy(cues)
    shifted = [{**cue, "start": cue["start"] + 0.1, "end": cue["end"] + 0.1} for cue in cues]

    plan = create_plan(shifted, [2, 0], 3, pre_roll=0.1, post_roll=0.1)

    assert cues == original
    assert [cue.text for cue in plan.subtitles] == ["首段字幕", "末段字幕"]
    assert [cue.start for cue in plan.subtitles] == pytest.approx([0.1, 0.8])
    assert plan.duration == pytest.approx(1.4)


@pytest.mark.parametrize("burn_subtitles", [None, False])
def test_unburned_montage_does_not_require_a_font(
    editor: _Editor, tmp_path: Path, burn_subtitles: bool | None,
) -> None:
    payload = editor.payload(font_path=str(tmp_path / "不存在的字体.ttf"))
    if burn_subtitles is not None:
        payload["burn_subtitles"] = burn_subtitles

    result = editor.post("/api/transcript-montage/export", payload)

    assert not result.get("burned_video")
    _assert_remapped_subtitles(editor, result)
    output = _download(editor, result["video"], tmp_path)
    assert len(_bright_pixels(_frame(output, 0.35))) < 10
    editor.assert_originals_unchanged()


def test_burned_montage_preserves_clean_video_and_original_subtitles(
    editor: _Editor, chinese_font: Path, tmp_path: Path,
) -> None:
    result = editor.post(
        "/api/transcript-montage/export",
        editor.payload(burn_subtitles=True, font_path=str(chinese_font)),
    )

    _assert_remapped_subtitles(editor, result)
    assert result["video"]["url"] != result["burned_video"]["url"]
    clean = _download(editor, result["video"], tmp_path)
    burned = _download(editor, result["burned_video"], tmp_path)
    for output in (clean, burned):
        metadata = _metadata(output)
        assert float(metadata["format"]["duration"]) == pytest.approx(1.4, abs=0.12)
        assert any(stream["codec_type"] == "audio" for stream in metadata["streams"])
        subprocess.run(
            ["ffmpeg", "-v", "error", "-xerror", "-i", str(output), "-f", "null", "-"],
            check=True, capture_output=True, timeout=15,
        )
    assert len(_bright_pixels(_frame(clean, 0.35))) < 10
    assert len(_bright_pixels(_frame(burned, 0.35))) > 20
    assert len(_bright_pixels(_frame(burned, 1.05))) > 20
    assert len(_bright_pixels(_frame(burned, 0.02))) < 10
    clean_audio = _decoded_audio_samples(clean)
    burned_audio = _decoded_audio_samples(burned)
    assert abs(len(clean_audio) - len(burned_audio)) <= 1024
    assert max(abs(left - right) for left, right in zip(clean_audio, burned_audio)) < 0.02
    editor.assert_originals_unchanged()


@pytest.mark.parametrize("operation", ["export", "preview"])
def test_missing_font_reports_chinese_error_without_overwriting_sources(
    editor: _Editor, tmp_path: Path, operation: str,
) -> None:
    result = editor.post(
        f"/api/transcript-montage/{operation}",
        editor.payload(burn_subtitles=True, font_path=str(tmp_path / "不存在的字体.ttf")),
        status=400,
    )

    assert "字体" in result["error"]
    assert any(word in result["error"] for word in ("不存在", "无法", "无效", "读取", "文件"))
    editor.assert_originals_unchanged()


def test_preview_matches_burned_export_on_the_remapped_timeline(
    editor: _Editor, chinese_font: Path, tmp_path: Path,
) -> None:
    payload = editor.payload(burn_subtitles=True, font_path=str(chinese_font))
    preview = editor.post("/api/transcript-montage/preview", payload)
    result = editor.post("/api/transcript-montage/export", payload)

    cues = _assert_remapped_subtitles(editor, result)
    timestamp = float(preview["time"])
    active = [cue for cue in cues if cue.start <= timestamp < cue.end]
    assert active and preview["text"] in [cue.text for cue in active]
    image = _download(editor, preview["preview"], tmp_path)
    burned = _download(editor, result["burned_video"], tmp_path)
    preview_pixels = _bright_pixels(_frame(image))
    exported_pixels = _bright_pixels(_frame(burned, timestamp))
    assert len(preview_pixels) > 20
    assert len(preview_pixels & exported_pixels) / len(preview_pixels | exported_pixels) > 0.65
    editor.assert_originals_unchanged()
