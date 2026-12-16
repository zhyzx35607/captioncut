# 双锚点字幕校正 CI 验收记录

## 原失败与日志阻塞

- 脱敏失败提交：`4d43d397b1b35f39329cb6fdeece26f66098a22e`（Actions #156）和 `29cf3f9f11f9244412c9eba60fb7eb691c4961dd`（Actions #157）。
- 两次失败步骤均为“实跑双锚点字幕校正 CLI、网页预览与 SRT/VTT 下载”，工作流调用 `uv run python scripts/smoke_two_anchor_sync.py --artifacts-dir "$RUNNER_TEMP/two-anchor-sync"`。
- 可见错误仅为 `Process completed with exit code 1.`。完整步骤日志和 Python 异常不可取得：当前 `gh auth status` 显示未登录，匿名 GitHub API 请求返回 `403`（API 速率限制已耗尽）。
- 因此原始错误、根因和针对该根因的修复均未证实。本次改动增加回归覆盖和新的端到端实跑，不修改字幕校正核心逻辑；不得将其描述为已修复原 CI 故障。取得原日志后仍需根据完整异常确认并修复根因。

## 复现与本轮验证

在原失败提交检出后，可按失败工作流重跑：

```bash
uv run pytest -q tests/test_two_point_retiming.py tests/test_two_point_retiming_cli.py tests/test_two_point_retiming_sample.py tests/test_two_point_retiming_ui.py
uv run python scripts/smoke_two_anchor_sync.py --artifacts-dir "$RUNNER_TEMP/two-anchor-sync"
```

本轮新增工作流步骤使用同一组针对性回归，并运行原创样例端到端脚本：

```bash
uv run pytest -q tests/test_two_point_retiming.py tests/test_two_point_retiming_cli.py tests/test_two_point_retiming_sample.py tests/test_two_point_retiming_ui.py
uv run bash scripts/smoke_calibration_recovery.sh
```

端到端脚本实际执行双锚点 CLI 校正、网页预览与应用、SRT/VTT 下载，并回读每条字幕时间；浏览器在 `9.10` 秒显示第 4 条字幕。原创样例使用源锚点 `2、12` 秒映射到目标锚点 `3、15` 秒。CLI、预览、下载的 SRT 与 VTT 共 7 条字幕，时间回读如下：

| 序号 | 字幕 | 起止时间（秒） |
| --- | --- | --- |
| 1 | 夜航者离开蓝色星港。 | 1.20–2.40 |
| 2 | 远处的金色信标开始闪烁。 | 3.00–4.20 |
| 3 | 飞船穿过一片安静的星云。 | 6.60–7.80 |
| 4 | 航线尽头出现新的光点。 | 9.00–10.20 |
| 5 | 引擎声渐渐融进宇宙的寂静。 | 12.60–13.80 |
| 6 | 旅程在晨光抵达前继续。 | 15.00–16.20 |
| 7 | 星港已经成为身后的微光。 | 19.80–21.00 |

该实跑的浏览器 console、page 和 HTTP 错误均为空；SRT 与 VTT 下载内容均与下载接口一致，三种读取结果的时间戳一致。可复核的完整逐条机器结果、下载文件、CLI 输出及浏览器截图由 `scripts/smoke_calibration_recovery.sh` 在 `CAPTIONCUT_SMOKE_ARTIFACT_DIR` 指定目录写出；报告文件名为 `calibration-verification.json`。

## 验收边界

只有在完整原日志可取得、根因修复已实现，并且最终提交对应的工作流检查通过后，才能宣称原 CI 故障已修复。当前本地端到端成功仅证明本轮样例路径可运行，不替代原失败复现、完整工作流或最终提交的 CI 结果。
