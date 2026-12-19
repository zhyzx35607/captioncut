#!/usr/bin/env python3
"""通过 PATH 中安装后的 CLI 验证字幕截取归零及相邻功能回归。"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SOURCE_SRT = (
    "11\n00:00:50,000 --> 00:00:55,000\n区间之前\n\n"
    "22\n00:00:58,000 --> 00:01:00,000\n恰好结束于起点\n\n"
    "37\n00:00:59,000 --> 00:01:02,000\n跨越起点\n保留第二行\n\n"
    "49\n00:01:03,000 --> 00:01:05,000\n完整位于区间内\n\n"
    "58\n00:01:08,000 --> 00:01:12,000\n跨越终点\n\n"
    "76\n00:01:10,000 --> 00:01:13,000\n恰好开始于终点\n\n"
    "91\n00:01:15,000 --> 00:01:18,000\n区间之后\n"
)
EXPECTED_SRT = (
    "1\n00:00:00,000 --> 00:00:02,000\n跨越起点\n保留第二行\n\n"
    "2\n00:00:03,000 --> 00:00:05,000\n完整位于区间内\n\n"
    "3\n00:00:08,000 --> 00:00:10,000\n跨越终点\n"
)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def run_cli(
    arguments: list[str], work_dir: Path, environment: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["captioncut", *arguments],
        cwd=work_dir,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )


def require_success(result: subprocess.CompletedProcess[str]) -> None:
    require(
        result.returncode == 0,
        f"命令失败（退出码 {result.returncode}）：{' '.join(result.args)}\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}",
    )


def verify_regressions(work_dir: Path, environment: dict[str, str], excerpt: Path) -> None:
    split_dir = work_dir / "split"
    require_success(
        run_cli(
            ["srt-split", str(excerpt), "--per-file", "2", "--output-dir", str(split_dir)],
            work_dir,
            environment,
        )
    )
    split_files = sorted(split_dir.iterdir())
    expected_groups = (
        "1\n00:00:00,000 --> 00:00:02,000\n跨越起点\n保留第二行\n\n"
        "2\n00:00:03,000 --> 00:00:05,000\n完整位于区间内\n",
        "1\n00:00:08,000 --> 00:00:10,000\n跨越终点\n",
    )
    require(len(split_files) == 2, "拆分回归应恰好生成 2 份字幕。")
    require(
        [path.read_bytes() for path in split_files]
        == [group.encode("utf-8") for group in expected_groups],
        "拆分回归的 2/1 分组、连续编号、时间码或多行正文错误。",
    )

    calibrated = work_dir / "calibrated.srt"
    require_success(
        run_cli(
            [
                "retime", str(excerpt), "--source-a", "0", "--target-a", "1",
                "--source-b", "10", "--target-b", "11", "--output", str(calibrated),
            ],
            work_dir,
            environment,
        )
    )
    expected_calibrated = (
        "1\n00:00:01,000 --> 00:00:03,000\n跨越起点\n保留第二行\n\n"
        "2\n00:00:04,000 --> 00:00:06,000\n完整位于区间内\n\n"
        "3\n00:00:09,000 --> 00:00:11,000\n跨越终点\n"
    )
    require(calibrated.read_bytes() == expected_calibrated.encode("utf-8"), "两点校准回归错误。")
    require(excerpt.read_bytes() == EXPECTED_SRT.encode("utf-8"), "拆分或校准修改了截取源字幕。")

    quality_source = work_dir / "quality.srt"
    quality_bytes = (
        "1\n00:00:01,000 --> 00:00:03,000\n正常字幕\n\n"
        "2\n00:00:00,750 --> 00:00:01,250\n这是一条需要很快阅读的字幕内容\n\n"
        "3\n00:00:08,000 --> 00:00:09,000\n结束\n"
    ).encode("utf-8")
    quality_source.write_bytes(quality_bytes)
    report_path = work_dir / "quality.md"
    require_success(
        run_cli(
            ["lint", str(quality_source), "--quality", "--format", "markdown", "--output", str(report_path)],
            work_dir,
            environment,
        )
    )
    report = report_path.read_text(encoding="utf-8")
    for expected in (
        "# 字幕质量检查报告", "- 问题数量：4",
        "| 2 | 1 | 0.750–1.250 秒 | 1.000–3.000 秒 | 0.750–1.250 秒 | 字幕时间顺序倒退 |",
        "| 1 | 2 | 1.000–3.000 秒 | 0.750–1.250 秒 | 1.000–1.250 秒 | 字幕重叠 |",
        "| 3 | 1 | 8.000–9.000 秒 | 1.000–3.000 秒 | 3.000–8.000 秒 | 字幕空档 |",
        "| 2 | — | 0.750–1.250 秒 | — | 0.750–1.250 秒 | 阅读速度 |",
    ):
        require(expected in report, f"质量报告回归缺少预期内容：{expected}")
    require(quality_source.read_bytes() == quality_bytes, "质量报告修改了源字幕。")


def main() -> int:
    executable = shutil.which("captioncut")
    require(executable is not None, "PATH 中没有已安装的 captioncut，请先安装项目。")
    temporary_root = Path(os.environ.get("TMPDIR", tempfile.gettempdir())).resolve()
    with tempfile.TemporaryDirectory(prefix="captioncut-excerpt-", dir=temporary_root) as temporary:
        work_dir = Path(temporary)
        home_dir = work_dir / "home"
        home_dir.mkdir()
        environment = os.environ.copy()
        environment.pop("PYTHONPATH", None)
        environment.update(
            HOME=str(home_dir), XDG_CONFIG_HOME=str(home_dir / ".config"),
            TMPDIR=str(work_dir), PYTHONUTF8="1",
        )
        source = work_dir / "原始字幕.srt"
        original = ("\ufeff" + SOURCE_SRT.replace("\n", "\r\n")).encode("utf-8")
        source.write_bytes(original)
        output = work_dir / "excerpt.srt"
        require_success(
            run_cli(
                [
                    "subtitle-excerpt", str(source), "--start", "00:01:00,000",
                    "--end", "00:01:10,000", "--output", str(output),
                ],
                work_dir,
                environment,
            )
        )
        require(
            output.read_bytes() == EXPECTED_SRT.encode("utf-8"),
            "截取必须精确保留 3 条：0–2、3–5、8–10 秒，连续编号、多行正文且无贴边/区间外字幕。",
        )
        require(source.read_bytes() == original, "成功截取修改了源字幕字节。")

        protected = work_dir / "protected.srt"
        protected_bytes = b"existing output must not be overwritten\r\n"
        protected.write_bytes(protected_bytes)
        invalid_output = work_dir / "invalid.srt"
        for start, end, expected_message in (
            ("00:01:10,000", "00:01:00,000", "结束时间必须大于开始时间"),
            ("00:01:00,000", "00:01:00,000", "结束时间必须大于开始时间"),
            ("不是时间", "00:01:10,000", "开始时间必须是非负有限秒数"),
            ("-1", "10", "开始时间必须是非负有限秒数"),
            ("00:02:00,000", "00:02:10,000", "没有具有正时长交集的字幕"),
        ):
            result = run_cli(
                ["subtitle-excerpt", str(source), "--start", start, "--end", end, "--output", str(invalid_output)],
                work_dir,
                environment,
            )
            message = result.stdout + result.stderr
            require(result.returncode != 0, f"非法或无命中区间不应成功：{start}–{end}")
            require(expected_message in message, f"缺少具体的时间范围错误说明：{message}")
            require(re.search(r"[\u3400-\u9fff]", message) is not None, f"错误必须有中文说明：{message}")
            require("Traceback" not in message, f"错误不应向用户显示堆栈：{message}")
            require(not invalid_output.exists(), "非法或无命中区间不应生成输出文件。")
            require(protected.read_bytes() == protected_bytes, "失败截取覆盖了已有输出。")
            require(source.read_bytes() == original, "失败截取修改了源字幕字节。")

        result = run_cli(
            ["subtitle-excerpt", str(source), "--start", "60", "--end", "70", "--output", str(protected)],
            work_dir,
            environment,
        )
        require(result.returncode != 0, "已有输出必须拒绝覆盖。")
        require("输出文件已存在" in result.stdout + result.stderr, "已有输出应提供中文提示。")
        require(protected.read_bytes() == protected_bytes, "已有输出文件被覆盖。")
        result = run_cli(
            ["subtitle-excerpt", str(source), "--start", "60", "--end", "70", "--output", str(source)],
            work_dir,
            environment,
        )
        message = result.stdout + result.stderr
        require(result.returncode != 0, "输入输出同路径必须拒绝执行。")
        require(re.search(r"[\u3400-\u9fff]", message) is not None, "同路径错误必须有中文说明。")
        require("Traceback" not in message, f"同路径错误不应显示堆栈：{message}")
        require(source.read_bytes() == original, "输入输出同路径破坏了源字幕。")
        verify_regressions(work_dir, environment, output)
        require(source.read_bytes() == original, "回归完成后源字幕字节发生改变。")

    print(f"字幕截取归零 CLI 冒烟通过（{executable}）：3 条/10 秒、精确边界、多行、连续编号、中文错误与源文件保护；拆分、校准、质量报告回归通过。")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, subprocess.SubprocessError, ValueError) as error:
        print(f"字幕截取归零冒烟失败：{error}", file=sys.stderr)
        raise SystemExit(1) from error
