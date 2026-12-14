#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
WORK_DIR="$(mktemp -d "${TMPDIR:?TMPDIR must be set}/captioncut-subtitle-lint.XXXXXX")"
trap 'rm -rf -- "$WORK_DIR"' EXIT

export PYTHONPATH="$ROOT/src${PYTHONPATH:+:$PYTHONPATH}"

input="$WORK_DIR/sample.srt"
vtt_input="$WORK_DIR/sample.vtt"
json_report="$WORK_DIR/report.json"
markdown_report="$WORK_DIR/report.md"
cat >"$input" <<'SRT'
1
00:00:01,000 --> 00:00:03,000
正常字幕

2
00:00:02,000 --> 00:00:04,000
重叠字幕

3
00:00:05,000 --> 00:00:06,000
这是一条很长的字幕内容
SRT

cat >"$vtt_input" <<'VTT'
WEBVTT

00:00:01.000 --> 00:00:03.000
Normal cue

00:00:02.000 --> 00:00:04.000
Overlap

00:00:05.000 --> 00:00:06.000
This subtitle line is too long
VTT

python -m captioncut lint "$input" --format json --max-chars 10 --output "$json_report"
python -m captioncut lint "$vtt_input" --format markdown --max-chars 10 --output "$markdown_report"
python - "$json_report" "$markdown_report" <<'PY'
import json
import sys
from pathlib import Path

json_report = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
assert json_report["format"] == "srt"
assert json_report["issue_count"] == 2
assert [
    (issue["issue_type"], issue["subtitle_index"], issue["line_number"])
    for issue in json_report["issues"]
] == [("overlong_text", 3, 10), ("overlap", 2, 6)]

markdown = Path(sys.argv[2]).read_text(encoding="utf-8")
assert markdown.startswith("# 字幕检查报告\n")
assert "- 格式：vtt" in markdown
assert "- 问题数量：2" in markdown
assert "| 3 | 9 | 00:00:05.000 --> 00:00:06.000 | This subtitle line is too long | overlong_text |" in markdown
assert "| 2 | 6 | 00:00:02.000 --> 00:00:04.000 | Overlap | overlap |" in markdown
print("字幕检查 CLI 冒烟通过：SRT/JSON 与 VTT/Markdown 均包含预期问题。")
PY
