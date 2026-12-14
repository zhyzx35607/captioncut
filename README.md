# CaptionCut 本地字幕剪辑台

CaptionCut 在本机提供网页视频预览、SRT 字幕编辑、片段裁剪与字幕烧录。第一次使用时，可以先生成仓库自带的 8 秒示例，修改一条中文字幕，再导出 SRT 和带字幕的 MP4，无需准备自己的素材。

视频处理、字幕编辑和导出默认在本地完成，原始素材保持不变。**字幕翻译是联网功能**：仅在网页明确确认或主动运行翻译命令后，将字幕文本发送给 MyMemory，不发送视频。翻译受服务可用性和额度限制，结果需人工校对。CaptionCut 不包含语音识别；局部打码使用固定区域，不会跟踪移动目标。

## 安装

### 准备环境

- Python **3.10 或更高版本**。
- FFmpeg：终端中应能运行 `ffmpeg` 和 `ffprobe`；视频导出需要 `libx264` 编码器，字幕烧录需要 `ass` 滤镜（由 libass 提供）。
- 系统中文字体，例如 Noto Sans CJK SC（思源黑体），用于正确显示和烧录中文字幕。

Ubuntu 或 Debian 可以安装：

```bash
sudo apt-get update
sudo apt-get install -y python3-venv ffmpeg fonts-noto-cjk
```

macOS 可以运行 `brew install ffmpeg`，并确认系统中已安装中文字体。Windows 请安装 FFmpeg，将其 `bin` 目录加入 `PATH`，再安装可用的中文字体。安装后重新打开终端，检查：

```bash
python3 --version
ffmpeg -version
ffprobe -version
```

Windows 可用 `py -3 --version` 检查 Python。

### 安装 CaptionCut

以下命令在**仓库根目录**执行。虚拟环境和 pip 缓存放在临时目录中，不写入仓库；若系统没有设置 `TMPDIR`，则使用 `/tmp`。

macOS、Linux：

```bash
export TMPDIR="${TMPDIR:-/tmp}"
export PIP_CACHE_DIR="$TMPDIR/captioncut-pip-cache"
python3 -m venv "$TMPDIR/captioncut-venv"
source "$TMPDIR/captioncut-venv/bin/activate"
python -m pip install --upgrade pip
python -m pip install .
captioncut --help
```

Windows PowerShell：

```powershell
$env:TMPDIR = $env:TEMP
$env:PIP_CACHE_DIR = "$env:TMPDIR\captioncut-pip-cache"
py -3 -m venv "$env:TMPDIR\captioncut-venv"
& "$env:TMPDIR\captioncut-venv\Scripts\python.exe" -m pip install --upgrade pip
& "$env:TMPDIR\captioncut-venv\Scripts\python.exe" -m pip install .
& "$env:TMPDIR\captioncut-venv\Scripts\captioncut.exe" --help
```

PowerShell 示例直接调用虚拟环境中的程序，不需要修改脚本执行策略。若已允许激活脚本，也可以运行 `& "$env:TMPDIR\captioncut-venv\Scripts\Activate.ps1"`，随后直接使用 `python` 和 `captioncut`。

安装完成后，`captioncut` 和 `python -m captioncut.first_export` 均可在任意目录运行。仓库内的 `examples/first-export/generate_sample.py` 只是便于从源码仓库复现的包装脚本。

## 启动并体验示例

在已激活虚拟环境的终端中直接启动服务：

```bash
captioncut serve --workspace "$TMPDIR/captioncut-workspace"
```

Windows PowerShell 对应命令：

```powershell
& "$env:TMPDIR\captioncut-venv\Scripts\captioncut.exe" serve --workspace "$env:TMPDIR\captioncut-workspace"
```

在浏览器打开终端显示的地址后，点击顶部 **“体验示例”**。等待页面在本机生成并载入约 8 秒的视频和 **4 条中文字幕**；无需手动选择视频或 SRT。示例包含 **440 Hz 合成音轨（不是对白）**，视频为 MP4/H.264、960×540、24 fps，音频为 AAC、48 kHz。

如需手动生成同一份样片（例如复现命令行导出），可选运行以下命令；安装后的模块可以从任意目录调用：

