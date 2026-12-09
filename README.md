# CaptionCut 本地字幕剪辑台

CaptionCut 是一款在本机运行的视频字幕剪辑工具。选择视频并导入 SRT 后，可以逐条修改字幕、定位预览画面、调整整体字幕时间、设置裁剪范围与字幕样式，再导出新 SRT 或烧录中文字幕的视频。原始文件会保留，所有处理都在本机完成。首版不包含语音识别或云服务。

## 功能

- 本地网页预览视频，导入并逐条编辑 SRT 字幕。
- 通过播放、时间定位和字幕列表跳转到对应画面。
- 按字幕章节标题或播放位置创建短片段，编辑名称、起止时间和顺序，逐段预览后批量导出视频及对应 SRT。
- 调整字幕整体偏移和视频片段起止时间，并编辑字体、字号、文字颜色、描边、背景与屏幕位置。
- 保存、重命名、删除字幕样式预设，并将预设快速应用到其他视频项目。
- 项目会保存字幕内容与当前样式，重启网页后可重新打开；样式预览与烧录视频使用相同设置。
- 单独导出字幕文件，或生成裁剪后带中文字幕的新视频。
- 将横屏画面裁成 9:16、1:1 或 16:9，可拖动取景框调整水平与垂直位置，并在网页中预览最终构图和输出分辨率。
- 用 `captioncut crop` 按相同比例和取景位置导出视频，保留时间范围与音轨，并将字幕绘制到裁切后的画布。
- 从视频中单独导出完整音轨，可选 WAV、MP3 或 AAC；网页会在导出前显示音轨时长与目标格式，命令行支持批量处理。
- 提供 `captioncut render` 命令行入口，使用与网页相同的字幕时间换算和 FFmpeg 导出实现。
- 附带原创短视频生成脚本和中文字幕样例，无需下载素材。

## 安装

需要 Python 3.10 或更高版本，以及包含 `ffmpeg` 和 `ffprobe` 命令的 FFmpeg。烧录中文字幕还需要系统中安装中文字体。Ubuntu 或 Debian 可以运行：

```bash
sudo apt-get update
sudo apt-get install -y ffmpeg fonts-noto-cjk
```

macOS 可以用 Homebrew 安装 FFmpeg，并确保系统中有中文字体：

```bash
brew install ffmpeg
```

Windows 用户可安装 FFmpeg 并将其 `bin` 目录加入 `PATH`，再安装思源黑体或其他中文字体。建议确认 `ffmpeg`、`ffprobe` 在终端中都能运行。

在仓库根目录创建虚拟环境并安装 CaptionCut：

```bash
python3 -m venv "${TMPDIR:-/tmp}/venv"
source "${TMPDIR:-/tmp}/venv/bin/activate"
python -m pip install --upgrade pip
python -m pip install .
```

Windows PowerShell 可将虚拟环境路径改为 `$env:TEMP\venv`，并用 `& "$env:TEMP\venv\Scripts\Activate.ps1"` 激活。之后可在任意目录运行 `captioncut`。

## 一分钟上手

生成一段原创几何动画短片，然后启动网页编辑器：

```bash
python examples/generate_sample.py --output /tmp/captioncut-demo.mp4
captioncut serve
```

在浏览器打开终端显示的本地地址，选择 `/tmp/captioncut-demo.mp4` 和 `examples/sample.srt`。播放视频或点击字幕定位，修改字幕文本和时间，设置片段范围、字幕字号及位置，然后分别导出 SRT 和带字幕视频。按 `Ctrl-C` 停止服务。

## 按字幕章节切分视频

在现有网页编辑器中导入长视频和 SRT 字幕，在“字幕与章节片段”区域按字幕标题生成片段。独立字幕行如“第 1 章 开场”“Chapter 2”或“序章”可作为标题。没有章节标题时，可在“切分时间点（秒，逗号分隔）”中输入 `30, 65.5`，点击“按时间点生成”，按视频第 30 秒和 65.5 秒切分；也可播放到需要的位置，点击“在播放位置添加片段”，再编辑该片段的名称和起止时间。检查每段的名称和时间范围，按需编辑或上下移动排序，再点击片段逐一预览。确认列表后批量导出，CaptionCut 会为每段生成视频和同名 SRT 字幕；SRT 只保留该段覆盖的字幕，并将时间轴从片段起点重新计时。

以下示例使用仓库自带的原创视频和字幕。样例字幕没有章节标题，因此通过指定秒数生成片段：

```bash
python examples/generate_sample.py --output /tmp/captioncut-chapters-demo.mp4
captioncut serve
```

在浏览器中选择 `/tmp/captioncut-chapters-demo.mp4`，导入 `examples/sample.srt`，然后在“字幕与章节片段”区域的切分时间点输入框中输入 `3, 6`，点击“按时间点生成”。检查生成的片段，再点击“预览”逐段查看；确认后点击“批量导出视频与字幕”。导出文件可在网页提供的下载项中逐段获取，原始视频和字幕不会被覆盖。

## 字幕样式预设

在字幕剪辑台的样式编辑区可以修改字体、字号、文字颜色、描边颜色与宽度、背景颜色与透明度，以及字幕在画面中的水平和垂直位置。视频预览会立即显示当前样式，点击“导出带字幕视频”时会使用相同设置烧录字幕；导出的 SRT 只包含字幕文本和时间，不包含外观设置。

