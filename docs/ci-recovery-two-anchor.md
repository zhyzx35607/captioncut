# 双锚点字幕校正 CI 验收记录

## 原失败与日志阻塞

- 脱敏失败提交：`4d43d397b1b35f39329cb6fdeece26f66098a22e`（Actions #156）和 `29cf3f9f11f9244412c9eba60fb7eb691c4961dd`（Actions #157）。
- 两次失败步骤均为“实跑双锚点字幕校正 CLI、网页预览与 SRT/VTT 下载”，原失败提交的工作流调用了当时的双锚点实跑脚本。该脚本已被当前分支的 `scripts/smoke_calibration_recovery.sh` 替代。
- 可见错误仅为 `Process completed with exit code 1.`。完整步骤日志和 Python 异常不可取得：当前 `gh auth status` 显示未登录，匿名 GitHub API 请求返回 `403`（API 速率限制已耗尽）。
- 因此原始错误、根因和针对该根因的修复均未证实。本次改动增加回归覆盖和新的端到端实跑，不修改字幕校正核心逻辑；不得将其描述为已修复原 CI 故障。取得原日志后仍需根据完整异常确认并修复根因。

## 复现与本轮验证

当前分支的工作流使用以下针对性回归和原创样例端到端脚本：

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

### 最终证据文件与 SHA

复审时应检查同一证据目录中的以下文件，而不是旧版的 `calibration-preview.png`：

- `playwright-download-smoke.log`：Playwright 下载冒烟的完整 stdout/stderr，以及脚本打印的 CLI、预览、播放、SRT/VTT 回读和浏览器健康结果。
- `cli-retime.log`：实际 `python -m captioncut retime` 命令、完整 stdout、完整 stderr 和退出码。
- `calibration-before.png`、`calibration-after.png`：网页应用校准前后的同一编辑器区域截图。
- `calibration-verification.json`：逐条时间戳、下载接口字节比对、浏览器错误列表、上述文件名和 `head_sha_at_smoke`。
- `命令行双锚点校正.srt`、下载得到的 SRT/VTT、`server.log` 和 `exit-code.txt`：用于独立回读和确认脚本退出状态。

报告中的 `head_sha_at_smoke` 是脚本启动时在源代码仓库执行 `git rev-parse HEAD` 得到的真实 SHA；它不是手工填写的占位符。若先在源代码提交上实跑，再把日志、截图和 JSON 作为证据提交，随后增加证据文件会产生一个新的最终提交 SHA，这是 Git 的正常行为。复审时应同时记录 `head_sha_at_smoke`（证明冒烟所用源代码）和最终提交 SHA（证明提交内容）；两者不同不能把冒烟结果冒称为最终提交的 CI 结果。需要验证最终提交本身时，可在最终提交上再次运行同一命令，并将 `CAPTIONCUT_SMOKE_ARTIFACT_DIR` 指向仓库外临时目录。

## 验收边界

只有在完整原日志可取得、根因修复已实现，并且最终提交对应的工作流检查通过后，才能宣称原 CI 故障已修复。当前本地端到端成功仅证明本轮样例路径可运行，不替代原失败复现、完整工作流或最终提交的 CI 结果。

## 第三轮导出冒烟复跑记录

- 本地失败运行提交：`50a9451d19b8da8f82ea49df9533162232471aeb`；步骤“实跑脱敏字幕视频导出”；命令 `bash scripts/smoke_ci_export_recovery.sh`；运行时间 `2026-12-16T18:23:22Z`。
- 下列错误已脱敏，仅将本机工作区绝对路径替换为 `<WORKSPACE>`；其余解析、重试与连接错误完整保留：

  ```text
  error: Failed to build `captioncut @ file:///<WORKSPACE>`
    cause: Failed to resolve requirements from `build-system.requires`
    cause: No solution found when resolving: `hatchling>=1.26`
    cause: Request failed after 3 retries in 10.0s
    cause: Failed to fetch: https://pypi.org/simple/hatchling/
    cause: error sending request for url (https://pypi.org/simple/hatchling/)
    cause: client error (Connect)
    cause: tcp connect error
    cause: Connection refused (os error 111)
  ```

- 该本地失败发生在隔离临时目录没有预热 UV 缓存且外网连接被拒绝时，尚未进入字幕/视频导出断言；它不能证明 GitHub Actions 原故障的根因。已在相同提交上将 `TMPDIR` 指向含已填充缓存的临时目录并设置 `UV_OFFLINE=1`，用同一命令复跑成功：生成视频及 SRT，校验导出字幕、`640×360` 画幅、`4.000` 秒、AAC 音轨和完整解码均通过。失败与复跑完整输出保存在本机临时目录 `round3-full-ci/18-export-smoke.log` 和 `round3-full-ci/18-export-smoke-retry.log`。
- 同一提交上，工作流其余末尾步骤 `tests/test_vertical_reframe_smoke.py`、`tests/test_video_preview.py`、`scripts/smoke_subtitle_burn_preview.py` 和字幕文本替换回归均通过；逐步日志位于本机临时目录 `round3-full-ci/19-vertical-reframe.log` 至 `round3-full-ci/22-caption-replace.log`。原始 Actions 日志访问限制仍如上所述，故不将本地缓存失败冒称为原 Actions 失败。
