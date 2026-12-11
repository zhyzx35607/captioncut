# 自动跟随主体样片

[原创横屏源片](original.mp4)由 `generate_sample.py` 合成，画面为 640×360、1.5 秒。亮绿色竖形主体从画面左侧向右移动。[网页导出的竖屏样片](portrait-auto-follow.mp4)使用 CaptionCut 的自动主体跟随入口生成。

## 在网页中体验

从仓库根目录生成源片并启动 CaptionCut 网页：

```bash
uv run python examples/subject_reframe/generate_sample.py --output /tmp/captioncut-subject-reframe-original.mp4
uv run captioncut serve
```

在浏览器中打开本地地址并导入生成的 MP4。在“输出比例”中选择 9:16，在构图方式中选择“自动跟随主体”。等待分析完成后播放预览检查取景框是否随绿色主体向右移动，再点击“导出视频”。

## 自动复现网页导出与播放验证

需要 FFmpeg、ffprobe、uv、Playwright 和 Playwright Chromium。安装项目开发依赖和浏览器后，在仓库根目录运行端到端测试：

```bash
uv sync --locked --group dev
uv run python -m playwright install chromium
uv run pytest -q tests/test_subject_reframe_smoke.py::test_web_auto_follow_tracks_moving_subject_and_exports_playable_portrait --basetemp=/tmp/captioncut-subject-reframe-validation
```

测试会调用样片生成脚本，通过 `captioncut serve` 网页选择自动跟随、检查移动预览并实际导出 MP4。随后测试在 Chromium 中播放下载成片，并用 ffprobe 检查画幅和时长、用 FFmpeg 完整解码成片，以及检查 0.3 秒和 1.2 秒处的绿色主体居中情况。

## 实测结果

2026-12-11 在本仓库运行上述端到端测试，结果为 `1 passed in 135.30s`。网页导出的 H.264 成片为 198×352、24 fps、1.500 秒，画幅为 9:16。Chromium 播放时间超过 0.3 秒，FFmpeg 全片解码通过，测试在 0.3 秒和 1.2 秒处均确认主体位于画面中心附近。

导出成片的复查命令如下：

```bash
ffprobe -v error -show_entries stream=codec_name,width,height,pix_fmt:format=duration -of default=noprint_wrappers=1 examples/subject_reframe/portrait-auto-follow.mp4
ffmpeg -v error -i examples/subject_reframe/portrait-auto-follow.mp4 -f null -
```

测试运行目录中的原始导出文件位于 `/tmp/captioncut-subject-reframe-validation/test_web_auto_follow_tracks_mo0/自动跟随竖屏成片.mp4`。仓库中的 `portrait-auto-follow.mp4` 是同一次网页导出，用于直接查看和复查。