```bash
python -m captioncut.first_export \
  --output "$TMPDIR/captioncut-first-export.mp4" \
  --subtitles "$TMPDIR/captioncut-first-export.srt"
```

Windows PowerShell：

```powershell
& "$env:TMPDIR\captioncut-venv\Scripts\python.exe" -m captioncut.first_export --output "$env:TMPDIR\captioncut-first-export.mp4" --subtitles "$env:TMPDIR\captioncut-first-export.srt"
```

重复生成会覆盖指定的示例输出文件。源码仓库中的包装脚本也可用于复现：`python examples/first-export/generate_sample.py`。更多细节见[首次导出样例](examples/first-export/README.md)。

在浏览器打开终端显示的地址，默认是 **http://127.0.0.1:8765/**。导出期间保持终端服务运行，结束后按 `Ctrl-C` 停止。若端口被占用，可改用：

```bash
captioncut serve --port 8766 --workspace "$TMPDIR/captioncut-workspace"
```

`--workspace` 指定本地工作目录，包含上传的视频、项目状态、样式预设和导出文件。不传时使用当前目录下的 `.captioncut`。重新打开已有项目时必须使用同一个工作目录；临时目录可能被系统清理，长期保存请改用自己选定的固定目录。

## 浏览器：第一次导出

1. 点击顶部 **“体验示例”**，等待本机生成并载入示例。
2. 确认右侧“字幕条目”中出现 **4 条**字幕。
3. 将第一条字幕改为 **“你好，CaptionCut！”**，时间保持 `0.4–2.2` 秒。
4. 点击这条字幕的 **“定位预览”**，确认视频跳到相应时间并显示修改后的中文字幕。
5. 第一次先不裁剪：让 **“片段起点（秒）”和“片段终点（秒）”保持空白**，**“整体偏移（秒）”保持 `0`**。其他设置保留默认值即可。
6. 在左侧 **“预览与导出”** 区域，依次点击 **“导出 SRT 字幕”** 和 **“导出带字幕视频”**，分别等待两个文件下载。
7. 打开下载的 SRT，确认有 4 条字幕，第一条已变成“你好，CaptionCut！”。播放下载的 MP4，确认时长约 8 秒、包含中文字幕和合成音，并在约 `0.4–2.2` 秒看到这条字幕烧录在画面上。

导出成功时，页面会分别提示 `SRT 已导出：…` 和 `带字幕视频已导出：…`。下载位置由浏览器决定，服务端也会在工作目录的 `projects` 中保留导出副本。原始视频与导入的 SRT 不会被这次编辑覆盖。

页面还提供字幕片段、精彩合集等其他导出入口；第一次体验只需使用“预览与导出”区域的上述两个按钮。

## 修改字幕

### 文字、时间和片段

- 在“字幕条目”中直接修改文本、开始秒数和结束秒数；结束时间必须晚于开始时间。没有 SRT 时，可以点击顶部 **“新增字幕”** 手动录入。
- 点击任意条目的 **“定位预览”**，跳到对应字幕并播放，检查画面和文字是否同步。
- 用 **“片段起点（秒）”** 和 **“片段终点（秒）”** 设置要保留的范围，也可以播放到目标位置后点击 **“起点设为播放位置”** 或 **“终点设为播放位置”**。
- 所有字幕一起早了或晚了，调整 **“整体偏移（秒）”**：正数延后，负数提前，例如 `0.2` 表示全部延后 0.2 秒。
- 如果字幕越播越偏，使用 **“双点校正字幕漂移”**，选择靠前和靠后的两处对白并填写实际发生时间，先预览，再点击 **“确认应用这条预览”**。未确认的校正预览会暂时禁用普通导出，避免误导出未应用的结果。操作示例见[双点校正说明](examples/two_point_retiming/README.md)。

### 搜索与批量替换

在 **“搜索字幕”** 中输入关键词可定位命中条目。在 **“查找并批量替换”** 中填写“原词”和“新词”，点击 **“预览命中”**，勾选需要修改的字幕，再点击 **“应用所选替换”**；先核对命中范围再应用，避免修改不相关的内容。

### 样式与项目保存

