from __future__ import annotations

import json
import math
import os
import socket
import struct
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urljoin
from urllib.error import HTTPError
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]


def _make_two_track_video(path: Path) -> None:
    """Create a short playable video with a 1 kHz voice cue over continuous music."""
    subprocess.run(
        [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "color=c=0x203040:s=320x180:r=24:d=3",
            "-f", "lavfi", "-i", "sine=frequency=1000:sample_rate=48000:duration=1",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=3",
            "-filter_complex",
            "[1:a]volume=0.8,adelay=800|800,apad=whole_dur=3,atrim=duration=3[voice];"
            "[2:a]volume=0.35[music]",
            "-map", "0:v:0", "-map", "[voice]", "-map", "[music]",
            "-t", "3", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", str(path),
        ],
        check=True,
        capture_output=True,
    )


def _make_voice_only_video(path: Path) -> None:
    """Create a 3-second video with one voice cue between otherwise silent audio."""
    subprocess.run(
        [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "color=c=0x203040:s=320x180:r=24:d=3",
            "-f", "lavfi", "-i", "sine=frequency=1000:sample_rate=48000:duration=1",
            "-filter_complex",
            "[1:a]volume=0.8,adelay=800|800,apad=whole_dur=3,atrim=duration=3[voice]",
            "-map", "0:v:0", "-map", "[voice]", "-t", "3",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", str(path),
        ],
        check=True,
        capture_output=True,
    )


def _make_music_track(path: Path, frequency: int = 440, duration: int = 3) -> None:
    subprocess.run(
        [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", f"sine=frequency={frequency}:sample_rate=48000:duration={duration}",
            "-af", "volume=0.4", "-c:a", "pcm_s16le", str(path),
        ],
        check=True,
        capture_output=True,
    )


