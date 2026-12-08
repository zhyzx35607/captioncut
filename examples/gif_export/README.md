# GIF 导出示例

`sample.mp4` 是用 FFmpeg 滤镜绘制的原创几何动画，无需网络下载、字幕识别服务或模型密钥。它时长 8 秒，画面为 640×360。

在仓库根目录安装项目后，运行下面的命令启动本地网页：

```bash
./examples/gif_export/一键启动.sh
```

浏览器访问 <http://127.0.0.1:8765/>，选择本目录中的 `sample.mp4`，拖动片段范围，调整输出宽度和帧率，生成预览后下载 GIF。终端按 `Ctrl-C` 关闭服务。

也可以用命令行导出 1 到 5 秒的片段：

```bash
python -m captioncut.gif_export examples/gif_export/sample.mp4 \
  -o /tmp/captioncut-片段.gif --start 1 --end 5 --width 480 --fps 12
```

查看所有命令行参数：

```bash
python -m captioncut.gif_export --help
```