在“字幕样式”中设置字体、字号、文字颜色、描边、背景不透明度和屏幕位置。网页预览与视频烧录使用同一组样式设置；中文字体必须在本机可用。

常用样式可以点击 **“保存为预设”**；以后从 **“样式预设”** 中选取并点击 **“套用”**。预设也可以重命名、删除或设为默认。

编辑会自动保存到当前工作目录。重启服务后，在顶部 **“已保存项目”** 中选择项目，再点击 **“打开项目”**，即可继续编辑。保存项目不等于导出成片；需要可分享的文件时，仍需点击相应导出按钮。

## 导出

### 网页导出

- **SRT 字幕**：导出当前字幕文本和时间，不保存字体、颜色等样式。设置片段范围后，字幕会裁到该范围内，并以片段起点为 0 秒重新计时；范围外字幕不会出现在结果中。
- **带字幕视频**：按当前片段范围、整体偏移和字幕样式生成 MP4，字幕烧录在画面中，不需要播放器额外载入 SRT。
- **双语字幕**：导入“第二语言 SRT”后，在 **“预览与导出字幕”** 中选择只显示主字幕、只显示第二语言或双语。双语模式下字幕按钮变为 **“导出合并双语 SRT”**，视频也按所选模式烧录；可在匹配列表中修正未匹配项。
- **无字幕视频**：未添加字幕时，视频按钮显示“导出视频”，仍可按所选范围导出。

视频导出需要调用 FFmpeg。较长或高分辨率视频可能需要等待，请不要提前停止服务；完成后再关闭终端。

### 命令行导出

最小命令：

```bash
captioncut render input.mp4 -s captions.srt -o output.mp4
```

直接导出刚生成的示例，同时保存一份处理后的 SRT：

```bash
captioncut render "$TMPDIR/captioncut-first-export.mp4" \
  --subtitles "$TMPDIR/captioncut-first-export.srt" \
  --output "$TMPDIR/captioncut-first-export-captioned.mp4" \
  --srt-output "$TMPDIR/captioncut-first-export-exported.srt" \
  --font-size 36
```

PowerShell 未激活环境时，可用以下单行命令：

```powershell
& "$env:TMPDIR\captioncut-venv\Scripts\captioncut.exe" render "$env:TMPDIR\captioncut-first-export.mp4" --subtitles "$env:TMPDIR\captioncut-first-export.srt" --output "$env:TMPDIR\captioncut-first-export-captioned.mp4" --srt-output "$env:TMPDIR\captioncut-first-export-exported.srt" --font-size 36
```

命令行读取的是 **`--subtitles` 指定的文件**，不会自动读取网页项目中的编辑。若要使用网页修改后的“你好，CaptionCut！”，先下载修改后的 SRT，再将它传给 `--subtitles`。

常用参数：

| 参数 | 说明 |
| --- | --- |
| `--start 1 --end 6` | 保留原视频第 1 至第 6 秒，生成约 5 秒片段 |
| `--offset 0.2` | 字幕整体延后 0.2 秒；负数表示提前 |
| `--font-size 36` | 设置字幕字号 |
| `--position bottom` | 位置可选 `bottom`、`center`、`top`，或距底边的百分比 `0–100` |
| `--srt-output output.srt` | 同时输出裁剪并重新计时的 SRT |

使用不同的输出文件名，避免覆盖已有成果。完整选项见 `captioncut render --help`。

需要检查命令行产物时，可查看视频规格并完整解码，确认没有解码错误：

```bash
ffprobe -v error \
  -show_entries stream=codec_type,codec_name,width,height,duration \
  -show_entries format=format_name,duration \
  -of default=noprint_wrappers=1 \
  "$TMPDIR/captioncut-first-export-captioned.mp4"
ffmpeg -v error -i "$TMPDIR/captioncut-first-export-captioned.mp4" -f null -
```

完整导出示例的预期结果为约 8 秒、960×540 的 H.264 视频和 AAC 音轨；解码命令应成功退出。字幕是否清晰、内容是否正确，仍需实际播放检查。

## 更多功能

首次导出成功后，可以继续探索这些入口。示例素材均可在本地生成，无需下载真实视频。