def _post_json(base_url: str, endpoint: str, value: dict[str, object], timeout: int = 60) -> dict:
    request = Request(
        urljoin(base_url, endpoint),
        data=json.dumps(value).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            return json.loads(response.read())
    except HTTPError as error:
        raise AssertionError(f"{endpoint} returned {error.code}: {error.read().decode()}") from error


def _get_json(base_url: str, endpoint: str) -> dict:
    with urlopen(urljoin(base_url, endpoint), timeout=30) as response:
        return json.loads(response.read())


def _upload(base_url: str, path: Path) -> str:
    boundary = "----CaptionCutDuckingSmoke"
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{path.name}"\r\n'
        "Content-Type: video/mp4\r\n\r\n"
    ).encode() + path.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
    request = Request(
        urljoin(base_url, "/api/upload"),
        data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    with urlopen(request, timeout=30) as response:
        return json.loads(response.read())["video"]


def _upload_music(base_url: str, path: Path) -> str:
    boundary = "----CaptionCutExternalMusicSmoke"
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{path.name}"\r\n'
        "Content-Type: audio/wav\r\n\r\n"
    ).encode() + path.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
    request = Request(
        urljoin(base_url, "/api/audio/upload"),
        data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    with urlopen(request, timeout=30) as response:
        return json.loads(response.read())["music"]


def _download(base_url: str, result: dict, target: Path) -> Path:
    with urlopen(urljoin(base_url, result["url"]), timeout=30) as response:
        target.write_bytes(response.read())
    assert target.is_file() and target.stat().st_size > 0
    return target


def _music_rms(path: Path, start: float, end: float, frequency: int = 440) -> float:
    audio = subprocess.check_output(
        [
            "ffmpeg", "-v", "error", "-i", str(path), "-vn",
            "-af", f"bandpass=f={frequency}:width_type=h:width=100,aresample=48000",
            "-ac", "1", "-f", "f32le", "pipe:1",
        ]
    )
    samples = [sample for (sample,) in struct.iter_unpack("<f", audio)]
    window = samples[int(start * 48000):int(end * 48000)]
    assert window
    return math.sqrt(sum(sample * sample for sample in window) / len(window))


def _assert_ducked_music(path: Path) -> None:
    # The voice occupies 0.8–1.8s. A band-pass isolates the 440 Hz music under it.
    before = _music_rms(path, 0.35, 0.65)
    during = _music_rms(path, 1.15, 1.45)
    after = _music_rms(path, 2.45, 2.75)
    assert before > 0.02
    assert during < before * 0.6
    assert after > during * 1.8
    subprocess.run(
        ["ffmpeg", "-v", "error", "-xerror", "-i", str(path), "-f", "null", "-"],
        check=True,
        capture_output=True,
    )


def _assert_external_music_controls(path: Path) -> None:
    # The music fades in before the 0.8–1.8s voice cue, ducks while it plays,
    # then recovers and fades out at the end of the clip.
    fade_in = _music_rms(path, 0.1, 0.2)
    before_voice = _music_rms(path, 0.55, 0.7)
    during_voice = _music_rms(path, 1.15, 1.45)
    recovered = _music_rms(path, 2.0, 2.2)
    fade_out = _music_rms(path, 2.8, 2.9)
    assert fade_in < before_voice * 0.5
    assert before_voice > 0.005
    assert during_voice < before_voice * 0.65
    assert recovered > during_voice * 1.7
    assert fade_out < recovered * 0.5
    subprocess.run(
        ["ffmpeg", "-v", "error", "-xerror", "-i", str(path), "-f", "null", "-"],
        check=True,
        capture_output=True,
    )


def _assert_subtitle_ducking_timeline(ducked: Path, baseline: Path) -> None:
    # The edited cue [1, 2] plus a 0.5s offset becomes [1.5, 2.5] on the
    # source clock. Trimming the clip to [1, 4] makes it [0.5, 1.5] locally.
    for start, end in ((0.1, 0.3), (0.8, 1.2), (2.2, 2.5)):
        expected = _music_rms(baseline, start, end, frequency=660)
        measured = _music_rms(ducked, start, end, frequency=660)
        assert expected > 0.02
        if start < 0.5:
            assert measured > expected * 0.8
        elif start < 1.5:
            assert measured < expected * 0.6
        else:
            assert measured > expected * 0.8


def test_web_previews_and_exports_ducked_background_music(tmp_path: Path) -> None:
    source = tmp_path / "voice-and-music.mp4"
    _make_two_track_video(source)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        filter(None, (str(ROOT / "src"), environment.get("PYTHONPATH", "")))
    )
    server = subprocess.Popen(
        [
            sys.executable, "-m", "captioncut", "serve", "--host", "127.0.0.1",
            "--port", str(port), "--workspace", str(tmp_path / "workspace"),
        ],
        cwd=ROOT,
        env=environment,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    base_url = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 20
        while True:
            if server.poll() is not None:
                raise AssertionError("CaptionCut 服务未能启动")
            try:
                with urlopen(base_url, timeout=0.5) as response:
                    response.read(1)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.1)

        video = _upload(base_url, source)
        tracks = _get_json(base_url, f"/api/audio-tracks?video={video}")["tracks"]
        assert [track["index"] for track in tracks] == [0, 1]
        options = {
            "video": video,
            "start": 0,
            "end": 3,
            "duck_voice_track": 0,
            "duck_amount_db": 18,
            "duck_recovery_seconds": 0.5,
        }
        saved = _post_json(base_url, "/api/project", {
            "video": video,
            "duck_voice_track": options["duck_voice_track"],
            "duck_amount_db": options["duck_amount_db"],
            "duck_recovery_seconds": options["duck_recovery_seconds"],
        })
        restored = _get_json(base_url, f"/api/project?video={video}")
        for key in ("duck_voice_track", "duck_amount_db", "duck_recovery_seconds"):
            assert saved[key] == restored[key] == options[key]

        preview = _post_json(base_url, "/api/audio-ducking/preview", options)
        preview_file = _download(base_url, preview, tmp_path / "ducking-preview.m4a")
        _assert_ducked_music(preview_file)

        export = _post_json(
            base_url,
            "/api/video/export",
            {**options, "segments": []},
        )
        export_file = _download(base_url, export, tmp_path / "ducking-export.mp4")
        metadata = json.loads(subprocess.check_output([
            "ffprobe", "-v", "error", "-show_entries", "stream=codec_type",
            "-of", "json", str(export_file),
        ]))
        assert {stream["codec_type"] for stream in metadata["streams"]} == {"audio", "video"}
        _assert_ducked_music(export_file)
    finally:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=5)


