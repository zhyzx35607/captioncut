from __future__ import annotations

import hashlib
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from captioncut.vertical_reframe import export_reframe, probe_video


ROOT = Path(__file__).resolve().parents[1]


def _post_json(url: str, value: dict[str, object]) -> dict[str, object]:
    request = urllib.request.Request(
        url,
        data=json.dumps(value).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read())


def _frame(path: Path, timestamp: float = 0.7) -> tuple[int, int, bytes]:
    probe = json.loads(
        subprocess.run(
            [
                "ffprobe", "-v", "error", "-select_streams", "v:0",
                "-show_entries", "stream=width,height", "-of", "json", str(path),
            ],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
    )["streams"][0]
    pixels = subprocess.run(
        [
            "ffmpeg", "-v", "error", "-ss", str(timestamp), "-i", str(path),
            "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
        ],
        check=True,
        capture_output=True,
    ).stdout
    return int(probe["width"]), int(probe["height"]), pixels


def _pixel(frame: tuple[int, int, bytes], x: int, y: int) -> tuple[int, int, int]:
    width, _, pixels = frame
    offset = (y * width + x) * 3
    return tuple(pixels[offset : offset + 3])  # type: ignore[return-value]


def test_reframe_uses_display_dimensions_for_rotated_video(tmp_path: Path) -> None:
    encoded = tmp_path / "landscape.mp4"
    source = tmp_path / "portrait-display.mp4"
    output = tmp_path / "reframed.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", "color=c=0x202020:s=320x180:r=24:d=1",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", str(encoded),
        ],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error", "-display_rotation", "90",
            "-i", str(encoded), "-c", "copy", str(source),
        ],
        check=True,
        capture_output=True,
    )

    info = probe_video(source)
    assert (info.width, info.height) == (180, 320)
    export_reframe(source, output, "9:16", burn_subtitles=False)
    result = json.loads(
        subprocess.run(
            [
                "ffprobe", "-v", "error", "-select_streams", "v:0",
                "-show_entries", "stream=width,height", "-of", "json", str(output),
            ],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
    )
    stream = result["streams"][0]
    assert (stream["width"], stream["height"]) == (180, 320)


def test_editor_exports_real_crop_and_blur_reframes_with_subtitles_and_audio(
    tmp_path: Path,
) -> None:
    source = tmp_path / "wide-markers.mp4"
    # Edge bars and a simple person marker make the crop position visible; the
    # sine track verifies that the real export preserves sound.
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", "color=c=0x202020:s=640x360:r=24:d=1.5",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=1.5",
            "-vf",
            "drawbox=x=0:y=0:w=12:h=ih:color=red:t=fill,"
            "drawbox=x=iw-12:y=0:w=12:h=ih:color=blue:t=fill,"
            "drawbox=x=435:y=84:w=34:h=34:color=yellow:t=fill,"
            "drawbox=x=425:y=118:w=54:h=150:color=lime:t=fill",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
            "-shortest", "-movflags", "+faststart", str(source),
        ],
        check=True,
        capture_output=True,
    )
    source_digest = hashlib.sha256(source.read_bytes()).hexdigest()

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        item for item in (str(ROOT / "src"), environment.get("PYTHONPATH", "")) if item
    )
    server_log = (tmp_path / "server.log").open("w+", encoding="utf-8")
    server = subprocess.Popen(
        [
            sys.executable, "-m", "captioncut", "serve", "--host", "127.0.0.1",
            "--port", str(port), "--workspace", str(tmp_path / "workspace"),
        ],
        cwd=ROOT,
        env=environment,
        stdout=server_log,
        stderr=subprocess.STDOUT,
    )
    base_url = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 10
        while True:
            if server.poll() is not None:
                server_log.seek(0)
                pytest.fail(f"CaptionCut 网页服务未能启动：{server_log.read()}")
            try:
                with urllib.request.urlopen(base_url, timeout=0.5) as response:
                    assert "text/html" in response.headers["Content-Type"]
                    break
            except (OSError, urllib.error.URLError):
                if time.monotonic() >= deadline:
                    pytest.fail("CaptionCut 网页服务启动超时")
                time.sleep(0.1)

        boundary = "----CaptionCutVerticalReframeSmoke"
        body = (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="file"; filename="wide-markers.mp4"\r\n'
            "Content-Type: video/mp4\r\n\r\n"
        ).encode() + source.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
        upload = urllib.request.Request(
            f"{base_url}/api/upload",
            data=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            method="POST",
        )
        with urllib.request.urlopen(upload, timeout=15) as response:
            video = json.loads(response.read())["video"]

        settings: dict[str, object] = {
            "video": video,
            "aspect_ratio": "9:16",
            "horizontal": 80,
            "vertical": 50,
            "segments": [{"start": 0.2, "end": 1.3, "text": "竖屏成片字幕"}],
        }
        info = _post_json(f"{base_url}/api/reframe/info", settings)
        assert info["source_width"] == 640
        assert info["source_height"] == 360
        assert info["x"] > 0
        square = _post_json(
            f"{base_url}/api/reframe/info", {**settings, "aspect_ratio": "1:1"}
        )
        original = _post_json(
            f"{base_url}/api/reframe/info", {**settings, "aspect_ratio": "original"}
        )
        assert square["output_width"] == square["output_height"]
        assert original["output_width"] * 9 == original["output_height"] * 16

        results: dict[str, tuple[dict[str, object], Path, tuple[int, int, bytes]]] = {}
        for mode in ("crop", "blur"):
            mode_settings = {**settings, "mode": mode}
            exported = _post_json(f"{base_url}/api/reframe/export", mode_settings)
            with urllib.request.urlopen(f"{base_url}{exported['url']}", timeout=30) as response:
                output = tmp_path / f"{mode}.mp4"
                output.write_bytes(response.read())

            metadata = json.loads(
                subprocess.run(
                    [
                        "ffprobe", "-v", "error", "-show_streams", "-show_format",
                        "-of", "json", str(output),
                    ],
                    check=True,
                    capture_output=True,
                    text=True,
                ).stdout
            )
            video_stream = next(
                stream for stream in metadata["streams"] if stream["codec_type"] == "video"
            )
            assert (video_stream["width"], video_stream["height"]) == (
                info["output_width"], info["output_height"]
            )
            assert video_stream["width"] * 16 == video_stream["height"] * 9
            assert any(stream["codec_type"] == "audio" for stream in metadata["streams"])
            assert float(metadata["format"]["duration"]) == pytest.approx(1.5, abs=0.2)
            subprocess.run(
                ["ffmpeg", "-v", "error", "-i", str(output), "-f", "null", "-"],
                check=True,
                capture_output=True,
            )
            frame = _frame(output)
            # The source is dark except for colored framing marks and the
            # person placeholder, so bright pixels near the bottom prove that
            # the requested subtitle was burned into both outputs.
            width, height, pixels = frame
            lower_half = pixels[int(height * 0.72) * width * 3 :]
            assert sum(
                lower_half[index] > 205
                and lower_half[index + 1] > 205
                and lower_half[index + 2] > 205
                for index in range(0, len(lower_half), 3)
            ) > 20
            results[mode] = (exported, output, frame)

        crop_info, _, crop_frame = results["crop"]
        blur_info, _, blur_frame = results["blur"]
        assert crop_info["width"] == blur_info["width"]
        assert crop_info["height"] == blur_info["height"]
        # A right-anchored crop excludes both source-edge markers. The blur
        # mode keeps the complete source visible in the centered sharp image.
        _, frame_height, _ = crop_frame
        center_y = frame_height // 2
        crop_left = _pixel(crop_frame, 1, center_y)
        crop_right = _pixel(crop_frame, crop_info["width"] - 2, center_y)
        blur_left = _pixel(blur_frame, 1, center_y)
        blur_right = _pixel(blur_frame, blur_info["width"] - 2, center_y)
        crop_subject = _pixel(crop_frame, crop_info["width"] // 2, center_y)
        assert crop_left[0] < 100 and crop_left[2] < 100
        assert crop_right[0] < 100 and crop_right[2] < 100
        assert crop_subject[1] > 150 and crop_subject[1] > max(crop_subject[0], crop_subject[2]) * 1.4
        assert blur_left[0] > blur_left[2] * 1.4
        assert blur_right[2] > blur_right[0] * 1.4
        assert hashlib.sha256(source.read_bytes()).hexdigest() == source_digest
    finally:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=5)
        server_log.close()


def test_blur_export_supports_low_resolution_source(tmp_path: Path) -> None:
    source = tmp_path / "small-wide.mp4"
    output = tmp_path / "small-vertical.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", "color=c=0x202020:s=320x180:r=24:d=1",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=1",
            "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
            str(source),
        ],
        check=True,
        capture_output=True,
    )

    from captioncut.vertical_reframe import export_reframe

    export_reframe(source, output, "9:16", mode="blur", burn_subtitles=False)
    metadata = json.loads(
        subprocess.run(
            [
                "ffprobe", "-v", "error", "-show_streams", "-of", "json", str(output),
            ],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
    )
    video = next(stream for stream in metadata["streams"] if stream["codec_type"] == "video")
    assert (video["width"], video["height"]) == (90, 160)
    assert any(stream["codec_type"] == "audio" for stream in metadata["streams"])
    subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(output), "-f", "null", "-"],
        check=True,
        capture_output=True,
    )
