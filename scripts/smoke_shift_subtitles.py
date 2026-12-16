#!/usr/bin/env python3
"""Exercise selected-cue subtitle shifting through the real CLI."""

from __future__ import annotations

import math
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOT = PROJECT_ROOT / "src"
sys.path.insert(0, str(SOURCE_ROOT))

from captioncut.subtitles import read_srt  # noqa: E402


def run(
    command: list[str], *, uv_environment: Path
) -> subprocess.CompletedProcess[str]:
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        path for path in (str(SOURCE_ROOT), environment.get("PYTHONPATH")) if path
    )
    environment["UV_PROJECT_ENVIRONMENT"] = str(uv_environment)
    result = subprocess.run(
        command,
        cwd=PROJECT_ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
        env=environment,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"Command failed ({result.returncode}): {' '.join(command)}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def main() -> int:
    if shutil.which("uv") is None:
        raise RuntimeError("uv is required to run the CaptionCut CLI smoke test.")

    cli = ["uv", "run", "--no-sync", "python", "-m", "captioncut"]
    source_text = (
        "1\n00:00:01,125 --> 00:00:01,875\nFirst cue\n\n"
        "2\n00:00:02,000 --> 00:00:02,750\nSelected cue two\n\n"
        "3\n00:00:04,250 --> 00:00:05,500\nSelected cue three\n\n"
        "4\n00:01:02,100 --> 00:01:03,200\nLast cue\n"
    )
    offset = 0.5
    selected_indexes = {1, 2}

    with tempfile.TemporaryDirectory(prefix="captioncut-shift-subtitles-") as temporary:
        work_dir = Path(temporary)
        uv_environment = work_dir / "uv-environment"
        input_path = work_dir / "input.srt"
        output_path = work_dir / "shifted.srt"
        input_path.write_text(source_text, encoding="utf-8")
        original_bytes = input_path.read_bytes()
        original_cues = read_srt(input_path)

        options = [
            str(input_path),
            str(output_path),
            "--offset",
            str(offset),
            "--cue-range",
            "2:3",
        ]
        preview = run(
            [*cli, "shift-subtitles", *options, "--preview-only"],
            uv_environment=uv_environment,
        )
        require(preview.stdout.strip(), "Preview-only command returned no preview output.")
        require(not output_path.exists(), "Preview-only command unexpectedly created output.")
        require(input_path.read_bytes() == original_bytes, "Preview-only command modified the input.")

        run([*cli, "shift-subtitles", *options], uv_environment=uv_environment)
        require(output_path.is_file(), "Export command did not create the shifted SRT.")
        shifted_cues = read_srt(output_path)
        require(
            len(shifted_cues) == len(original_cues),
            f"Cue count changed: expected {len(original_cues)}, got {len(shifted_cues)}.",
        )

        for index, (original, shifted) in enumerate(
            zip(original_cues, shifted_cues, strict=True)
        ):
            if index in selected_indexes:
                require(
                    math.isclose(shifted.start, original.start + offset, abs_tol=0.0005)
                    and math.isclose(shifted.end, original.end + offset, abs_tol=0.0005),
                    f"Selected cue {index + 1} did not shift by {offset} seconds: "
                    f"{original} -> {shifted}.",
                )
            else:
                require(
                    shifted.start == original.start and shifted.end == original.end,
                    f"Unselected cue {index + 1} timecodes changed: "
                    f"{original} -> {shifted}.",
                )
            require(
                math.isfinite(shifted.start)
                and math.isfinite(shifted.end)
                and shifted.start >= 0
                and shifted.end > shifted.start,
                f"Output cue {index + 1} has invalid timestamps: {shifted}.",
            )
            require(
                shifted.text == original.text,
                f"Cue {index + 1} text changed: {original.text!r} -> {shifted.text!r}.",
            )

    print("Subtitle shift smoke passed: preview-only and selected-cue export are valid.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