def test_web_previews_and_exports_external_music_with_volume_fades_and_ducking(
    tmp_path: Path,
) -> None:
    source = tmp_path / "voice-only.mp4"
    music_source = tmp_path / "background.wav"
    _make_voice_only_video(source)
    _make_music_track(music_source)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        filter(None, (str(ROOT / "src"), environment.get("PYTHONPATH", "")))
    )
    server = subprocess.Popen(
        [
            sys.executable, "-m", "captioncut", "serve", "--host", "127.0.0.1",
            "--port", str(port), "--workspace", str(tmp_path / "workspace"),
        ],
        cwd=ROOT,
        env=environment,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    base_url = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 20
        while True:
            if server.poll() is not None:
                raise AssertionError("CaptionCut 服务未能启动")
            try:
                with urlopen(base_url, timeout=0.5) as response:
                    response.read(1)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.1)

        video = _upload(base_url, source)
        music = _upload_music(base_url, music_source)
        tracks = _get_json(base_url, f"/api/audio-tracks?video={video}")["tracks"]
        assert len(tracks) == 1
        options = {
            "video": video,
            "music": music,
            "music_volume": 0.75,
            "music_fade_in": 0.5,
            "music_fade_out": 0.5,
            "duck_voice_track": 0,
            "duck_amount_db": 18,
            "duck_recovery_seconds": 0.5,
            "start": 0,
            "end": 3,
        }
        saved = _post_json(base_url, "/api/project", options)
        restored = _get_json(base_url, f"/api/project?video={video}")
        for key in (
            "music", "music_volume", "music_fade_in", "music_fade_out",
            "duck_voice_track", "duck_amount_db", "duck_recovery_seconds",
        ):
            assert saved[key] == restored[key] == options[key]

        preview = _post_json(base_url, "/api/audio-ducking/preview", options)
        preview_file = _download(base_url, preview, tmp_path / "external-preview.m4a")
        _assert_external_music_controls(preview_file)

        quieter = _post_json(
            base_url,
            "/api/audio-ducking/preview",
            {**options, "music_volume": options["music_volume"] / 2},
        )
        quieter_file = _download(base_url, quieter, tmp_path / "quieter-preview.m4a")
        assert _music_rms(preview_file, 0.55, 0.7) > _music_rms(quieter_file, 0.55, 0.7) * 1.7

        exported = _post_json(
            base_url,
            "/api/video/export",
            {
                **options,
                "segments": [{"start": 0.8, "end": 1.8, "text": "字幕对应旁白"}],
            },
        )
        export_file = _download(base_url, exported, tmp_path / "external-export.mp4")
        metadata = json.loads(subprocess.check_output([
            "ffprobe", "-v", "error", "-show_entries", "stream=codec_type",
            "-of", "json", str(export_file),
        ]))
        assert {stream["codec_type"] for stream in metadata["streams"]} == {"audio", "video"}
        _assert_external_music_controls(export_file)

        example_music_source = tmp_path / "example-background.wav"
        _make_music_track(example_music_source, frequency=660, duration=6)
        example_music = _upload_music(base_url, example_music_source)
        example_video = _upload(base_url, ROOT / "examples/audio_export/sample.mp4")
        example_options = {
            **options,
            "video": example_video,
            "music": example_music,
            "end": 6,
            "duck_amount_db": 30,
        }
        example_preview = _post_json(base_url, "/api/audio-ducking/preview", example_options)
        example_preview_file = _download(
            base_url, example_preview, tmp_path / "example-preview.m4a"
        )
        example_preview_baseline = _post_json(
            base_url,
            "/api/audio-ducking/preview",
            {**example_options, "duck_amount_db": 0},
        )
        example_preview_baseline_file = _download(
            base_url, example_preview_baseline, tmp_path / "example-preview-baseline.m4a"
        )
        example_export = _post_json(
            base_url,
            "/api/video/export",
            {**example_options, "segments": [{"start": 1, "end": 3, "text": "示例字幕"}]},
        )
        example_export_file = _download(
            base_url, example_export, tmp_path / "example-export.mp4"
        )
        example_export_baseline = _post_json(
            base_url,
            "/api/video/export",
            {
                **example_options,
                "duck_amount_db": 0,
                "segments": [{"start": 1, "end": 3, "text": "示例字幕"}],
            },
        )
        example_export_baseline_file = _download(
            base_url, example_export_baseline, tmp_path / "example-export-baseline.mp4"
        )
        for ducked_path, baseline_path in (
            (example_preview_file, example_preview_baseline_file),
            (example_export_file, example_export_baseline_file),
        ):
            ducked_music = _music_rms(ducked_path, 2.5, 3.5, frequency=660)
            baseline_music = _music_rms(baseline_path, 2.5, 3.5, frequency=660)
            assert baseline_music > 0.02
            assert ducked_music < baseline_music * 0.7

        subtitle_options = {
            **example_options,
            "start": 1,
            "end": 4,
            "offset": 0.5,
            "duck_trigger": "subtitles",
            "music_fade_in": 0,
            "music_fade_out": 0,
            "segments": [{"start": 1, "end": 2, "text": "编辑后的字幕"}],
        }
        subtitle_preview = _post_json(
            base_url, "/api/audio-ducking/preview", subtitle_options
        )
        subtitle_preview_file = _download(
            base_url, subtitle_preview, tmp_path / "subtitle-preview.m4a"
        )
        subtitle_preview_baseline = _post_json(
            base_url,
            "/api/audio-ducking/preview",
            {**subtitle_options, "duck_amount_db": 0},
        )
        subtitle_preview_baseline_file = _download(
            base_url,
            subtitle_preview_baseline,
            tmp_path / "subtitle-preview-baseline.m4a",
        )

        subtitle_export = _post_json(
            base_url,
            "/api/video/export",
            subtitle_options,
        )
        subtitle_export_file = _download(
            base_url, subtitle_export, tmp_path / "subtitle-export.mp4"
        )
        subtitle_export_baseline = _post_json(
            base_url,
            "/api/video/export",
            {**subtitle_options, "duck_amount_db": 0},
        )
        subtitle_export_baseline_file = _download(
            base_url,
            subtitle_export_baseline,
            tmp_path / "subtitle-export-baseline.mp4",
        )
        for ducked_path, baseline_path in (
            (subtitle_preview_file, subtitle_preview_baseline_file),
            (subtitle_export_file, subtitle_export_baseline_file),
        ):
            _assert_subtitle_ducking_timeline(ducked_path, baseline_path)

        for path, expected_types in (
            (example_preview_file, {"audio"}),
            (example_export_file, {"audio", "video"}),
            (subtitle_preview_file, {"audio"}),
            (subtitle_export_file, {"audio", "video"}),
        ):
            metadata = json.loads(subprocess.check_output([
                "ffprobe", "-v", "error", "-show_entries", "stream=codec_type",
                "-show_entries", "format=duration", "-of", "json", str(path),
            ]))
            assert {stream["codec_type"] for stream in metadata["streams"]} == expected_types
            expected_duration = 3 if path in (subtitle_preview_file, subtitle_export_file) else 6
            assert abs(float(metadata["format"]["duration"]) - expected_duration) < 0.25
            subprocess.run(
                ["ffmpeg", "-v", "error", "-xerror", "-i", str(path), "-f", "null", "-"],
                check=True,
                capture_output=True,
            )
    finally:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=5)
