"""用普通话语音和多段静音生成静音剪辑示例视频。"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import tempfile
from pathlib import Path


def _speech_wav(text: str, output: Path) -> None:
    espeak = shutil.which("espeak-ng")
    if espeak:
        subprocess.run(
            [espeak, "-v", "zh", "-s", "180", "-w", str(output), text],
            check=True,
            capture_output=True,
        )
        return

    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg:
        filters = subprocess.run(
            [ffmpeg, "-hide_banner", "-filters"], check=True, capture_output=True, text=True
        ).stdout
        if " flite " in filters:
            subprocess.run(
                [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                 "-i", f"flite=text='{text}'", "-ac", "1", str(output)],
                check=True,
                capture_output=True,
            )
            return
    raise RuntimeError("生成语音需要安装 espeak-ng，或安装带 flite 滤镜的 FFmpeg。")


def main() -> int:
    parser = argparse.ArgumentParser(description="生成带三段普通话讲解和多段静音的示例视频")
    parser.add_argument("--output", required=True, help="输出 MP4 文件路径")
    args = parser.parse_args()

    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        parser.error("找不到 ffmpeg，请先安装 FFmpeg 并将其加入 PATH")

    output = Path(args.output).expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    duration = 13.5
    with tempfile.TemporaryDirectory(prefix="silence-sample-", dir=output.parent) as temporary:
        work = Path(temporary)
        phrases = ("开始。", "中间停顿。", "结束。")
        wavs = [work / f"speech-{index}.wav" for index in range(len(phrases))]
        for phrase, wav in zip(phrases, wavs):
            _speech_wav(phrase, wav)

        graph = (
            "[1:a]adelay=500|500[a0];"
            "[2:a]adelay=4200|4200[a1];"
            "[3:a]adelay=8000|8000[a2];"
            "[a0][a1][a2]amix=inputs=3:duration=longest:normalize=0,"
            f"apad=whole_dur={duration},atrim=duration={duration}[audio]"
        )
        subprocess.run(
            [
                ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                "-f", "lavfi", "-i", f"color=c=0x203040:s=320x180:r=24:d={duration}",
                "-i", str(wavs[0]), "-i", str(wavs[1]), "-i", str(wavs[2]),
                "-filter_complex", graph,
                "-vf", "drawbox=x='mod(t*45,360)-40':y=65:w=40:h=50:color=0xe9a23b:t=fill",
                "-map", "0:v:0", "-map", "[audio]", "-c:v", "libx264", "-preset", "ultrafast",
                "-crf", "30", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "96k",
                "-movflags", "+faststart", str(output),
            ],
            check=True,
        )
    print(f"已生成示例视频：{output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