| 功能 | 入口与说明 |
| --- | --- |
| 勾选字幕生成精彩合集 | 网页选择要保留的句子并设置前后留白；`captioncut highlight-reel --help`；[样例](examples/highlight_reel/README.md) |
| 双点校正字幕漂移 | 网页预览、确认应用或撤销校正；`captioncut retime --help`；[样例](examples/two_point_retiming/README.md) |
| 双语对齐与在线翻译 | 导入第二语言或在“字幕翻译”中确认发送字幕后生成；`captioncut bilingual-align --help`、`captioncut translate --help` |
| 搜索结果拆片与章节短片 | 从字幕选择片段，或按章节标题和时间点生成短片；`captioncut chapters --help` |
| 固定画幅裁切与模糊背景 | 网页选择画幅并调整取景；`captioncut crop --help`；[样例](examples/aspect_crop/README.md) |
| 主体跟随竖屏取景 | 分析主体位置、预览取景轨迹后导出；[样例](examples/subject_reframe/README.md) |
| 音频淡入淡出、背景音乐与自动压低 | 网页设置并试听；`captioncut audio-duck --help` 查看自动压低命令 |
| 单独提取完整音轨 | 网页选择 WAV、MP3 或 AAC；`captioncut audio-export --help`；[样例](examples/audio_export/README.md) |
| 检测并剪除长静音 | 检测真实音轨，逐段试听、保留或剪除；`captioncut silence-cut --help`；[样例](examples/silence_trimmer/README.md) |
| 固定区域局部打码 | 在预览画面框选区域，设置时间并检查实际模糊帧；`captioncut region-blur --help`；[样例](examples/region_blur/README.md) |
| GIF 导出 | `python -m captioncut.gif_export --help`；[样例](examples/gif_export/README.md) |

## 故障排查

| 现象 | 检查方法 |
| --- | --- |
| 找不到 `captioncut` 或导入模块失败 | 重新激活安装时的虚拟环境，并确认执行过 `python -m pip install .`。PowerShell 可直接调用虚拟环境内的 `Scripts\captioncut.exe`，无需放宽全局脚本执行策略。 |
| 找不到 `ffmpeg` 或 `ffprobe` | 确认两个命令都已加入 `PATH`，重开终端后运行 `ffmpeg -version` 和 `ffprobe -version`。 |
| `No such filter: ass` 或找不到 `libx264` | 检查 `ffmpeg -hide_banner -filters` 是否包含 `ass`、`ffmpeg -hide_banner -encoders` 是否包含 `libx264`；需要安装包含相应能力的 FFmpeg 版本。 |
| 预览或成片的中文显示为方框、缺字 | 安装中文字体，在网页“字体”中填写本机实际存在的字体名，例如 `Noto Sans CJK SC`；重启服务、刷新页面并重新导出。 |
| 网页打不开或提示端口占用 | 确认服务仍在运行；使用 `--port 8766` 换端口，然后打开终端打印的新地址。默认只监听本机 `127.0.0.1`。 |
| 自己的视频无法在浏览器播放 | FFmpeg 能读取的格式不一定被浏览器支持。先用自带的 H.264/AAC MP4 排查；确认正常后，再将自己的素材转换为浏览器兼容的格式。 |
| SRT 导入失败 | 使用 UTF-8 编码的 `.srt` 文件，时间格式例如 `00:00:00,400 --> 00:00:02,200`，条目之间留空行；先用示例字幕确认基础流程。 |
| 导出按钮不可用 | 先导入视频；导出 SRT 还需要字幕。检查片段范围、字幕起止时间，以及双点校正是否还有未确认的预览；按页面提示修正后再试。 |
| 没找到下载的文件 | 查看浏览器下载列表及其下载目录；也可检查启动时指定工作目录下的 `projects`。保持服务运行直到导出完成。 |
| 重启后找不到项目或预设 | 确认使用了原来的 `--workspace` 路径；临时目录可能已被清理，重要项目应放在固定目录并备份。 |
| 翻译失败或结果不准确 | 翻译需要联网并明确确认发送字幕文本，受 MyMemory 可用性和额度限制；单条最多 500 UTF-8 字节。较长条目可拆分后重试，译文需逐条校对。 |
