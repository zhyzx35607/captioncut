"""导出时缺少本机 FFmpeg 的安装与检查指引。"""

from __future__ import annotations


def missing_ffmpeg_message(name: str) -> str:
    return (
        f"找不到 {name}，请先安装 FFmpeg，并确保 ffmpeg 和 ffprobe 都在 PATH 中。\n"
        "请按你的系统选择一组安装命令，在终端中执行：\n"
        "Windows（需已安装 winget）：\n"
        "  winget install --id Gyan.FFmpeg --exact\n"
        "macOS（需已安装 Homebrew）：\n"
        "  brew install ffmpeg\n"
        "Ubuntu / Debian：\n"
        "  sudo apt-get update && sudo apt-get install -y ffmpeg\n"
        "安装后请重新打开终端；若已安装但仍报错，请将 ffmpeg 和 ffprobe 所在目录加入 PATH。\n"
        "在用于启动 CaptionCut 的同一终端中，逐行执行以下检查命令：\n"
        "  ffmpeg -version\n"
        "  ffprobe -version\n"
        "两条命令均显示版本信息后，重新启动 CaptionCut 并重试导出。"
    )
