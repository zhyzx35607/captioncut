from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]


def _python_env() -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join(
        filter(None, (str(ROOT / "src"), env.get("PYTHONPATH", "")))
    )
    return env


def _spoken_video(path: Path) -> None:
    """Build a short real MP4 with three spoken passages and long gaps."""
    espeak = shutil.which("espeak-ng")
    if espeak:
        first = path.with_name("first.wav")
        second = path.with_name("second.wav")
        third = path.with_name("third.wav")
        subprocess.run(
            [espeak, "-s", "175", "-w", str(first), "This is the first spoken passage."],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            [espeak, "-s", "175", "-w", str(second), "This is the second spoken passage."],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            [espeak, "-s", "175", "-w", str(third), "This is the final spoken passage."],
            check=True,
            capture_output=True,
        )
        inputs = ["-i", str(first), "-i", str(second), "-i", str(third)]
        audio_streams = (
            "[1:a]adelay=400|400[first];[2:a]adelay=4500|4500[second];"
            "[3:a]adelay=8500|8500[third]"
        )
    else:
        filters = subprocess.run(
            ["ffmpeg", "-hide_banner", "-filters"], check=True, capture_output=True, text=True
        ).stdout
        if " flite " not in filters:
            pytest.skip("需要 espeak-ng 或带 flite 语音合成器的 FFmpeg 才能生成讲话样例")
        inputs = [
            "-f", "lavfi", "-i", "flite=text='This is the first spoken passage.'",
            "-f", "lavfi", "-i", "flite=text='This is the second spoken passage.'",
            "-f", "lavfi", "-i", "flite=text='This is the final spoken passage.'",
        ]
        audio_streams = (
            "[1:a]adelay=400|400[first];[2:a]adelay=4500|4500[second];"
            "[3:a]adelay=8500|8500[third]"
        )

    subprocess.run(
        [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "color=c=0x203040:s=320x180:r=24:d=12",
            *inputs,
            "-filter_complex",
            f"{audio_streams};[first][second][third]amix=inputs=3:duration=longest:normalize=0,"
            "apad=whole_dur=12,atrim=duration=12[audio]",
            "-map", "0:v:0", "-map", "[audio]", "-c:v", "libx264", "-preset", "ultrafast",
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "96k", "-shortest", str(path),
        ],
        check=True,
        capture_output=True,
    )


def _post_json(url: str, value: dict[str, object]) -> dict[str, object]:
    request = urllib.request.Request(
        url,
        data=json.dumps(value).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(response.read())


def _upload_video(base_url: str, source: Path) -> dict[str, object]:
    boundary = "----CaptionCutSilenceSmoke"
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{source.name}"\r\n'
        "Content-Type: video/mp4\r\n\r\n"
    ).encode() + source.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
    request = urllib.request.Request(
        f"{base_url}/api/upload",
        data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read())


def _duration(path: Path) -> float:
    metadata = json.loads(
        subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
    )
    return float(metadata["format"]["duration"])


def test_silence_export_without_ducking_removes_detected_silence(tmp_path: Path) -> None:
    source = tmp_path / "spoken-with-silence.mp4"
    _spoken_video(source)
    source_duration = _duration(source)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    server_log_path = tmp_path / "captioncut-server.log"
    server_log = server_log_path.open("w+")
    server = subprocess.Popen(
        [
            sys.executable, "-m", "captioncut", "serve", "--host", "127.0.0.1",
            "--port", str(port), "--workspace", str(tmp_path / "workspace"),
        ],
        cwd=ROOT,
        env=_python_env(),
        stdout=server_log,
        stderr=subprocess.STDOUT,
    )
    base_url = f"http://127.0.0.1:{port}"
    try:
        # CLI import can take several seconds on a cold CI worker.
        deadline = time.monotonic() + 30
        while True:
            if server.poll() is not None:
                server_log.flush()
                raise AssertionError(
                    f"CaptionCut 网页服务未能启动：{server_log_path.read_text()}"
                )
            try:
                with urllib.request.urlopen(base_url, timeout=0.5) as response:
                    response.read(1)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    server_log.flush()
                    raise AssertionError(
                        f"CaptionCut 网页服务启动超时：{server_log_path.read_text()}"
                    )
                time.sleep(0.1)

        video = _upload_video(base_url, source)
        video_name = str(video["video"])
        detected = _post_json(
            f"{base_url}/api/silence/detect",
            {"video": video_name, "noise_db": -35, "min_duration": 1.5},
        )
        segments = detected["segments"]
        removable = next(
            (
                segment for segment in segments
                if float(segment["start"]) < 4.0 and float(segment["end"]) > 3.0
            ),
            None,
        )
        assert removable is not None, f"真实讲话间的静音未被检测到：{segments}"
        assert float(removable["duration"]) >= 1.5
        preserved = next(
            (
                segment for segment in segments
                if segment is not removable
            ),
            None,
        )
        assert preserved is not None, f"没有检测到第二段可手动保留的静音：{segments}"

        exported = _post_json(
            f"{base_url}/api/silence/export",
            {
                "video": video_name,
                # 请求不包含 ducking 设置，只剪除讲话间的候选区间。
                "remove_segments": [{"start": removable["start"], "end": removable["end"]}],
            },
        )
        with urllib.request.urlopen(f"{base_url}{exported['url']}", timeout=60) as response:
            output = tmp_path / str(exported["name"])
            output.write_bytes(response.read())

        output_duration = _duration(output)
        assert output_duration < source_duration - float(removable["duration"]) + 0.25
        assert output_duration > source_duration - float(removable["duration"]) - 0.5
        streams = json.loads(
            subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type", "-of", "json", str(output)],
                check=True,
                capture_output=True,
                text=True,
            ).stdout
        )["streams"]
        assert {stream["codec_type"] for stream in streams} >= {"audio", "video"}
        subprocess.run(
            ["ffmpeg", "-v", "error", "-xerror", "-i", str(output), "-f", "null", "-"],
            check=True,
            capture_output=True,
        )
    finally:
        server.terminate()
        server.wait(timeout=5)
        server_log.close()
