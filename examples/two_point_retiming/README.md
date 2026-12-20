# 双点字幕校准实跑样例

这个样例不依赖外部素材。脚本用 FFmpeg 生成一段 22 秒原创几何动画短片和一份人为设置了越播越慢漂移的 SRT 字幕。

先按[系统要求与安装](../../README.md#系统要求与安装)安装 CaptionCut 和 FFmpeg，并激活虚拟环境。以下 Bash 命令从仓库根目录运行，将样片、字幕和网页工作区全部放在临时目录，不改写仓库中的样例：

```bash
export TMPDIR="${TMPDIR:-$(mktemp -d)}"
mkdir -p "$TMPDIR"
WORK_DIR="$(mktemp -d "$TMPDIR/captioncut-two-point.XXXXXX")"
python3 examples/two_point_retiming/generate_sample.py --output-dir "$WORK_DIR/sample"
captioncut serve --workspace "$WORK_DIR/workspace"
```

1. 打开终端显示的地址，选择 `$WORK_DIR/sample/原创夜航短片.mp4`，再导入 `$WORK_DIR/sample/人为漂移字幕.srt`。
2. 在“双点校正字幕漂移”面板中，分别选择第 2 条和第 6 条字幕，将原字幕第 2 秒、第 12 秒对齐到视频第 3 秒、第 15 秒。
3. 检查自动更新的整轨预览；线性映射应把原第 7 秒字幕移动到第 9 秒。预览确认前，字幕和视频导出按钮不可用。
4. 点击“确认应用这条预览”后，播放器和导出共用校准结果；点击“撤销校正并恢复原时间”可恢复原始时间轴。
5. 重新应用后可导出 SRT、WebVTT 或视频。导出文件位于临时工作区的项目目录中，导入的原字幕文件不会被改写。

使用完毕后在终端按 `Ctrl+C` 退出服务，再运行 `rm -rf -- "$WORK_DIR"` 清理本次样片和工作区。CLI 校准示例和完整操作说明见[校准越播越偏的字幕](../../README.md#校准越播越偏的字幕)。

准备好开发依赖、FFmpeg 和可运行的 Playwright Chromium 后，可从仓库根目录运行双点校准回归与真实浏览器冒烟：

```bash
uv run python scripts/smoke_two_anchor_sync.py
```

该命令复用 Playwright 已有的浏览器缓存或当前 `PLAYWRIGHT_BROWSERS_PATH`，不会重复安装。首次配置开发环境或缺少匹配浏览器时，安装说明见[开发检查](../../README.md#开发检查)。
