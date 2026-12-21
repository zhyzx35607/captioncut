#!/usr/bin/env python3
"""用正式 CLI 验证双锚点校准字幕、预览和输入保护。"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOT = PROJECT_ROOT / "src"
FRAME_WIDTH = 640
FRAME_HEIGHT = 360
VIDEO_DURATION = 16.0
PREVIEW_START = 2.0
PREVIEW_DURATION = 12.0
SOURCE_A = 2.0
TARGET_A = 3.0
SOURCE_B = 10.0
TARGET_B = 13.0
SOURCE_CUES = [
    (2.0, 3.0, "第一句：清晨从这里开始。"),
    (4.0, 5.0, "第二句：镜头沿着街道慢慢前进。"),
    (6.0, 7.0, "第三句：远处的灯光逐渐亮起。"),
    (8.0, 9.0, "第四句：行人穿过安静的广场。"),
    (10.0, 11.0, "第五句：故事在夜色中继续。"),
]


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def run(command: list[str], *, timeout: int = 300) -> subprocess.CompletedProcess[str]:
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        path for path in (str(SOURCE_ROOT), environment.get("PYTHONPATH")) if path
    )
    result = subprocess.run(
        command,
        cwd=PROJECT_ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=timeout,
        env=environment,
    )
    require(
        result.returncode == 0,
        f"命令失败（退出码 {result.returncode}）：{' '.join(command)}\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}",
    )
    return result


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def milliseconds(value: float) -> int:
    return round(value * 1000)


def expected_cues() -> list[tuple[int, int, str]]:
    scale = (TARGET_B - TARGET_A) / (SOURCE_B - SOURCE_A)
    return [
        (
            milliseconds(TARGET_A + (start - SOURCE_A) * scale),
            milliseconds(TARGET_A + (end - SOURCE_A) * scale),
            text,
        )
        for start, end, text in SOURCE_CUES
    ]


def make_source_video(path: Path) -> None:
    run(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"testsrc2=size=640x360:rate=25:duration={VIDEO_DURATION},"
            "drawbox=x=0:y=2*ih/3:w=iw:h=ih/3:color=0x101010:t=fill",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:sample_rate=48000:duration={VIDEO_DURATION}",
            "-shortest",
            "-c:v",
            "mpeg4",
            "-q:v",
            "5",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-movflags",
            "+faststart",
            str(path),
        ]
    )
    require(path.is_file() and path.stat().st_size > 0, "FFmpeg 未生成本地测试视频。")


def probe_video(path: Path, expected_duration: float) -> dict[str, Any]:
    metadata = json.loads(
        run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "stream=codec_type,width,height:format=duration",
                "-of",
                "json",
                str(path),
            ]
        ).stdout
    )
    video_streams = [
        stream for stream in metadata.get("streams", []) if stream.get("codec_type") == "video"
    ]
    require(len(video_streams) == 1, f"{path} 的视频流数量异常：{metadata}")
    require(
        video_streams[0].get("width") == FRAME_WIDTH
        and video_streams[0].get("height") == FRAME_HEIGHT,
        f"{path} 画面尺寸异常：{video_streams[0]}",
    )
    actual_duration = float(metadata["format"]["duration"])
    require(
        abs(actual_duration - expected_duration) < 0.2,
        f"{path} 时长为 {actual_duration:.3f}s，预期 {expected_duration:.3f}s。",
    )
    return metadata


def extract_frame(video: Path, timestamp: float, output: Path) -> None:
    run(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(video),
            "-ss",
            f"{timestamp:.3f}",
            "-frames:v",
            "1",
            str(output),
        ]
    )
    require(output.is_file() and output.stat().st_size > 0, f"未保存锚点抽帧：{output}")


def subtitle_region_luma(video: Path, timestamp: float) -> bytes:
    result = subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(video),
            "-ss",
            f"{timestamp:.3f}",
            "-frames:v",
            "1",
            "-vf",
            "crop=iw:ih/3:0:2*ih/3,format=gray",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "gray",
            "-",
        ],
        check=False,
        capture_output=True,
        timeout=120,
    )
    require(
        result.returncode == 0,
        f"无法读取 {timestamp:.3f} 秒字幕区域：{result.stderr.decode(errors='replace')}",
    )
    expected_bytes = FRAME_WIDTH * (FRAME_HEIGHT // 3)
    require(
        len(result.stdout) == expected_bytes,
        f"{timestamp:.3f} 秒字幕区域大小无效：{len(result.stdout)} 字节",
    )
    return result.stdout


def compare_subtitle_region(source: bytes, preview: bytes, label: str) -> dict[str, int | float]:
    require(len(source) == len(preview), f"{label} 源帧与预览帧字幕区域大小不同。")
    brightened_pixels = sum(
        preview_pixel >= 180 and preview_pixel - source_pixel >= 40
        for source_pixel, preview_pixel in zip(source, preview, strict=True)
    )
    mean_positive_luma_delta = sum(
        max(preview_pixel - source_pixel, 0)
        for source_pixel, preview_pixel in zip(source, preview, strict=True)
    ) / len(source)
    require(
        brightened_pixels >= 100,
        f"{label} 预览帧未检测到足够字幕亮像素（新增 {brightened_pixels}，至少 100）。",
    )
    return {
        "brightened_pixels": brightened_pixels,
        "mean_positive_luma_delta": round(mean_positive_luma_delta, 3),
    }


def main() -> int:
    temporary_root = os.environ.get("TMPDIR", "")
    require(bool(temporary_root), "请先将 TMPDIR 设置为可写的临时目录。")
    sys.path.insert(0, str(SOURCE_ROOT))
    from captioncut.subtitles import read_srt

    for binary in ("ffmpeg", "ffprobe"):
        require(shutil.which(binary) is not None, f"找不到 {binary}，请安装 FFmpeg 并确保它在 PATH 中。")
    captioncut = [sys.executable, "-m", "captioncut"]

    evidence = Path(
        tempfile.mkdtemp(prefix="captioncut-two-anchor-sync-", dir=temporary_root)
    )
    video = evidence / "source.mp4"
    source_srt = evidence / "drifting.srt"
    calibrated_srt = evidence / "calibrated.srt"
    preview = evidence / "preview.mp4"
    make_source_video(video)
    source_srt.write_text(
        "\n\n".join(
            f"{index}\n{int(start // 3600):02d}:{int(start // 60) % 60:02d}:{int(start) % 60:02d},000 --> "
            f"{int(end // 3600):02d}:{int(end // 60) % 60:02d}:{int(end) % 60:02d},000\n{text}"
            for index, (start, end, text) in enumerate(SOURCE_CUES, start=1)
        )
        + "\n",
        encoding="utf-8",
    )
    input_hashes = {"video": sha256(video), "source_srt": sha256(source_srt)}

    retime_result = run(
        [
            *captioncut,
            "retime",
            str(source_srt),
            "--source-a",
            str(SOURCE_A),
            "--target-a",
            str(TARGET_A),
            "--source-b",
            str(SOURCE_B),
            "--target-b",
            str(TARGET_B),
            "-o",
            str(calibrated_srt),
        ]
    )
    print(retime_result.stdout, end="")
    if retime_result.stderr:
        print(retime_result.stderr, end="", file=sys.stderr)
    actual_cues = [
        (milliseconds(cue.start), milliseconds(cue.end), cue.text)
        for cue in read_srt(calibrated_srt)
    ]
    expected = expected_cues()
    require(len(actual_cues) == len(expected), f"校准后字幕数量错误：{len(actual_cues)} != {len(expected)}")
    require(actual_cues == expected, f"校准字幕时间/文本/顺序不符。\n预期：{expected}\n实际：{actual_cues}")
    require(actual_cues[0][0] == milliseconds(TARGET_A), "锚点 A 未精确校准到 SRT 毫秒。")
    require(actual_cues[-1][0] == milliseconds(TARGET_B), "锚点 B 未精确校准到 SRT 毫秒。")
    require(actual_cues[2] == expected[2], "中间字幕未按双锚点线性漂移校准。")
    source_span_ms = milliseconds(SOURCE_CUES[-1][1] - SOURCE_CUES[0][0])
    calibrated_span_ms = actual_cues[-1][1] - actual_cues[0][0]
    expected_span_ms = milliseconds(source_span_ms / 1000 * 1.25)
    require(calibrated_span_ms == expected_span_ms, "校准后的整轨时长不符合 1.25 倍漂移。")

    run(
        [
            *captioncut,
            "preview",
            str(video),
            "-s",
            str(calibrated_srt),
            "--start",
            str(PREVIEW_START),
            "--duration",
            str(PREVIEW_DURATION),
            "-o",
            str(preview),
        ],
        timeout=600,
    )
    preview_metadata = probe_video(preview, PREVIEW_DURATION)
    run(["ffmpeg", "-v", "error", "-xerror", "-i", str(preview), "-f", "null", "-"])

    anchor_frame_comparisons = []
    for label, target in (("anchor-a", TARGET_A), ("anchor-b", TARGET_B)):
        source_frame = evidence / f"{label}-source.png"
        preview_frame = evidence / f"{label}-preview.png"
        source_time = target + 0.3
        preview_time = target - PREVIEW_START + 0.3
        extract_frame(video, source_time, source_frame)
        extract_frame(preview, preview_time, preview_frame)
        comparison = compare_subtitle_region(
            subtitle_region_luma(video, source_time),
            subtitle_region_luma(preview, preview_time),
            label,
        )
        anchor_frame_comparisons.append(
            {
                "label": label,
                "source_time": source_time,
                "preview_time": preview_time,
                "source_frame": str(source_frame),
                "preview_frame": str(preview_frame),
                "subtitle_region_comparison": comparison,
            }
        )

    final_hashes = {"video": sha256(video), "source_srt": sha256(source_srt)}
    require(final_hashes == input_hashes, "校准或预览 CLI 修改了原视频或原字幕字节。")
    report = {
        "status": "passed",
        "source_sha256": input_hashes,
        "inputs_unchanged": True,
        "anchors": {"source": [SOURCE_A, SOURCE_B], "target": [TARGET_A, TARGET_B]},
        "retime": {"stdout": retime_result.stdout, "stderr": retime_result.stderr},
        "retimed_cues": [
            {"start_ms": start, "end_ms": end, "text": text} for start, end, text in actual_cues
        ],
        "source_span_ms": source_span_ms,
        "calibrated_span_ms": calibrated_span_ms,
        "preview": {"path": str(preview), "metadata": preview_metadata},
        "anchor_frames": anchor_frame_comparisons,
    }
    (evidence / "verification.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print("双锚点字幕同步冒烟通过：两锚点、中间字幕、字幕时长、预览解码和输入 SHA256 均已核验。")
    print(f"抽帧与校验报告：{evidence}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f"错误：{error}", file=sys.stderr)
        raise SystemExit(1) from error