调整好样式后，输入预设名称并保存。之后可从预设列表套用样式，也可重命名或删除预设。预设保存在当前 CaptionCut 工作区，可在该工作区的其他视频项目中重复使用。项目会保存当前字幕和选中的样式。重新启动网页服务后，从项目列表选择已保存项目即可继续编辑；打开其他项目后，选择已保存预设即可快速套用相同外观。

默认情况下，工作区位于启动命令所在目录的 `.captioncut/` 文件夹。若使用 `captioncut serve --workspace <目录>` 指定工作区，项目和预设将保存在指定目录中。

## 裁切为竖屏或方形

生成带有左右色块标记、音轨和中文字幕的横屏示例，然后启动网页工作台：

```bash
python3 examples/aspect_crop/generate_sample.py --output /tmp/captioncut-aspect-demo.mp4
captioncut serve
```

示例视频包含左右色块、合成音轨和可切换的中文字幕轨道。网页中按以下步骤预览并导出：

1. 在“选择本地视频”中打开 `/tmp/captioncut-aspect-demo.mp4`，再用“导入 SRT 字幕”载入 `examples/aspect_crop/sample.srt`。
2. 在“输出比例”中选择 9:16、1:1 或 16:9；拖动取景框，或调整“水平位置”和“垂直位置”，确定要保留的画面。
3. 检查“最终画面预览”、字幕和导出分辨率；按需填写片段起点和终点（秒，留空表示使用完整视频），然后点击“导出裁切视频”。

网页会使用旁置 SRT 字幕，并将字幕绘制在最终画布上；时间范围和音轨会保留在成片中。

也可以用命令行裁出竖屏视频。下面的示例保留靠右区域，将字幕烧录在 9:16 输出画布上，并导出第 1 至 7 秒：

```bash
captioncut crop /tmp/captioncut-aspect-demo.mp4 \
  --ratio 9:16 --horizontal 78 --vertical 50 \
  --subtitles examples/aspect_crop/sample.srt \
  --output /tmp/captioncut-aspect-portrait.mp4 \
  --start 1 --end 7 --font-size 32 --position 8
```

水平和垂直位置的取值范围均为 0 到 100，分别从左至右、从上至下移动取景框。输出画面按所选比例从源视频中居中裁出相应位置，像素尺寸以输入画面可用区域为准。查看全部参数：

```bash
captioncut crop --help
```

## 单独导出视频音轨

仓库附带一段由 FFmpeg 生成的原创短视频 `examples/audio_export/sample.mp4`，画面中的几何图案色相随时间变化，并带有合成音轨。视频为 640×360、6 秒，也可以按需重新生成：

```bash
python3 examples/audio_export/generate_sample.py --output /tmp/captioncut-audio-demo.mp4
```

在网页中运行 `captioncut serve`，打开示例视频，在“导出完整音轨”区域查看音轨时长、选择 WAV、MP3 或 AAC，再点击导出。导出前会显示“音轨时长 · 目标格式”，并且始终处理完整音轨，不受字幕剪辑范围影响。

命令行可以导出 WAV、MP3 或 AAC。单个输入时，`-o` 指定输出文件；格式可由扩展名推断，也可通过 `--format` 指定：

```bash
captioncut audio-export examples/audio_export/sample.mp4 \
  --output /tmp/captioncut-audio-demo.wav --format wav
captioncut audio-export examples/audio_export/sample.mp4 \
  --output /tmp/captioncut-audio-demo.mp3 --format mp3
captioncut audio-export examples/audio_export/sample.mp4 \
  --output /tmp/captioncut-audio-demo.m4a --format aac
```

批量处理时，将多个输入文件传给命令，并把输出目录传给 `-o`；每个音频文件会按源视频文件名生成：

```bash
captioncut audio-export clips/*.mp4 clips/*.mov \
  --output exported-audio/ --format mp3
```

`--format aac` 会生成 `.m4a` 文件；若需要 ADTS `.aac` 文件，可在单文件导出时将输出路径写为 `.aac`。运行 `captioncut audio-export --help` 查看完整参数。

## 命令行导出

以下命令把示例视频裁剪为第 1 至 6 秒，字幕整体延后 0.2 秒，导出裁剪后的 SRT 和带字幕视频：

```bash
captioncut render /tmp/captioncut-demo.mp4 \
  --subtitles examples/sample.srt \
  --output /tmp/captioncut-demo-captioned.mp4 \
  --srt-output /tmp/captioncut-demo-clipped.srt \
  --start 1 --end 6 --offset 0.2 --font-size 36 --position bottom
```

`--start` 和 `--end` 的单位为秒。裁剪后的 SRT 会将字幕时间换算到新视频起点，并保留落在片段内的字幕部分。输出路径应与输入视频、输入字幕不同。原文件不会被覆盖。

查看完整参数：

```bash
captioncut --help
captioncut render --help
captioncut crop --help
captioncut audio-export --help
```

## 开发检查

需要 `uv`、FFmpeg 和中文字幕字体。按 CI 工作流安装依赖后，可运行相同的命令行检查与真实媒体、浏览器冒烟测试：

```bash
uv sync --locked --group dev
uv run playwright install --with-deps chromium
uv run python -m compileall -q src/captioncut
uv run captioncut --help
uv run captioncut serve --help
uv run captioncut render --help
uv run captioncut crop --help
uv run captioncut audio-export --help
uv run python -m captioncut.gif_export --help
uv run pytest -q
```

测试会生成并导出真实视频，检查画幅、时长、音轨、字幕烧录、网页构图预览与下载。项目不依赖语音识别模型、API 密钥或外部素材。
