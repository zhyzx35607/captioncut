"""基于 FFmpeg 调色板生成清晰 GIF。"""

from __future__ import annotations

import math
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from .._ffmpeg import missing_ffmpeg_message


class GIFExportError(RuntimeError):
    """可直接展示给命令行或网页用户的导出错误。"""


def _ffmpeg() -> str:
    executable = shutil.which("ffmpeg")
    if executable is None:
        raise GIFExportError(missing_ffmpeg_message("ffmpeg"))
    return executable


def export_gif(
    video: str | os.PathLike[str],
    output: str | os.PathLike[str],
    *,
    start: float = 0,
    end: float,
    width: int = 480,
    fps: float = 12,
) -> Path:
    """将视频指定时间段导出为采用调色板优化的 GIF。

    起止时间以秒为单位，``end`` 是片段在原视频中的结束时间。
    导出不会修改源视频。
    """

    source = Path(video).expanduser()
    target = Path(output).expanduser()
    if not source.is_file():
        raise GIFExportError(f"视频文件不存在：{source}")
    if not math.isfinite(start) or start < 0:
        raise GIFExportError("起始时间必须是大于或等于 0 的有限秒数。")
    if not math.isfinite(end) or end <= start:
        raise GIFExportError("结束时间必须是大于起始时间的有限秒数。")
    if width <= 0:
        raise GIFExportError("输出宽度必须大于 0。")
    if not math.isfinite(fps) or fps <= 0:
        raise GIFExportError("帧率必须是大于 0 的有限数值。")
    if target.suffix.lower() != ".gif":
        raise GIFExportError("输出文件扩展名必须是 .gif。")
    if target.resolve() == source.resolve() or (target.exists() and os.path.samefile(source, target)):
        raise GIFExportError("GIF 输出路径不能与输入视频相同，以免覆盖源文件。")

    ffmpeg = _ffmpeg()
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{target.stem}-", suffix=".gif", dir=target.parent
    )
    os.close(descriptor)
    temporary = Path(temporary_name)
    fps_filter = f"{fps:g}"
    filter_graph = (
        f"[0:v]fps={fps_filter},scale={width}:-1:flags=lanczos,split[gif][palette];"
        "[palette]palettegen=stats_mode=diff[colors];"
        "[gif][colors]paletteuse=dither=sierra2_4a:diff_mode=rectangle"
    )
    command = [
        ffmpeg,
        "-y",
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-ss",
        f"{start:.3f}",
        "-i",
        str(source),
        "-t",
        f"{end - start:.3f}",
        "-filter_complex",
        filter_graph,
        "-loop",
        "0",
        str(temporary),
    ]
    try:
        result = subprocess.run(command, capture_output=True, text=True, check=False)
        if result.returncode:
            message = result.stderr.strip() or "FFmpeg 无法生成 GIF。"
            raise GIFExportError(f"GIF 导出失败：{message}")
        if not temporary.is_file() or temporary.stat().st_size == 0:
            raise GIFExportError("FFmpeg 未生成有效的 GIF 文件。")
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    return target
