"""基于本地低分辨率视频帧生成主体跟随取景轨迹。"""

from __future__ import annotations

import math
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

from ..video.render import VideoError, _binary, _video_info

_FRAME_WIDTH = 160
_FRAME_HEIGHT = 90
_FRAME_SIZE = _FRAME_WIDTH * _FRAME_HEIGHT
_MAX_FRAMES = 240


@dataclass(frozen=True)
class TrackPoint:
    """源视频某一时刻的主体中心，x 和 y 均为 0 到 1 的归一化坐标。"""

    time: float
    x: float
    y: float


@dataclass(frozen=True)
class ReframeTrajectory:
    """按时间排序的主体中心轨迹。"""

    points: tuple[TrackPoint, ...]

    def at(self, time: float) -> tuple[float, float]:
        """线性插值获取指定源视频时刻的主体中心。"""

        if not self.points:
            return 0.5, 0.5
        try:
            timestamp = float(time)
        except (TypeError, ValueError) as error:
            raise ValueError("轨迹查询时间必须是有效秒数。") from error
        if not math.isfinite(timestamp):
            raise ValueError("轨迹查询时间必须是有效秒数。")
        if timestamp <= self.points[0].time:
            point = self.points[0]
            return point.x, point.y
        if timestamp >= self.points[-1].time:
            point = self.points[-1]
            return point.x, point.y
        for left, right in zip(self.points, self.points[1:]):
            if left.time <= timestamp <= right.time:
                fraction = (timestamp - left.time) / (right.time - left.time)
                return (
                    left.x + (right.x - left.x) * fraction,
                    left.y + (right.y - left.y) * fraction,
                )
        point = self.points[-1]
        return point.x, point.y


def _read_frames(video: Path, duration: float) -> tuple[list[bytes], float]:
    # Short clips need enough samples to follow motion between adjacent frames.
    # Keep the total bounded for longer recordings.
    interval = max(0.1, duration / (_MAX_FRAMES - 1))
    command = [
        _binary("ffmpeg"),
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(video.resolve()),
        "-an",
        "-sn",
        "-dn",
        "-vf",
        f"fps=1/{interval:.6f},scale={_FRAME_WIDTH}:{_FRAME_HEIGHT}:flags=area,format=gray",
        "-frames:v",
        str(_MAX_FRAMES),
        "-f",
        "rawvideo",
        "-pix_fmt",
        "gray",
        "-",
    ]
    result = subprocess.run(command, check=False, capture_output=True)
    if result.returncode != 0:
        details = result.stderr.decode("utf-8", errors="replace").strip()
        raise VideoError(f"无法读取主体跟随分析画面：{details or 'FFmpeg 执行失败'}")
    frame_count, remainder = divmod(len(result.stdout), _FRAME_SIZE)
    if remainder:
        raise VideoError("FFmpeg 返回了不完整的视频分析画面。")
    if frame_count == 0:
        raise VideoError("视频中没有可用于主体跟随分析的画面。")
    frames = [
        result.stdout[index * _FRAME_SIZE : (index + 1) * _FRAME_SIZE]
        for index in range(frame_count)
    ]
    return frames, interval


def _foreground_components(
    frame: bytes, background: list[float], threshold: float
) -> list[tuple[float, float, int, float, float]]:
    """从背景差分提取区域，返回中心、像素数、差值与当前画面局部对比度。"""

    mask = bytearray(_FRAME_SIZE)
    for index, pixel in enumerate(frame):
        if abs(pixel - background[index]) >= threshold:
            mask[index] = 1

    # 扩大一像素以连接主体边缘，减少编码噪声造成的碎片。
    expanded = bytearray(mask)
    for y in range(_FRAME_HEIGHT):
        row_offset = y * _FRAME_WIDTH
        for x in range(_FRAME_WIDTH):
            index = row_offset + x
            if not mask[index]:
                continue
            for neighbor_y in range(max(0, y - 1), min(_FRAME_HEIGHT, y + 2)):
                neighbor_offset = neighbor_y * _FRAME_WIDTH
                for neighbor_x in range(max(0, x - 1), min(_FRAME_WIDTH, x + 2)):
                    expanded[neighbor_offset + neighbor_x] = 1

    visited = bytearray(_FRAME_SIZE)
    components: list[tuple[float, float, int, float, float]] = []
    for start in range(_FRAME_SIZE):
        if not expanded[start] or visited[start]:
            continue
        stack = [start]
        visited[start] = 1
        count = 0
        total_x = 0
        total_y = 0
        total_difference = 0.0
        total_luminance = 0
        min_x = _FRAME_WIDTH
        min_y = _FRAME_HEIGHT
        max_x = 0
        max_y = 0
        while stack:
            index = stack.pop()
            y, x = divmod(index, _FRAME_WIDTH)
            count += 1
            total_x += x
            total_y += y
            total_difference += abs(frame[index] - background[index])
            total_luminance += frame[index]
            min_x = min(min_x, x)
            min_y = min(min_y, y)
            max_x = max(max_x, x)
            max_y = max(max_y, y)
            for neighbor_y in range(max(0, y - 1), min(_FRAME_HEIGHT, y + 2)):
                neighbor_offset = neighbor_y * _FRAME_WIDTH
                for neighbor_x in range(max(0, x - 1), min(_FRAME_WIDTH, x + 2)):
                    neighbor = neighbor_offset + neighbor_x
                    if expanded[neighbor] and not visited[neighbor]:
                        visited[neighbor] = 1
                        stack.append(neighbor)
        if 8 <= count <= _FRAME_SIZE * 0.3:
            ring_total = 0
            ring_count = 0
            ring_y_start = max(0, min_y - 2)
            ring_y_end = min(_FRAME_HEIGHT - 1, max_y + 2)
            ring_x_start = max(0, min_x - 2)
            ring_x_end = min(_FRAME_WIDTH - 1, max_x + 2)
            for ring_y in range(ring_y_start, ring_y_end + 1):
                for ring_x in range(ring_x_start, ring_x_end + 1):
                    if min_x - 1 <= ring_x <= max_x + 1 and min_y - 1 <= ring_y <= max_y + 1:
                        continue
                    ring_total += frame[ring_y * _FRAME_WIDTH + ring_x]
                    ring_count += 1
            inside_average = total_luminance / count
            outside_average = ring_total / ring_count if ring_count else inside_average
            components.append(
                (
                    total_x / count / _FRAME_WIDTH,
                    total_y / count / _FRAME_HEIGHT,
                    count,
                    total_difference / count,
                    abs(inside_average - outside_average),
                )
            )
    return components


