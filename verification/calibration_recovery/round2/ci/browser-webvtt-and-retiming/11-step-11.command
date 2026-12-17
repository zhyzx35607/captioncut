uv run pytest -q tests/test_batch_time_shift_cli.py tests/test_batch_time_shift_web.py
uv run python scripts/smoke_batch_time_shift.py
uv run python scripts/smoke_subtitle_offset.py
