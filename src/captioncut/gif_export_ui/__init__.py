"""GIF 导出网页接口所需的轻量参数与结果处理。"""

from __future__ import annotations

import secrets
from pathlib import Path

from ..gif_export import export_gif


def create_gif_export(
    video: Path,
    projects: Path,
    workspace: Path,
    data: dict[str, object],
) -> dict[str, object]:
    """根据网页表单创建 GIF，并返回预览和下载信息。"""
    try:
        start = float(data.get("start", 0))
        end = float(data["end"])
        width = int(data.get("width", 480))
        fps = float(data.get("fps", 12))
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError("请填写有效的起止时间、宽度和帧率") from error

    output = projects / f"{video.stem}_片段_{secrets.token_hex(4)}.gif"
    try:
        export_gif(video, output, start=start, end=end, width=width, fps=fps)
    except Exception:
        output.unlink(missing_ok=True)
        raise

    size = output.stat().st_size
    return {
        "output": str(output.relative_to(workspace)),
        "url": f"/download/{output.name}",
        "preview_url": f"/preview/{output.name}",
        "duration": round(end - start, 3),
        "size_bytes": size,
        "width": width,
    }