def _select_subject(
    components: list[tuple[float, float, int, float, float]],
    previous: tuple[float, float] | None,
) -> tuple[float, float] | None:
    if not components:
        return None
    best_position = None
    best_score = -1.0
    for x, y, area, difference, local_contrast in components:
        # 当前画面中仍有清晰边缘的区域优先于已离开的背景残影。
        score = math.sqrt(area) * (local_contrast + min(12.0, difference * 0.12) + 1)
        if previous is not None:
            distance = math.hypot(x - previous[0], y - previous[1])
            score /= 1 + distance * 6
        if score > best_score:
            best_score = score
            best_position = (x, y)
    return best_position


def _smooth_track(points: list[TrackPoint]) -> list[TrackPoint]:
    """Remove isolated detector jumps without delaying the underlying motion."""

    if len(points) < 3:
        return points
    smoothed = [points[0]]
    for index in range(1, len(points) - 1):
        previous, current, following = points[index - 1 : index + 2]
        median_x = sorted((previous.x, current.x, following.x))[1]
        median_y = sorted((previous.y, current.y, following.y))[1]
        smoothed.append(
            TrackPoint(
                current.time,
                median_x,
                median_y,
            )
        )
    smoothed.append(points[-1])
    return smoothed


def analyze_subject(video: str | os.PathLike[str]) -> ReframeTrajectory:
    """分析本地视频中的主要连贯前景目标并生成随时间变化的取景中心。

    分析在 FFmpeg 中将画面缩小为灰度帧，再以缓慢更新的背景差分识别
    连通前景区域。算法不依赖外部模型，适合主体与背景有明显区分的视频。
    """

    source = Path(video).expanduser()
    duration, _ = _video_info(source)
    frames, interval = _read_frames(source, duration)
    background = [float(pixel) for pixel in frames[0]]
    previous_position: tuple[float, float] | None = None
    first_detected_position: tuple[float, float] | None = None
    previous_frame = frames[0]
    points: list[TrackPoint] = []

    for index, frame in enumerate(frames):
        timestamp = min(duration, index * interval)
        if index == 0:
            points.append(TrackPoint(timestamp, 0.5, 0.5))
            continue

        differences = [abs(pixel - background[position]) for position, pixel in enumerate(frame)]
        average_difference = sum(differences) / _FRAME_SIZE
        if average_difference > 48:
            # 镜头切换时重置背景，避免整幅画面被误判成主体。
            background = [float(pixel) for pixel in frame]
            previous_frame = frame
            position = previous_position or (0.5, 0.5)
            points.append(TrackPoint(timestamp, *position))
            continue

        threshold = max(12.0, min(36.0, average_difference * 2.2))
        components = _foreground_components(frame, background, threshold)
        position = _select_subject(components, previous_position)

        if position is None:
            # 低对比主体仍可由相邻采样帧中的连贯运动边缘提示位置。
            motion_background = [float(pixel) for pixel in previous_frame]
            motion_components = _foreground_components(frame, motion_background, 18.0)
            position = _select_subject(motion_components, previous_position)

        if position is not None and first_detected_position is None:
            first_detected_position = position
        if position is None:
            position = previous_position or (0.5, 0.5)
        elif previous_position is not None:
            position = (
                previous_position[0] * 0.3 + position[0] * 0.7,
                previous_position[1] * 0.3 + position[1] * 0.7,
            )

        points.append(TrackPoint(timestamp, *position))
        previous_position = position
        previous_frame = frame

        for pixel_index, pixel in enumerate(frame):
            rate = 0.02 if differences[pixel_index] >= threshold else 0.12
            background[pixel_index] += (pixel - background[pixel_index]) * rate

    if first_detected_position is not None and points:
        points[0] = TrackPoint(points[0].time, *first_detected_position)
    return ReframeTrajectory(tuple(_smooth_track(points)))


__all__ = ["ReframeTrajectory", "TrackPoint", "analyze_subject"]
