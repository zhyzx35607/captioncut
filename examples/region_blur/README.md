# 局部打码样例

本目录展示手动框选固定区域、按时间启停模糊并导出新视频的完整流程。样片由仓库中的 FFmpeg 脚本合成，不含真实个人信息或外部素材：两条静态文字分别模拟电话号码和地址，黄色方块则在画面下方移动，用于说明打码框不会跟踪画面中的移动物体。

## 生成原片

需要已安装 FFmpeg 和 ffprobe。在仓库根目录运行：

```bash
python3 examples/region_blur/generate_sample.py \
  --output /tmp/captioncut-region-blur-original.mp4
```

生成的视频为 640×360、约 3 秒，包含 H.264 画面和 AAC 合成音轨。脚本的所有文案和帮助信息均为简体中文，文字样例本身使用英文占位内容以便清楚展示两个独立区域。

## 在网页中框选、预览和导出

在仓库根目录启动网页服务：

```bash
captioncut serve
```

在浏览器打开终端显示的本地地址，导入刚生成的 MP4。在视频画面中新增两个打码框：一个覆盖左侧文字（大约 x=32、y=110、宽 270、高 60 像素），另一个覆盖右侧文字（大约 x=338、y=110、宽 270、高 60 像素）。这里的坐标以 640×360 原视频左上角为原点，框选时只需按画面中的白色文字底框拖动，之后可拖动框体或角点微调。

将左侧区域的开始时间设为 0 秒、结束时间设为 3 秒，使其覆盖全片；将右侧区域设为 1 至 2 秒，并将两个区域的模糊强度调至 16。分别把预览时间设为 0.5、1.5 和 2.5 秒并生成实际预览帧：左侧文字应始终模糊，右侧文字只在 1.5 秒模糊。1.5 秒的预览效果见[预览帧](preview.jpg)。确认范围后导出打码视频。浏览器下载的成片可以重命名为 `blurred.mp4`。

仓库随附的[原片](original.mp4)、[预览帧](preview.jpg)和[打码成片](blurred.mp4)是可直接查看的运行示例。使用 ffprobe 可检查随附原片和成片的规格：两者均为 640×360、约 3 秒，包含 H.264 视频和 AAC 音轨；重新编码可能使成片时长相对原片有几毫秒差异。可用以下命令读取实际文件信息：

```bash
ffprobe -v error \
  -show_entries format=duration:stream=codec_type,codec_name,width,height \
  -of json examples/region_blur/original.mp4
ffprobe -v error \
  -show_entries format=duration:stream=codec_type,codec_name,width,height \
  -of json examples/region_blur/blurred.mp4
```

若要确认操作没有改动原片，可在导出前后分别计算导入源文件的哈希值；两次结果应一致。导出目标应选为新文件。打码区域固定在画面坐标上，不会识别或跟踪移动的人、物体或文字；目标离开框选位置后，模糊也仍留在原位置。需要覆盖其他位置时，请手动新增区域并设置各自的生效时间。
