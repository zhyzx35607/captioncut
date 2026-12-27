# CaptionCut 本地字幕剪辑台

CaptionCut 是在本机运行的字幕格式转换与视频字幕编辑工具。它可以在 SRT 与 WebVTT（VTT）之间双向转换，也可以载入视频和 SRT 或 WebVTT，调整字幕时间与样式，在预览中检查效果，并导出 SRT、WebVTT 或烧录中文字幕的视频。视频剪辑、字幕编辑和导出在本机完成。字幕翻译是可选的联网功能，用户确认后才会将字幕文本发送给 MyMemory。CaptionCut 不包含语音识别。

## 快速开始：生成并导出精华合集

下面是 Linux 和 macOS 的复制即跑路径。需要 Python 3.10 或更高版本，以及可用的 `ffmpeg` 和 `ffprobe`；烧录中文字幕时还需要中文字体。普通使用只需要 Python 自带的 `venv`、`pip` 和 CaptionCut，不需要 `uv`、开发依赖或 Playwright。FFmpeg 和字体的安装方式见[系统要求与安装](#系统要求与安装)。

在仓库根目录执行以下命令安装 CaptionCut，并生成一段可重复使用的原创样片：

```bash
export TMPDIR="${TMPDIR:-$(mktemp -d)}"
mkdir -p "$TMPDIR"
python3 -m venv "$TMPDIR/captioncut-venv"
source "$TMPDIR/captioncut-venv/bin/activate"
python -m pip install --upgrade pip
python -m pip install .
python3 examples/highlight_reel/generate_sample.py \
  --output "$TMPDIR/captioncut-highlight-reel.mp4"
```

启动本地网页：

```bash
captioncut serve
```

打开 `http://127.0.0.1:8765`，导入 `$TMPDIR/captioncut-highlight-reel.mp4` 和 `examples/highlight_reel/sample.srt`，勾选第一条、第三条字幕，并将“片段前保留”和“片段后保留”都设为 `0`。预览摘要应显示两段、预计时长约 4 秒；确认后点击“导出精华视频和字幕”。

也可以跳过网页，直接用 CLI 验证同一结果；这条命令不需要 Playwright：

```bash
captioncut highlight-reel "$TMPDIR/captioncut-highlight-reel.mp4" \
  --subtitles examples/highlight_reel/sample.srt \
  --select 1,3 --padding 0 \
  --output "$TMPDIR/captioncut-highlight-reel-highlights.mp4" \
  --srt-output "$TMPDIR/captioncut-highlight-reel-highlights.srt"
```

也可用正式 CLI `preview` 命令截取原视频第 1 至第 4 秒，生成 3 秒烧录字幕预览，输出到 `$TMPDIR/captioncut-preview.mp4`：

```bash
captioncut preview "$TMPDIR/captioncut-highlight-reel.mp4" \
  --subtitles examples/highlight_reel/sample.srt \
  --start 1 --duration 3 \
  --output "$TMPDIR/captioncut-preview.mp4"
```

`--start` 是原视频中的起点，`--duration` 是预览时长，单位均为秒；字幕会同步裁切并从片段起点重新计时。命令成功后会打印预览输出位置，原视频与字幕文件保持不变。

视频预览需要 `ffmpeg` 和 `ffprobe`；烧录中文字幕还需要系统安装中文字库。Python 和 CaptionCut 的安装方式见[系统要求与安装](#系统要求与安装)。可运行 `python scripts/smoke_captioncut_burned_preview.py`，通过随仓样例验证指定区间的字幕时机、视频解码与输入文件保护。

## 主要功能

- 在本地网页中导入 SRT 或 WebVTT，编辑字幕、搜索台词、校准字幕时间，并选择格式导出字幕。
- 通过命令行在 SRT 与 WebVTT（VTT）之间双向转换，也可在字幕处理命令中使用 VTT 文件。
- 并排编辑和预览两种语言的字幕，检查配对与时间差，手动校正后导出双语 SRT 或视频，也可在线生成译文。
- 按指定的字幕条数拆分 SRT，保留原时间码和文本，并可逐份下载。
- 按指定字符数拆分 SRT 中过长的字幕行，保留原时间码和文本；命令行为 `subtitle-wrap`。
- 按指定顺序合并多份 SRT，可逐段调整时间并预览、导出合并结果。
- 按时间区间截取 SRT，将跨界字幕裁切并从片段起点重新计时；命令行为 `subtitle-excerpt`，网页入口为“按片段截取字幕”，无需视频。
- 用 `dialogue-clip` 搜索台词，选择一条命中并保留前后画面，导出 MP4 和 SRT。
- 按连续字幕的起止序号裁剪视频，导出 MP4 和相对片段起点重新计时的 SRT；可使用网页或命令行 `subtitle-range-clip`。
- 按字幕选择、裁剪、合并或拆分片段，并导出对应 SRT。
- 调整字幕字体、位置和样式，处理竖屏构图、音频及固定区域打码。
- 使用命令行预览、渲染视频、检查字幕，或调用其他导出工具。
- 使用仓库自带的原创样片和 SRT，无需额外下载素材。

## 系统要求与安装

需要 Python 3.10 或更高版本。CaptionCut 无运行时 Python 依赖，字幕格式转换、按时间区间截取字幕均不需要 FFmpeg。视频预览和视频导出需要 FFmpeg 的 `ffmpeg` 与 `ffprobe` 命令；将中文字幕烧录到视频还需要系统中安装可显示中文的字体。单独导出 SRT 不需要字体。

Ubuntu 或 Debian 可运行以下命令安装 FFmpeg 和 Noto CJK 字体：

```bash
sudo apt-get update
sudo apt-get install -y ffmpeg fonts-noto-cjk
ffmpeg -version
ffprobe -version
fc-match "Noto Sans CJK SC"
```

macOS 可通过 Homebrew 安装 FFmpeg，并在“字体册”中安装 Noto Sans CJK 或思源黑体：

```bash
brew update
brew install ffmpeg
ffmpeg -version
ffprobe -version
```

Windows 用户需安装 FFmpeg，将其 `bin` 目录加入 `PATH`，然后关闭并重新打开 PowerShell。安装 Noto Sans CJK 或思源黑体后，可在 PowerShell 中确认 FFmpeg 命令可用：

```powershell
ffmpeg -version
ffprobe -version
```

如系统找不到 `ffmpeg`，安装 FFmpeg 后重新打开终端，并确认 `ffmpeg -version` 与 `ffprobe -version` 均能运行。若导出的视频中文字幕显示为方框或缺字，请先安装中文字库，在 CaptionCut 字体设置中选择已安装的字体名称，再运行同一条预览或导出命令。

以下普通安装使用 Python 自带的 `venv` 和 pip，不需要 `uv`。在仓库根目录运行，将虚拟环境、pip 缓存和 Python 字节码缓存放在 `TMPDIR`，不在仓库中创建 `.venv`。Linux 和 macOS 使用：

```bash
export TMPDIR="${TMPDIR:-$(mktemp -d)}"
mkdir -p "$TMPDIR"
export PIP_CACHE_DIR="$TMPDIR/captioncut-pip-cache"
export PYTHONPYCACHEPREFIX="$TMPDIR/captioncut-pycache"
python3 -m venv "$TMPDIR/captioncut-venv"
source "$TMPDIR/captioncut-venv/bin/activate"
python -m pip install --upgrade pip
python -m pip install .
```

Windows PowerShell 使用：

```powershell
if (-not $env:TMPDIR) { $env:TMPDIR = Join-Path ([System.IO.Path]::GetTempPath()) "captioncut" }
New-Item -ItemType Directory -Force -Path $env:TMPDIR | Out-Null
$env:PIP_CACHE_DIR = Join-Path $env:TMPDIR "captioncut-pip-cache"
$env:PYTHONPYCACHEPREFIX = Join-Path $env:TMPDIR "captioncut-pycache"
py -3 -m venv (Join-Path $env:TMPDIR "captioncut-venv")
& (Join-Path $env:TMPDIR "captioncut-venv\Scripts\Activate.ps1")
python -m pip install --upgrade pip
python -m pip install .
```

之后运行 `captioncut` 命令前，先激活上述虚拟环境。请记录安装时 `TMPDIR` 的实际路径；重新打开终端时，先将 `TMPDIR` 设为同一路径，重新执行上方对应系统的 `PIP_CACHE_DIR` 和 `PYTHONPYCACHEPREFIX` 设置行，再在 Linux 或 macOS 运行 `source "$TMPDIR/captioncut-venv/bin/activate"`，Windows PowerShell 运行 `& (Join-Path $env:TMPDIR "captioncut-venv\Scripts\Activate.ps1")`。临时目录被清理后需重新安装。

## SRT 与 WebVTT 格式转换

安装 CaptionCut 后，可用同一个命令双向转换。输入和输出格式根据文件扩展名识别，支持 `.srt` 与 `.vtt`；输出文件需使用另一种格式，并且不能覆盖输入文件。转换保留字幕时间和文本，包括多行文本；WebVTT 的 cue 标识、显示设置和 NOTE、STYLE、REGION 元数据不会写入转换结果。

也可使用 `subtitle-convert-batch` 一次转换多个文件。`--format` 指定这一批文件统一转换成的格式，因此输入文件都必须是另一种格式；输出文件保留原文件名并放入 `--output-dir` 指定的目录。原始输入不会被覆盖。若输入格式不受支持、输入内容无效、目标格式与输入相同，或多个输入会生成同名输出，命令会报错；这些情况会在写出文件前检查。

Linux 和 macOS 示例：

```bash
CONVERT_DIR="$(mktemp -d)"
captioncut subtitle-convert-batch examples/sample.srt examples/short.srt --format vtt --output-dir "$CONVERT_DIR"
ls "$CONVERT_DIR"
```

PowerShell 示例：

```powershell
$convertDir = Join-Path $env:TEMP "captioncut-subtitle-convert-batch"
New-Item -ItemType Directory -Force -Path $convertDir | Out-Null
captioncut subtitle-convert-batch examples/sample.srt examples/short.srt --format vtt --output-dir $convertDir
Get-ChildItem $convertDir
```

Linux 和 macOS 可用仓库自带的 SRT 样例验证完整往返：

```bash
CONVERT_DIR="$(mktemp -d)"
captioncut subtitle-convert examples/sample.srt --output "$CONVERT_DIR/sample.vtt"
captioncut subtitle-convert "$CONVERT_DIR/sample.vtt" --output "$CONVERT_DIR/sample-round-trip.srt"
head -n 12 "$CONVERT_DIR/sample.vtt"
head -n 12 "$CONVERT_DIR/sample-round-trip.srt"
```

PowerShell 对应命令如下：

```powershell
$convertDir = Join-Path $env:TEMP "captioncut-subtitle-convert"
New-Item -ItemType Directory -Force -Path $convertDir | Out-Null
captioncut subtitle-convert examples/sample.srt --output (Join-Path $convertDir "sample.vtt")
captioncut subtitle-convert (Join-Path $convertDir "sample.vtt") --output (Join-Path $convertDir "sample-round-trip.srt")
Get-Content (Join-Path $convertDir "sample.vtt") -TotalCount 12
Get-Content (Join-Path $convertDir "sample-round-trip.srt") -TotalCount 12
```

转换后 SRT 的序号和空行格式可能会重新生成，因此应检查字幕条目、时间码和文本，不要用逐字节比较来验证往返结果。也可运行项目提供的端到端冒烟脚本，通过正式 CLI 转换仓库中的 SRT 样例，并检查 WebVTT 标头、字幕顺序、文本和时间码，以及回转后的 SRT 是否可再次读取：

```bash
python scripts/smoke_captioncut_subtitle_format_export.py
```

## 按字幕条数拆分 SRT

`srt-split` 按输入顺序将 SRT 分成多份，每份最多包含 `--per-file` 指定数量的字幕条目；最后一份可以少于该数量。输出文件沿用输入文件名并附加递增序号，写入 `--output-dir` 指定的目录。拆分会保留每条字幕的时间码和文本（包括多行文本），不按时间重新切分或平移时间轴。

Linux 和 macOS 示例：

```bash
SPLIT_DIR="${TMPDIR:-/tmp}/captioncut-srt-parts"
mkdir -p "$SPLIT_DIR"
captioncut srt-split examples/sample.srt --per-file 100 --output-dir "$SPLIT_DIR"
ls "$SPLIT_DIR"
```

PowerShell 示例：

```powershell
$splitDir = Join-Path $env:TEMP "captioncut-srt-parts"
New-Item -ItemType Directory -Force -Path $splitDir | Out-Null
captioncut srt-split examples/sample.srt --per-file 100 --output-dir $splitDir
Get-ChildItem $splitDir
```

也可在 CaptionCut 网页中打开 SRT 拆分入口，选择字幕文件并设置每份条数；拆分完成后，网页会显示每份包含的字幕条数，并提供各份文件的下载。

## 拆分过长的 SRT 字幕行

`subtitle-wrap` 会将 SRT 正文中超过指定字符数的行拆成多行，默认每行最多 42 个字符。已有换行、字幕序号、时间码和文本都会保留；处理结果写入新的 `.srt` 文件，不覆盖输入文件或已有输出文件。

```bash
captioncut subtitle-wrap examples/sample.srt --output wrapped.srt
```

使用 `--max-chars` 可更改每行上限，例如设为 30 个字符：

```bash
captioncut subtitle-wrap examples/sample.srt --output wrapped-30.srt --max-chars 30
```

也可在本地网页首页的“改善 SRT 字幕可读性”区域粘贴字幕文本或选择 SRT 文件，设置每行字符上限并点击“拆分过长字幕行”。网页会显示处理前后的字幕和拆分行数；可复制处理结果另存为 SRT。

## 合并 SRT 分段

`merge-srt` 按命令行给出的顺序读取多份 SRT，`--offsets` 中的秒数依次对应这些输入文件。正偏移会让该段字幕延后，负偏移会让字幕提前；未指定偏移时默认为 `0` 秒。合并前可查看预览，`--output` 指定导出的 SRT 路径，不会覆盖输入文件。

例如，按顺序合并 `part1.srt` 和 `part2.srt`，第二段延后 1.25 秒：

```bash
captioncut merge-srt part1.srt part2.srt --offsets 0,1.25 --output merged.srt --preview
```

也可用 `python -m captioncut` 代替 `captioncut`。在网页中启动 `captioncut serve`，打开 SRT 分段合并入口，按希望的顺序添加各段，逐段填写秒偏移后查看合并预览；确认时间和字幕内容无误，再导出并下载合并后的 SRT。

在仓库根目录运行 `python scripts/smoke_captioncut_current_ci_recovery.py`，可用本地 SRT 样例实跑 CLI，并校验偏移后的时间轴、字幕顺序、连续编号和预览内容。

## 按时间区间截取字幕

`subtitle-excerpt` 从一份 SRT 中截取指定的开始、结束时间区间，生成适合该片段的新 SRT。它只处理字幕，不裁剪或生成视频，也不需要上传视频或安装 FFmpeg。

在已激活上述虚拟环境的终端中，使用仓库内的合成样例截取第 60 至 70 秒：

```bash
export TMPDIR="${TMPDIR:-$(mktemp -d)}"
mkdir -p "$TMPDIR"
captioncut subtitle-excerpt examples/subtitle_excerpt/sample.srt --start 00:01:00,000 --end 00:01:10,000 --output "$TMPDIR/excerpt.srt"
cat "$TMPDIR/excerpt.srt"
```

`--start`、`--end` 都支持秒数（如 `60`、`70` 或 `60.5`）和 SRT 时间码（如 `00:01:00,000`）。上例也可写成 `--start 60 --end 70`。结束时间必须严格大于开始时间，且起止时间都不能为负数；无效时间、格式错误的字幕、没有有效交集或输出路径指向原字幕时会显示中文错误，不覆盖原字幕，也不生成空字幕。

截取只保留与区间有**正时长交集**的字幕：先将跨界部分裁到 60–70 秒，再从每条起止时间减去 60 秒。恰好在第 60 秒结束或第 70 秒开始的条目没有正交集，不会保留。输出从 1 连续编号，并保留每条的完整多行正文，不按原序号留空。

`examples/subtitle_excerpt/sample.srt` 是不含个人信息的合成字幕，共 7 条，原编号故意不连续，可直接作为自己的验证输入：

| 原时间范围（秒） | 截取 60–70 秒的结果 |
| --- | --- |
| 50–55 | 片段外，移除 |
| 58–60 | 恰贴起点，移除 |
| 59–62 | 跨起点，输出 `00:00:00,000 --> 00:00:02,000`，保留两行正文 |
| 63–65 | 片段内，输出 `00:00:03,000 --> 00:00:05,000` |
| 68–72 | 跨终点，输出 `00:00:08,000 --> 00:00:10,000` |
| 70–73 | 恰贴终点，移除 |
| 75–78 | 片段外，移除 |

最终应得到 3 条字幕，编号为 1、2、3，片段时长为 10 秒。它与其他字幕时间工具各司其职：按条数拆分 `srt-split` 只分文件，保留原时间轴；整体偏移 `shift-subtitles` 处理固定时差；双锚点校准 `retime` 处理越播越偏的漂移；本功能则裁取一个时间区间并以片段起点为零点，不替代这些校准功能。

### 网页操作

1. 运行 `captioncut serve --workspace "$TMPDIR/captioncut-excerpt-workspace"`，在浏览器打开终端显示的本地地址。
2. 打开独立的“按片段截取字幕”面板并上传 `examples/subtitle_excerpt/sample.srt`；无需选择本地视频，也无需导入主字幕。
3. 填写开始时间 `00:01:00,000`、结束时间 `00:01:10,000`，也可填写秒数 `60`、`70`。
4. 点击“截取字幕”，检查预览中的 3 条字幕、10 秒片段时长及从零计时的结果，再点击生成的下载链接下载新 SRT。
5. 如需换一个区间，修改起止时间后重新截取。网页只生成新的下载文件，不改写上传的原字幕；非法区间或空结果显示中文提示。

完成普通安装并激活虚拟环境后，可运行以下 CLI 冒烟检查。脚本使用 `PATH` 中已安装的 `captioncut`，验证 3 条字幕与 10 秒片段、边界裁切、连续编号、多行正文、中文错误及原字幕不变，并回归按条数拆分、双锚点校准和字幕质量报告。它不验证网页，不需要开发依赖、Playwright 或 FFmpeg，临时测试产物保存在 `TMPDIR`：

```bash
python3 scripts/smoke_subtitle_excerpt_rebase.py
```

网页自动验证需另行准备“开发检查”中的开发环境和 Playwright Chromium，再运行：

```bash
uv run pytest -q tests/test_subtitle_excerpt_web.py
```

该测试通过已安装的 CLI 启动本地服务，实际操作独立截取面板、检查预览并下载 SRT，将下载内容与 CLI 输出逐字节比较，同时验证错误提示、重复截取及原字幕不变；无需上传视频。

## 导出 ASS 字幕

`export-ass` 可将 SRT 或 WebVTT（VTT）字幕独立导出为 ASS 文件，并提供 `simple`（简洁）、`outline`（描边）和 `safe-bottom`（底部安全区）样式预设。可用 `--font-size` 调整字号；`--position` 支持 `bottom`、`center`、`top` 或 0–100 的整数百分比，百分比表示字幕锚点从画面顶部向下的位置。

使用仓库自带样例导出 ASS 文件：

```bash
captioncut export-ass examples/sample.srt --output sample.ass --preset safe-bottom --font-size 36 --position 84
```

ASS 时间码以厘秒为单位，因此输入字幕的毫秒时间会在导出时舍入到厘秒精度。可运行冒烟脚本验证 ASS 文件、样式和位置导出：

```bash
python scripts/smoke_ass_style_export.py
```

## 字幕质量检查

使用 `lint --quality` 检查 SRT 或 WebVTT。此模式只读取输入文件，不会改写字幕；默认报告字幕时间顺序倒退、超过 3 秒的字幕空档、时间重叠，以及超过每秒 20 个字符的阅读速度，并显示相关字幕序号和时间范围：

```bash
captioncut lint examples/sample.srt --quality
```

要保存问题清单，可用 `--output` 指定文件；支持 Markdown（默认）和 JSON：

```bash
captioncut lint examples/sample.srt --quality --output quality-report.md
captioncut lint examples/sample.srt --quality --format json --output quality-report.json
```

也可运行冒烟脚本验证正式 CLI 能定位顺序异常、长空档、重叠和过快阅读，并确认源字幕字节保持不变。脚本在系统临时目录中生成输入文件，不会在仓库留下临时产物：

```bash
python scripts/smoke_subtitle_quality_report.py
```

`--quality` 与 `--timeline` 是两种互斥的检查模式。需要检查字幕开始时间顺序、时间重叠，或字幕是否超出视频时长时，使用 `--timeline`；输入支持 SRT 和 WebVTT（VTT）。可选参数 `--media-duration` 以秒指定视频时长。检查只读取源字幕，不会改写字幕；默认将 Markdown 报告输出到终端。报告包含字幕时间行的源文件行号、条目序号、问题类别和时间范围。

```bash
captioncut lint examples/sample.srt --timeline --media-duration 7
```

示例将视频时长设为 7 秒；检查自己的字幕时，请将其替换为实际视频时长。若需保存报告而非只显示在终端，可用 `--output` 指定文件，并用 `--format` 选择 Markdown（默认）或 JSON：

```bash
captioncut lint examples/sample.srt --timeline --media-duration 7 --format markdown --output timeline-report.md
captioncut lint examples/sample.srt --timeline --media-duration 7 --format json --output timeline-report.json
```

## 平移字幕时间轴

`shift-subtitles` 可批量平移一条字幕轨中的全部条目，也可指定序号范围；每次运行都会逐条显示调整前后的时间。`--offset` 以秒设置整体偏移，正数延后、负数提前；也可用 `--delay-ms` 或 `--advance-ms` 以毫秒指定，三者互斥。`--preview-only` 只预览、不写文件。输入输出扩展名决定读取和导出格式，支持 `.srt` 与 `.vtt`，因此也能在平移时转换格式；输出不能覆盖输入。

先用 SRT 样例分别生成延后 0.5 秒的 SRT 和提前 0.5 秒的 WebVTT。第三条命令读取刚生成的 WebVTT，再延后 0.25 秒并另存为 WebVTT；最后一条使用零偏移，保持原字幕时间，另存以便对照。

```bash
captioncut shift-subtitles examples/sample.srt shifted-late.srt --offset 0.5
captioncut shift-subtitles examples/sample.srt shifted-early.vtt --offset -0.5
captioncut shift-subtitles shifted-early.vtt shifted-vtt.vtt --offset 0.25
captioncut shift-subtitles examples/sample.srt shifted-zero.srt --offset 0
```

如需先查看结果但不写出文件，可加 `--preview-only`；`--cue-range START:END` 可只平移从 1 开始、首尾均包含的序号范围，省略时平移整条字幕轨：

```bash
captioncut shift-subtitles examples/sample.srt preview.srt --offset 0.25 --cue-range 2:3 --preview-only
captioncut shift-subtitles examples/sample.srt shifted.srt --offset 0.25 --cue-range 2:3
```

范围末尾不能超过文件中的字幕条数。平移后的结束时间小于或等于 0 秒（`end <= 0`）的条目会被移除；开始时间小于 0、结束时间大于 0 的条目，导出时起点会截到 0 秒。命令行会分别显示跨零裁切和移除条数。若全部条目被移除，写出模式会报错且不写入输出文件；`--preview-only` 仍可查看统计，不写文件。

其他命令行字幕处理也可直接读取 `.vtt`。字幕输出格式根据输出文件扩展名选择；例如 `preview`、`render`、`replace` 和 `retime` 可使用 VTT 输入，`render` 用 `.vtt` 结尾的 `--subtitle-output` 导出裁剪并校正时间后的 VTT：

```bash
python examples/generate_sample.py --output "$TMPDIR/captioncut-demo.mp4"
captioncut subtitle-convert examples/sample.srt --output "$TMPDIR/captioncut-demo.vtt"
captioncut render "$TMPDIR/captioncut-demo.mp4" \
  --subtitles "$TMPDIR/captioncut-demo.vtt" \
  --subtitle-output "$TMPDIR/captioncut-demo-clipped.vtt" \
  --output "$TMPDIR/captioncut-demo-captioned.mp4"
```

## 首次启动网页

在仓库根目录、虚拟环境已激活的终端中生成示例视频并启动网页编辑器。以下是 Linux 和 macOS 命令：

```bash
WORK_DIR="$TMPDIR/captioncut-first-run"
mkdir -p "$WORK_DIR"
python examples/generate_sample.py --output "$WORK_DIR/demo.mp4"
captioncut serve --workspace "$WORK_DIR/workspace"
```

Windows PowerShell 可运行：

```powershell
$workDir = Join-Path $env:TMPDIR "captioncut-first-run"
New-Item -ItemType Directory -Force -Path $workDir | Out-Null
python examples/generate_sample.py --output (Join-Path $workDir "demo.mp4")
captioncut serve --workspace (Join-Path $workDir "workspace")
```

在浏览器打开终端显示的本地地址，点击“选择本地视频”并选择刚生成的 `demo.mp4`，再点击“导入主字幕 SRT / WebVTT”并选择仓库中的 `examples/sample.srt`。也可导入 UTF-8 编码的 `.vtt` 文件。播放器会显示视频和字幕。如需校准整轨时间，在“整体偏移（秒）”中输入数值，正数延后字幕，负数提前字幕。检查预览后，可在“导出格式”中选择 SRT 或 WebVTT，再导出校正后的字幕；也可点击“导出带字幕视频”生成新视频。按 `Ctrl-C` 停止服务。

已有视频和字幕时，无需生成样片；在仓库根目录、虚拟环境已激活的终端中，运行一条命令即可启动网页编辑器：

```bash
captioncut serve --workspace ./captioncut-workspace
```

按终端显示的本地地址打开网页，导入本地视频和 SRT 或 WebVTT 字幕。固定时差用“整体偏移（秒）”调整；若开头对齐、后续逐渐偏离，则在“双点校正字幕漂移”中设置两个对应时间点。预览并确认校正后，可导出 SRT、WebVTT 或带字幕视频。按 `Ctrl-C` 停止服务。GIF 示例目录也提供启动网页编辑器的脚本 `examples/gif_export/一键启动.sh`；它通过 `uv run` 启动本地服务，需要已安装 `uv`，并非通用安装器。

## 字幕偏移、预览与完整导出

“整体偏移（秒）”和命令行 `--offset` 的单位都是秒，可输入到毫秒精度，例如 `0.001` 秒等于 `1` 毫秒。正值让字幕延后，负值让字幕提前，`0` 表示不调整。

已有本地视频和字幕即可离线校准，无需重新语音识别；预览和另存输出不会修改源视频或原 SRT/WebVTT。启动 `captioncut serve` 后，导入视频和主字幕 SRT 或 WebVTT。在“整体偏移（秒）”中输入 `0.5` 可让字幕延后半秒，输入 `-0.5` 可让字幕提前半秒，也可点击旁边的毫秒按钮微调。播放器会立即更新。状态提示会显示跨过 0 秒而被截到 0 的条数，以及结束时间小于或等于 0 秒而被移除的条数。在“整体偏移时间对照”中检查每条字幕的原始时间与经整体偏移、零点处理后的输出起止时间，再将播放器拖到对应对白附近播放，核对字幕出现、消失与声音是否同步；片段导出会另按所选范围裁切并从零计时。

检查预览后，在“导出格式”中选择 SRT 或 WebVTT，再点击对应的“导出 SRT 字幕”或“导出 WebVTT 字幕”下载校正后的字幕。点击“导出带字幕视频”可生成烧录字幕的成片。导出字幕和视频时，偏移后的字幕结束时间均须在源视频时长以内。若偏移后全部字幕被移除，网页字幕预览为空，字幕和带字幕视频导出按钮会禁用；命令行 `shift-subtitles` 写出时若全部字幕被移除，会提示错误且不写入输出文件。网页导出字幕时，若所选裁剪范围内没有有效字幕，也会提示错误且不生成空字幕文件。

下例先预览延后和提前的效果，再将偏移改为 0.1 秒重新生成预览并导出校正后的 SRT 和完整视频。

Linux 或 macOS 在新的终端中运行时，先回到仓库根目录并将 `TMPDIR` 设为安装时的同一路径。以下命令可连续复制执行，工作文件保存在该临时目录中：

```bash
source "$TMPDIR/captioncut-venv/bin/activate"
WORK_DIR="$TMPDIR/captioncut-first-run"
mkdir -p "$WORK_DIR"
python examples/generate_sample.py --output "$WORK_DIR/demo.mp4"

captioncut preview "$WORK_DIR/demo.mp4" \
  -s examples/sample.srt \
  --start 0 --duration 5 --offset 0.3 \
  --font-size 36 --position-x 50 --position-y 92 \
  -o "$WORK_DIR/preview.mp4"

captioncut preview "$WORK_DIR/demo.mp4" \
  -s examples/sample.srt \
  --start 0 --duration 5 --offset -0.3 \
  --font-size 36 --position-x 50 --position-y 92 \
  -o "$WORK_DIR/preview-early.mp4"

# 将偏移改为 0.1 秒后重跑，更新同一路径的预览文件。
captioncut preview "$WORK_DIR/demo.mp4" \
  -s examples/sample.srt \
  --start 0 --duration 5 --offset 0.1 \
  --font-size 36 --position-x 50 --position-y 92 \
  -o "$WORK_DIR/preview.mp4"

captioncut render "$WORK_DIR/demo.mp4" \
  -s examples/sample.srt \
  --offset 0.1 \
  --srt-output "$WORK_DIR/corrected.srt" \
  -o "$WORK_DIR/output.mp4"

test -s "$WORK_DIR/preview.mp4"
test -s "$WORK_DIR/preview-early.mp4"
test -s "$WORK_DIR/output.mp4"
test -s "$WORK_DIR/corrected.srt"
```

PowerShell 中先在仓库根目录激活虚拟环境并设置同一工作目录，然后执行预览和完整导出：

```powershell
& (Join-Path $env:TMPDIR "captioncut-venv\Scripts\Activate.ps1")
$workDir = Join-Path $env:TMPDIR "captioncut-first-run"
New-Item -ItemType Directory -Force -Path $workDir | Out-Null
python examples/generate_sample.py --output (Join-Path $workDir "demo.mp4")

captioncut preview (Join-Path $workDir "demo.mp4") `
  -s examples/sample.srt `
  --start 0 --duration 5 --offset 0.3 `
  --font-size 36 --position-x 50 --position-y 92 `
  -o (Join-Path $workDir "preview.mp4")

captioncut preview (Join-Path $workDir "demo.mp4") `
  -s examples/sample.srt `
  --start 0 --duration 5 --offset -0.3 `
  --font-size 36 --position-x 50 --position-y 92 `
  -o (Join-Path $workDir "preview-early.mp4")

# 将偏移改为 0.1 秒后重跑，更新同一路径的预览文件。
captioncut preview (Join-Path $workDir "demo.mp4") `
  -s examples/sample.srt `
  --start 0 --duration 5 --offset 0.1 `
  --font-size 36 --position-x 50 --position-y 92 `
  -o (Join-Path $workDir "preview.mp4")

captioncut render (Join-Path $workDir "demo.mp4") `
  -s examples/sample.srt `
  --offset 0.1 `
  --srt-output (Join-Path $workDir "corrected.srt") `
  -o (Join-Path $workDir "output.mp4")
```

如果此前因缺少 FFmpeg 或中文字库导致生成失败，安装依赖后重新打开终端并激活 `TMPDIR` 中的虚拟环境，再从上面的命令中重跑样片生成、预览或导出步骤。完整渲染成功后，`output.mp4` 是烧录字幕的成片，`corrected.srt` 是按整体偏移校正的字幕文件，输入样例不会被覆盖。

## 勾选字幕导出精彩合集

导入视频和 SRT 后，在字幕列表中勾选需要保留的句子。网页会按原视频时间顺序排列已选内容，显示合并后的区间和预计合集时长。可以统一设置“片段前保留”和“片段后保留”秒数，再点击选中字幕旁的预览按钮检查每段画面。前后留白造成的重叠区间只会拼接一次。

点击“导出精华视频和字幕”后，CaptionCut 会调用真实 FFmpeg 裁切并拼接视频和音轨，并生成一份从 0 秒开始重新计时的 SRT。导出的字幕文件可以继续用于现有的“导出带字幕视频”入口。原视频和原字幕不会被修改。

仓库提供了三段画面和声音各不相同的原创样例，适合验证第一段与第三段的选择、顺序、时长和字幕重排：

```bash
python3 examples/highlight_reel/generate_sample.py \
  --output /tmp/captioncut-highlight-reel.mp4
captioncut serve
```

在网页中导入 `/tmp/captioncut-highlight-reel.mp4` 与 `examples/highlight_reel/sample.srt`，勾选第一条和第三条字幕后导出。完整复现步骤见[字幕精华样例说明](examples/highlight_reel/README.md)。

也可以在命令行中按 SRT 序号导出，`--padding` 设置每段统一的前后留白秒数：

```bash
captioncut highlight-reel /tmp/captioncut-highlight-reel.mp4 \
  --subtitles examples/highlight_reel/sample.srt --select 1,3 --padding 0 \
  --output /tmp/captioncut-highlight-reel-highlights.mp4 \
  --srt-output /tmp/captioncut-highlight-reel-highlights.srt
```

对仓库样例，建议先将网页中的“片段前保留”和“片段后保留”都设为 `0`。选中第一条和第三条字幕后，预览摘要应显示两段、预计时长约 4 秒；增加留白后，预计合集时长会相应增加，并可能合并重叠区间。

想先试用局部打码，可生成一段带固定文字和移动色块的原创短片，再启动同一个网页编辑器：

```bash
python3 examples/region_blur/generate_sample.py --output /tmp/captioncut-region-blur-original.mp4
captioncut serve
```

导入短片后，在“局部打码”中拖出矩形框，分别给区域设置全程或限时范围，点击“生成打码预览帧”检查模糊效果，再点击“导出打码视频”。[样例原片](examples/region_blur/original.mp4)、[预览帧](examples/region_blur/preview.jpg)和[导出成片](examples/region_blur/blurred.mp4)也可直接查看；完整操作步骤见[局部打码说明](examples/region_blur/README.md)。

## 校准越播越偏的字幕

以下 Bash 示例均从仓库根目录运行；请先按“系统要求与安装”安装 CaptionCut 并激活虚拟环境。操作示例使用独立的临时工作目录，生成的输入样例、导出文件和网页工作区均不写入仓库。

字幕开头能对上、后半段逐渐落后或超前时，使用下面两个正式入口：

- **CLI 正式入口：** `captioncut retime`。适合已知两处字幕原时间和视频实际时间的批处理。
- **网页正式入口：** 先运行 `captioncut serve`，再打开网页中的“**双点校正字幕漂移**”面板。适合边看视频边取播放位置并检查整轨预览。

两个锚点决定应用于整条字幕轨的线性映射，锚点之外也沿用同一映射外推。CLI 的四个锚点参数均以秒计；原字幕锚点和视频目标时间各自必须非负、有限且严格递增。重复锚点或顺序错误会显示中文错误信息，并且不会创建输出文件。

**两个锚点偏移相等时，倍率为 1，结果等同于固定平移；偏移不同时则按比例校正逐渐累积的漂移。** 起始时间和结束时间都会使用相同倍率映射，因此字幕时长也会随之按比例变化。字幕不会被自动裁剪、延长或丢弃；若校正后出现负起点、非正时长或毫秒精度下的零时长，整次校正会被拒绝，原字幕文件保持不变。如果只是固定时差，应使用原有整体偏移行为：CLI 的 `shift-subtitles --offset` 和网页“整体偏移（秒）”都遵循“正数延后、负数提前”。例如：

```bash
export TMPDIR="${TMPDIR:-$(mktemp -d)}"
mkdir -p "$TMPDIR"
WORK_DIR="$(mktemp -d "$TMPDIR/captioncut-shift.XXXXXX")"
captioncut shift-subtitles examples/sample.srt "$WORK_DIR/整体延后半秒.srt" --offset 0.5
captioncut shift-subtitles examples/sample.srt "$WORK_DIR/整体提前半秒.srt" --offset -0.5
```

### CLI 操作示例

选择锚点时，先在字幕和视频中找到同两句容易辨认的对白，分别记录字幕里的原时间和视频中对白实际出现的时间；尽量让前后锚点相隔较远，以便测出累积漂移。避免选时间不清晰、难以确认是否为同一句对白的位置。随仓的[双锚点渐进漂移样例](examples/two_anchor_sync/README.md)可直接演示：原字幕第 2 秒和第 12 秒分别对应视频第 3 秒和第 15 秒，A、B 两处偏移分别为 `+1` 秒和 `+3` 秒，倍率为 `(15 - 3) / (12 - 2) = 1.2`。因此起点 `2、7、12` 秒映射为 `3、9、15` 秒，各条 1 秒字幕变为 1.2 秒；随附的[校准结果](examples/two_anchor_sync/校准结果.srt)可供对照。

先预览映射，再将结果导出到新文件；输入字幕不会被覆盖：

```bash
export TMPDIR="${TMPDIR:-$(mktemp -d)}"
mkdir -p "$TMPDIR"
WORK_DIR="$(mktemp -d "$TMPDIR/captioncut-retime.XXXXXX")"
captioncut retime examples/two_anchor_sync/渐进漂移.srt \
  --source-a 2 --target-a 3 --source-b 12 --target-b 15 \
  --preview-only
captioncut retime examples/two_anchor_sync/渐进漂移.srt \
  --source-a 2 --target-a 3 --source-b 12 --target-b 15 \
  --output "$WORK_DIR/校准后.srt"
diff -u examples/two_anchor_sync/校准结果.srt "$WORK_DIR/校准后.srt"
```

预览会显示两处锚点映射、线性倍率、A/B 偏移及整轨跨度变化，但不写文件；导出成功后会显示保存路径，`diff` 无输出表示导出结果与随仓样例一致。若要检查视频烧录效果，将 `VIDEO` 改为自己的视频路径（视频需覆盖第 2 至 16.2 秒），再用正式 `captioncut preview` 生成预览。播放预览并检查开头、结尾锚点及中间对白，确认字幕出现时间与画面、声音一致：

```bash
VIDEO="/path/to/your/video.mp4"
captioncut preview "$VIDEO" \
  -s "$WORK_DIR/校准后.srt" --start 2 --duration 14.2 \
  -o "$WORK_DIR/校准预览.mp4"
```

`retime` 也可读取 SRT 或 WebVTT，输出格式由输出文件扩展名决定；输入与输出路径必须不同。重复或倒序锚点、负锚点时间等错误会用中文说明原因且不生成输出。下面示范将 SRT 转成 WebVTT 后校准：

```bash
export TMPDIR="${TMPDIR:-$(mktemp -d)}"
mkdir -p "$TMPDIR"
WORK_DIR="$(mktemp -d "$TMPDIR/captioncut-retime-vtt.XXXXXX")"
captioncut subtitle-convert examples/two_point_retiming/人为漂移字幕.srt \
  --output "$WORK_DIR/人为漂移字幕.vtt"
captioncut retime "$WORK_DIR/人为漂移字幕.vtt" \
  --source-a 2 --target-a 3 --source-b 12 --target-b 13 \
  --output "$WORK_DIR/校准后的字幕.vtt"
```

比如原字幕第 2 秒和第 12 秒分别对应视频第 3 秒和第 13 秒，两个偏移都为 `+1` 秒，因此双锚点结果就是整轨统一延后 1 秒。

在已安装项目依赖的 Python 环境中，确保 `ffmpeg`、`ffprobe` 可用，即可运行不需要浏览器的本地自检：

```bash
python scripts/smoke_captioncut_two_anchor_sync.py
```

脚本会本地生成测试视频和漂移字幕，调用正式 CLI 校准并烧录预览，检查两处锚点、中间字幕、字幕时长、字幕烧录、完整视频解码及输入文件未改写。成功后会打印临时输出目录（优先使用 `TMPDIR`），保留 `source.mp4`、`drifting.srt`、`calibrated.srt`、`preview.mp4`、A/B 两处原视频与预览的对照帧（`anchor-a-*.png`、`anchor-b-*.png`）及 `verification.json`，便于打开视频和图片人工复核。

### 网页逐步操作

安装 FFmpeg 后，可用下面的命令在临时目录中生成一段 22 秒原创短片和一份人为漂移的 SRT，再启动网页编辑器：

```bash
export TMPDIR="${TMPDIR:-$(mktemp -d)}"
mkdir -p "$TMPDIR"
WORK_DIR="$(mktemp -d "$TMPDIR/captioncut-two-point.XXXXXX")"
python3 examples/two_point_retiming/generate_sample.py --output-dir "$WORK_DIR/sample"
captioncut serve --workspace "$WORK_DIR/workspace"
```

启动命令后，按以下步骤操作：

1. 打开终端显示的 CaptionCut 地址。
2. 选择 `$WORK_DIR/sample/原创夜航短片.mp4`，再导入 `$WORK_DIR/sample/人为漂移字幕.srt`（也支持 WebVTT）。
3. 在“**双点校正字幕漂移**”面板的“开头对白”中选择第 2 条字幕，在“结尾对白”中选择第 6 条字幕。
4. 在两个“实际时间（秒）”输入框分别填写 `3` 和 `15`；也可以播放视频后点击“取当前播放位置”。
5. 检查自动更新的整轨校准预览；样例中原第 7 秒的字幕应移到第 9 秒。
6. 预览未确认前，SRT/WebVTT 和视频导出按钮保持不可用，这是为了避免误导出。
7. 确认无误后点击“确认应用这条预览”，再检查播放器和字幕列表中的时间。
8. 如需回退，点击“撤销校正并恢复原时间”，确认标记恢复到第 7 秒后再重新应用。
9. 在导出区域选择 SRT 或 WebVTT，也可以导出视频；导入的原字幕文件不会被改写。
10. 使用完毕后在终端按 `Ctrl+C` 退出网页服务，再运行 `rm -rf -- "$WORK_DIR"` 清理样片和工作区。CLI 示例的临时工作目录也可用同样方式清理。

安装开发依赖并准备好 FFmpeg 后，可运行下面的回归与实跑冒烟命令。冒烟脚本会调用正式 CLI、启动本地网页并通过 Playwright Chromium 完成预览和下载，再将网页下载的校准 SRT 与生成的视频交给 `captioncut render`。它会检查锚点、中间字幕比例、中文多行内容、重复和倒序锚点的错误提示、输入文件不变、成片流信息及完整 FFmpeg 解码。日志、结果文件、成片和浏览器截图保存在 `TMPDIR` 下的证据目录中；命令会复用 Playwright 已有的浏览器缓存或当前 `PLAYWRIGHT_BROWSERS_PATH`，不会重复安装：

```bash
export TMPDIR="${TMPDIR:-$(mktemp -d)}"
mkdir -p "$TMPDIR"
export UV_CACHE_DIR="$TMPDIR/uv-cache"
export UV_PROJECT_ENVIRONMENT="$TMPDIR/venv"
export PYTHONPYCACHEPREFIX="$TMPDIR/captioncut-pycache"
uv run pytest -q -o "cache_dir=$TMPDIR/pytest-cache" tests/test_two_point_retiming.py tests/test_two_point_retiming_cli.py tests/test_two_point_retiming_sample.py tests/test_two_point_retiming_ui.py
uv run python scripts/smoke_two_anchor_sync.py
```

## 翻译字幕并预览双语效果

翻译需要联网。网页会在发送字幕前提示并要求确认；只有字幕文本会发送到 MyMemory，视频不会发送给该服务。服务可能暂时不可用或达到额度限制。

打开编辑器后，导入视频与主字幕 SRT，在“字幕翻译”区域选择“源语言”和“目标语言”，勾选发送确认，再点击“生成第二语言字幕”。若已有第二语言字幕，网页会先确认是否替换其内容及配对。译文会沿用每条主字幕的时间轴，逐条写入第二语言字幕栏，并自动切换双语预览。可逐条修改译文，在播放器中检查效果，再选择“只显示主字幕”“只显示第二语言”或“双语（主字幕在上）”导出 SRT 或视频。生成译文不会修改主字幕或导入的 SRT；请求失败，或翻译期间字幕、语言、项目等发生变化时，不会用本次结果覆盖现有字幕。

每条原字幕最多可发送 500 个 UTF-8 字节（不是 500 个汉字），超限会在请求前提示。无需 API 密钥，但网络断开、服务异常或额度耗尽时会报错，请按提示检查后重试；不会自动切换为离线翻译。机器译文可能有误，导出前应逐条人工校对，发送前也请检查字幕是否含有敏感信息。

也可以在命令行生成保存原文、译文、语言设置和原时间轴的 JSON 校对文件。以下 `translate` 命令会立即将字幕文本发送给 MyMemory，不会再次询问确认；后续 `translation-review` 预览、修改和导出均在本地完成，不会重新调用翻译服务：

```bash
translation_dir="$(mktemp -d "${TMPDIR:-/tmp}/captioncut-translation.XXXXXX")"
captioncut translate examples/sample.srt \
  --source-language zh-CN --target-language en \
  --review-output "$translation_dir/待复核翻译.json"

captioncut translation-review "$translation_dir/待复核翻译.json"

captioncut translation-review "$translation_dir/待复核翻译.json" \
  --set 1 "In the morning, the light slowly spreads."

captioncut translation-review "$translation_dir/待复核翻译.json" \
  --output "$translation_dir/英文字幕.srt" --mode secondary
captioncut translation-review "$translation_dir/待复核翻译.json" \
  --output "$translation_dir/中英双语字幕.srt" --mode bilingual
```

两个命令都会在终端逐条显示序号、原时间范围、原文和译文。序号从 1 开始；`--set 序号 "译文"` 可重复指定，并将修改写回同一 JSON 校对文件，不会修改源 SRT；不带 `--set` 时只读取校对文件。`--mode secondary` 导出单语译文，`--mode bilingual` 导出原文在上、译文在下的双语字幕，均沿用每条原字幕的时间轴。`translate` 也支持可选的 `--output` 与 `--mode`，可直接导出尚未校对的 SRT；输出路径必须与源字幕、校对文件不同。

原文和目标语言须不同，支持 `zh-CN`（简体中文）、`zh-TW`（繁体中文）、`en`（英语）、`ja`（日语）、`ko`（韩语）、`fr`（法语）、`de`（德语）、`es`（西班牙语）、`it`（意大利语）、`pt`（葡萄牙语）和 `ru`（俄语）。

## 导入并预览双语字幕

启动网页编辑器后，依次导入视频、主字幕 SRT 和第二语言 SRT。两份字幕会在编辑区按条目左右并排，方便同时修改文本和起止时间。CaptionCut 会自动建立一对一匹配，并检查时间是否一致；时间重叠只是匹配候选的依据，不表示两条字幕的起止时间相同，也不保证文本对应正确。

检查提示会列出已匹配对数、两侧未匹配条目，以及时间不一致或重叠冲突。涉及不一致的条目会显示主字幕和第二语言各自的序号与具体起止时间，便于对照定位；即使两侧都已匹配，也可能仍有时间差，不能只依据已匹配数量判断检查通过。

使用行内下拉菜单可手动修改对应关系或解除错误配对；一对一匹配会自动解除旧关联。手动配对不会修改任一侧的起止时间，也不能消除时间差。请核对文本，在左右两栏修正有误的起止时间；需要重新计算对应关系时，点击“按时间重新对齐”，再逐条检查提示。仍有未修正的时间不一致或对齐冲突时，不能导出合并双语 SRT，不会通过扩大两条字幕的合并时间范围来绕过检查。

确认检查通过后，可选择“只显示主字幕”“只显示第二语言”或“双语（主字幕在上）”预览。双语模式下，点击“导出合并双语 SRT”保存主字幕在上、译文在下的字幕，也可点击“导出带字幕视频”烧录双语字幕。导入的两份 SRT 不会被覆盖。

### 按时间重叠配对并下载

也可独立按时间重叠生成双语 SRT，无需导入视频。在网页的“按时间重叠制作双语 SRT”区域分别选择主字幕和第二语言 SRT，点击“生成双语 SRT”，再点击“下载双语 SRT”。每条主字幕的起止时间保持不变；所有与它时间重叠的第二语言字幕按第二字幕文件中的原顺序放在主字幕文本下方。建议第二字幕文件本身按字幕出现顺序排列。没有匹配到第二语言字幕的主字幕仍会保留，并报告未匹配主字幕的数量；不与任何主字幕重叠的第二语言字幕不会写入结果。此操作不会改写两份输入文件。

下面的例子展示了第二语言时间略有偏移、单条主字幕对应多条第二语言字幕，以及一条没有匹配项的主字幕。Linux 和 macOS 可复制整段命令运行：

```bash
OVERLAP_DIR="$(mktemp -d)"
cd "$OVERLAP_DIR"
cat > 主字幕.srt <<'SRT'
1
00:00:01,000 --> 00:00:03,000
主字幕甲

2
00:00:03,200 --> 00:00:04,800
主字幕乙

3
00:00:06,000 --> 00:00:07,200
未配对的主字幕丙
SRT
cat > 辅助字幕.srt <<'SRT'
1
00:00:00,900 --> 00:00:01,500
辅助甲一

2
00:00:01,600 --> 00:00:02,400
辅助甲二

3
00:00:03,000 --> 00:00:03,700
辅助乙一

4
00:00:04,000 --> 00:00:04,900
辅助乙二

5
00:00:05,000 --> 00:00:05,500
孤立的辅助字幕
SRT
captioncut bilingual-align 主字幕.srt --secondary-subtitles 辅助字幕.srt --overlap-output 双语.srt
cat 双语.srt
```

输出保留三条主字幕的时间轴；第一条和第二条主字幕分别接上两条重叠的辅助文本，第三条主字幕仍保留。本例会报告 1 条未匹配主字幕；“孤立的辅助字幕”没有与主字幕重叠，因此不会输出。预期的 `双语.srt` 内容如下：

```srt
1
00:00:01,000 --> 00:00:03,000
主字幕甲
辅助甲一
辅助甲二

2
00:00:03,200 --> 00:00:04,800
主字幕乙
辅助乙一
辅助乙二

3
00:00:06,000 --> 00:00:07,200
未配对的主字幕丙
```

### 双锚点校准后合并并预览

随仓的[英文主字幕](examples/bilingual_subtitles/primary_english.srt)和[渐进漂移的中文第二字幕](examples/bilingual_subtitles/secondary_chinese_drift.srt)为原创虚构内容。示例包含正常的一对一字幕、一条主字幕对应两条译文、没有译文的主字幕和一条孤立译文。主字幕时间已对齐到随仓的 8 秒样片；第二字幕采用从 0 秒到 5 秒逐渐漂移的时间轴，因此示例按两个锚点将第二字幕第 0 秒映射到视频第 1 秒、第 5 秒映射到视频第 7 秒，再按时间重叠投影到主字幕时间轴。因为样例有拆分和缺失条目，使用 `--overlap-output`；严格的 `--srt-output` 双语合并适用于逐条匹配且无时间冲突的字幕，会拒绝未解决的未匹配项或时间冲突。

以下命令适用于 Linux 和 macOS，从仓库根目录运行。先按[系统要求与安装](#系统要求与安装)准备 `ffmpeg`、`ffprobe` 和中文字库；命令会在临时目录创建虚拟环境、安装 CaptionCut、校准第二字幕、合并并烧录预览，不会覆盖样例或在仓库内生成输出文件：

```bash
export TMPDIR="${TMPDIR:-$(mktemp -d)}"
mkdir -p "$TMPDIR"
export PIP_CACHE_DIR="$TMPDIR/captioncut-pip-cache"
export PYTHONPYCACHEPREFIX="$TMPDIR/captioncut-pycache"
python3 -m venv "$TMPDIR/captioncut-venv"
source "$TMPDIR/captioncut-venv/bin/activate"
python -m pip install --upgrade pip
python -m pip install .

WORK_DIR="$(mktemp -d "$TMPDIR/captioncut-bilingual.XXXXXX")"
captioncut retime examples/bilingual_subtitles/secondary_chinese_drift.srt \
  --source-a 0 --target-a 1 --source-b 5 --target-b 7 \
  --output "$WORK_DIR/second-chinese-aligned.srt"
captioncut bilingual-align examples/bilingual_subtitles/primary_english.srt \
  --secondary-subtitles "$WORK_DIR/second-chinese-aligned.srt" \
  --overlap-output "$WORK_DIR/bilingual.srt"
captioncut preview examples/subtitle_chapters/original.mp4 \
  -s "$WORK_DIR/bilingual.srt" --start 0 --duration 8 \
  -o "$WORK_DIR/bilingual-preview.mp4"
```

校准后第一条和最后一条译文分别对齐到主字幕第 1 条和第 4 条；主字幕第 2 条会按第二字幕文件原顺序接上两条译文，第 3 条无译文但仍保留，孤立译文不会输出。预览需要 FFmpeg 和系统中文字库；成片及中间校准文件位于 `$WORK_DIR`。

命令行可检查匹配结果与时间冲突，序号从 1 开始；`--pair 主字幕序号:第二语言序号` 手动配对，`--unpair-primary` 和 `--unpair-secondary` 分别解除指定一侧的匹配：

```bash
captioncut bilingual-align 主字幕.srt \
  --secondary-subtitles 译文.srt
captioncut bilingual-align 主字幕.srt \
  --secondary-subtitles 译文.srt \
  --pair 2:3 --pair 4:5
captioncut bilingual-align 主字幕.srt \
  --secondary-subtitles 译文.srt \
  --unpair-primary 2 --unpair-secondary 4
```

每次运行都会重新读取输入字幕并自动匹配；配对和解除配对只对本次命令生效，不会写回源 SRT。它们只修正对应关系，不能修复时间差。时间有误时，请在网页中编辑，或另存修正后的 SRT，再重新检查。导出时须在同一条命令中指定所需配对参数；存在未修正的时间冲突时，双语 SRT 导出会取消，并保留原有输出文件。

以下命令使用已校正的两份字幕导出合并 SRT，再导出双语视频。`--subtitle-mode` 可设为 `bilingual`（默认）、`primary` 或 `secondary`；`--srt-output` 导出与所选模式相同的 SRT，输出路径须与两份输入字幕不同：

```bash
captioncut bilingual-align 主字幕-已校正.srt \
  --secondary-subtitles 译文-已校正.srt \
  --srt-output /tmp/合并字幕.srt

captioncut render input.mp4 -s 主字幕-已校正.srt \
  --secondary-subtitles 译文-已校正.srt --subtitle-mode bilingual \
  --srt-output /tmp/合并字幕.srt -o /tmp/双语成片.mp4
```

运行 `captioncut bilingual-align --help` 和 `captioncut render --help` 查看完整参数。

## 搜索字幕并定位金句

在本地网页载入视频，再导入 SRT 或 WebVTT（VTT）主字幕。在字幕区域的搜索框输入人名、关键词或一句台词，结果会列出命中字幕并显示命中数量。点击结果可选中对应字幕并将播放器跳到字幕开始时间，逐条试听和查看上下文；搜索不修改字幕内容。

仓库附带的 `examples/subtitle_chapters/original.mp4` 是一段约 8 秒的原创几何动画短片，`examples/chapters.srt` 为它提供了五条已知时间点的简体中文字幕。其中“第1章：让画面开始”位于 0–1.5 秒，“一个想法，从这里延续到下一章。”位于 3.5–4.5 秒，“第2章：把故事剪成片段”位于 4–5.5 秒。搜索“章”会命中第 1 条、第 3 条和第 4 条字幕。

在仓库根目录启动本地编辑器：

```bash
captioncut serve --workspace /tmp/captioncut-quote-clips
```

在浏览器打开终端显示的本地地址，导入 `examples/subtitle_chapters/original.mp4` 和 `examples/chapters.srt`，然后搜索“章”。依次点击三个结果，播放器应分别定位到 0、3.5 和 4 秒，可试听确认字幕内容与画面。

也可在命令行中直接查询 SRT 或 VTT 字幕，不需要载入视频或启动网页：

```bash
captioncut subtitle-search examples/chapters.srt "章"
```

结果按起始时间稳定排序；起始时间相同时保持字幕文件中的原顺序。每条结果显示字幕序号、起止秒数和文本；没有命中时会显示简体中文提示。该命令只读取字幕，不改写输入文件。

### 按关键词导出台词片段

`dialogue-clip` 读取视频和 SRT 或 WebVTT 字幕，按关键词搜索并导出一条命中所在的片段。`--before` 和 `--after` 指定台词前后各保留多少秒，默认均为 0，片段范围会裁切到视频边界。导出同时生成烧录字幕的 MP4 和按片段起点重新计时的 SRT。导出需要 `ffmpeg` 和 `ffprobe`，烧录中文字幕需要系统安装中文字库。安装方式见[系统要求与安装](#系统要求与安装)。

在仓库根目录运行以下命令，生成样片并导出第二个“灯塔”命中。

```bash
WORK_DIR="$(mktemp -d "${TMPDIR:-/tmp}/captioncut-dialogue-search-XXXXXX")"

python3 examples/dialogue_search/generate_sample.py \
  --output "$WORK_DIR/dialogue.mp4"

captioncut subtitle-search examples/dialogue_search/sample.srt "灯塔"

captioncut dialogue-clip "$WORK_DIR/dialogue.mp4" \
  -s examples/dialogue_search/sample.srt \
  "灯塔" \
  --match 2 \
  --before 0.25 \
  --after 0.25 \
  -o "$WORK_DIR/dialogue-clip.mp4" \
  --subtitle-output "$WORK_DIR/dialogue-clip.srt"
```

`--match` 是按起始时间稳定排序后的匹配项序号，从 1 开始。示例中的第 2 个匹配项是原字幕第 3 条，源时间为 3.75–5.25 秒。前后各保留 0.25 秒后，导出视频取自源视频的 3.50–5.50 秒，SRT 中的台词时间为 `00:00:00,250 --> 00:00:01,750`。省略 `--match` 时，命令会列出匹配项并提示输入序号。省略 `--subtitle-output` 时，SRT 会与 MP4 同目录且使用相同的文件名主体。两个输出路径都需指向新文件。

网页中可勾选搜索结果，点击“将勾选字幕设为片段”，再调整起止时间、试听并导出。PowerShell 命令、导出结果检查和完整网页步骤见[台词搜索示例](examples/dialogue_search/README.md)。

## 按连续字幕范围导出视频片段

`subtitle-range-clip` 根据输入字幕中的连续条目选择一段视频，同时导出 MP4 和对应 SRT。`--range START:END` 的序号按输入顺序从 1 开始，包含起止两条字幕，不是 SRT 文件中写出的编号。片段从起始字幕的开始时间截到结束字幕的结束时间，保留中间的间隔，不将每句单独拼接；导出 SRT 从每条时间减去片段起点，并从 1 重新编号，保留多行正文。

与只处理字幕的 `subtitle-excerpt` 不同，此功能需要源视频以及可运行的 `ffmpeg` 和 `ffprobe`。视频通过 FFmpeg 重新编码裁剪，不是仅按关键帧复制视频流；烧录中文字幕还需要已安装的中文字体。

在仓库根目录、虚拟环境已激活的终端中运行以下 Linux 或 macOS 示例。`examples/sample.srt` 已随仓库提供；先用仓库脚本在 `TMPDIR` 下的新目录中生成约 8 秒的原创几何动画，输入视频和导出结果都不会写入仓库：

```bash
export TMPDIR="${TMPDIR:-$(mktemp -d)}"
mkdir -p "$TMPDIR"
RANGE_DIR="$(mktemp -d "$TMPDIR/captioncut-subtitle-range-XXXXXX")"
python examples/generate_sample.py --output "$RANGE_DIR/original.mp4"
captioncut subtitle-range-clip "$RANGE_DIR/original.mp4" \
  -s examples/sample.srt --range 2:3 \
  -o "$RANGE_DIR/subtitle-range-2-3.mp4" \
  --subtitle-output "$RANGE_DIR/subtitle-range-2-3.srt"
ffprobe -v error -show_entries format=duration -of default=noprint_wrappers=1 "$RANGE_DIR/subtitle-range-2-3.mp4"
cat "$RANGE_DIR/subtitle-range-2-3.srt"
```

样例第 2 条字幕从 2.5 秒开始，第 3 条在 7.5 秒结束，因此预期源时间范围为 2.5–7.5 秒，导出视频约 5 秒。新 SRT 应有两条：第一条为 `00:00:00,000 --> 00:00:02,500`，第二条为 `00:00:02,500 --> 00:00:05,000`。命令会显示所选序号、实际源时间范围和两个输出路径。

`--subtitle-output` 也可写为 `--srt-output`。输出视频使用 `.mp4`，字幕使用 `.srt`；输出不能覆盖输入文件或任何已有文件，再次运行时请更换输出路径。起止序号必须满足 `1 ≤ START ≤ END ≤ 字幕条数`；如只需一条，可使用 `--range 2:2`。完整参数见 `captioncut subtitle-range-clip --help`。

在前面的章节样例中，搜索“章”后选中字幕第 4 条“第2章：把故事剪成片段”，可将第 3–4 条字幕一起截出，保留两句之间的画面。网页中可填写起止字幕序号 `3` 和 `4`。在命令行中可按同一组序号导出到临时目录。

```bash
OUTPUT_DIR="$(mktemp -d "${TMPDIR:-/tmp}/captioncut-keyword-seek-XXXXXX")"
captioncut subtitle-search examples/chapters.srt "章"
captioncut subtitle-range-clip examples/subtitle_chapters/original.mp4 \
  -s examples/chapters.srt --range 3:4 \
  -o "$OUTPUT_DIR/chapter-context.mp4" \
  --subtitle-output "$OUTPUT_DIR/chapter-context.srt"
```

### 网页选择与导出

运行 `captioncut serve --workspace "$RANGE_DIR/workspace"`，在浏览器打开终端显示的本地地址，导入同一份 `$RANGE_DIR/original.mp4` 和 `examples/sample.srt`。在字幕片段区域填写起始字幕序号 `2`、结束字幕序号 `3`，先核对页面显示的实际源时间范围应为 2.5–7.5 秒，再点击“选取连续范围”并试听预览。确认后点击“导出 MP4 和 SRT”，从结果列表分别下载 MP4 与 SRT，并按上方预期时间检查字幕；源视频和原 SRT 不会被覆盖。

也可继续使用下方的搜索与勾选操作选择连续字幕或多个独立片段，再逐段调整时间与导出，无需使用命令行。

## 从搜索结果导出字幕片段

在搜索结果或字幕列表勾选要导出的句子。连续字幕会组成同一个片段，未选中的字幕会让片段分开。每段都可以单独调整起点和终点，并在播放器中预览该段；确认画面和字幕范围后，分别导出该段 MP4 与对应 SRT。导出沿用现有 FFmpeg 流程，不会自动把多个独立片段混剪成一条视频。

导入前文搜索示例中的 `examples/subtitle_chapters/original.mp4` 和 `examples/chapters.srt`。搜索“章”后，勾选第一个结果，再勾选后两个连续字幕结果，点击“将勾选字幕设为片段”：应得到一个独立片段和一个由连续字幕组成的片段。将两段边界分别设为 0.2–1.3 秒和 3.8–5.7 秒，逐段点击“试听此段”检查预览，再点击“导出 MP4 和 SRT”，从结果列表分别下载两段 MP4 与对应 SRT。

预期两段 MP4 时长约为 1.1 秒和 1.9 秒。第一份 SRT 的字幕从片段内 0 秒开始，结束于约 1.1 秒；第二份 SRT 中 3.5–4.5 秒的字幕裁切并换算为 0–0.7 秒，4–5.5 秒的字幕换算为 0.2–1.7 秒。所有导出字幕均相对各自片段起点重新计时，且不超出对应视频时长。源视频和原 SRT 保持不变。完成后按 `Ctrl-C` 停止服务。

可用以下端到端浏览器冒烟测试验证真实本地服务中的搜索、试听、片段预览及 MP4/SRT 导出；测试需要已安装开发依赖和可运行的 Chromium：

```bash
python -m pytest -q tests/test_quote_clips_browser.py
```

## 查找并批量替换字幕错词

导入视频和主字幕 SRT 或 WebVTT 后，在字幕编辑器的“查找与批量替换”面板中填写原词和新词，点击“预览命中”。命中列表会显示每条字幕的起止时间，以及替换前后的完整内容；默认全选，可取消不应修改的条目，也可重新选择全部命中项。确认后点击“应用所选替换”，字幕列表和视频画面预览会立即更新，修改也会同步到项目和后续导出。未选中的命中项保持不变，仍可继续选择并应用。

例如，字幕中多次把品牌名“星河”识别为“星合”，可以查找“星合”并替换为“星河”。查找区分大小写并逐字匹配；每条字幕中所有匹配处会一起替换。检查每个时间点的上下文并应用所选条目后，先在“导出格式”中选择 SRT 或 WebVTT，再点击字幕导出按钮或“导出带字幕视频”；替换后的字幕会进入现有字幕导出和 FFmpeg 视频烧录流程，原始素材文件不会被覆盖。

也可以直接用命令行预览或替换 SRT 或 VTT 字幕。输入文件支持 `.srt` 和 `.vtt`，输出格式由输出路径的扩展名决定。查找按文本逐字匹配并区分大小写；每条选中字幕中的所有匹配处都会替换。省略输出路径时只显示命中数量和每条字幕的时间、替换前后文本，不写入文件：

```bash
captioncut replace captions.srt --find 剪影 --replace 剪映
```

指定 `-o` 后，命令会先显示同样的预览，再请求确认并将结果写入新的 SRT 或 VTT 文件。可用 `--select` 只选择特定命中的字幕序号（从 1 开始，按输入字幕的序号计数，逗号分隔）；默认选择全部命中项。确认前会拒绝覆盖输入文件：

```bash
captioncut replace captions.srt --find 剪影 --replace 剪映 -o corrected.srt
captioncut replace captions.srt --find 剪影 --replace 剪映 --select 1,3 -o corrected.srt
```

需要在脚本或自动化中无交互导出时，可加 `--yes` 跳过确认，但必须指定新输出路径：

```bash
captioncut replace captions.srt --find 剪影 --replace 剪映 --select 1,3 -o corrected.srt --yes
```

只需确认命令参数时，可运行 `captioncut replace --help`。

仓库还提供精简端到端字幕替换冒烟脚本，会用临时字幕文件通过真实 CLI、网页预览和选择性应用，验证中文、多行字幕、时间码保持、SRT/WebVTT 导出以及输入文件不被覆盖；运行时会启动临时网页服务并复用现有 Playwright 浏览器：

```bash
python scripts/smoke_subtitle_find_replace.py
```

## 检测并剪除长时间静音

运行 `captioncut serve` 并导入带音轨的视频，在“检测静音并压缩视频”面板中设置音量阈值（dB）、最短静音时长，以及“前保留（秒）”和“后保留（秒）”，再点击“检测静音”。前后保留时长默认各为 0.15 秒，可设为 0 至 5 秒，步进 0.05 秒。CaptionCut 会分析视频的真实音轨，并在时间轴上标出符合条件的区间。提高阈值会把较轻的声音也纳入候选，增大最短时长则会忽略较短的停顿。阈值范围为 -90 至 0 dB，最短时长范围为 0.1 至 600 秒。修改参数后需要重新检测。

候选区间默认建议剪除。点击“试听本段”检查每段内容，再逐段点击“保留此段”或“剪除此段”。时间轴会标出当前选择，摘要会显示预计缩短时长和成片时长。前后保留时长用于把静音切点向两侧收回，避免切掉停顿边缘的字音。点击“预览紧凑成片”按当前选择试听拼接结果，确认后点击“导出紧凑视频”。CaptionCut 会使用现有 FFmpeg 导出流程，并按剪后时间轴重排字幕，保留项目中的字幕样式和音频设置，源视频保持不变。适合整理课程录屏、口播和会议录像，导出前请试听确认，避免剪掉轻声讲话或有用的停顿。

仓库提供包含三句普通话讲解和多段静音的真实音轨样例。先生成并打开网页：

```bash
python3 examples/silence_trimmer/generate_sample.py \
  --output examples/silence_trimmer/sample.mp4
captioncut serve
```

导入样例后设置“最短静音”为 1.5 秒、“音量阈值”为 -35 dB，并按需要调整剪辑边界前后的保留时长，再点击“检测静音”。在时间轴试听检测区间，点击中间区间的“保留此段”，再点击“预览紧凑成片”检查结果，最后点击“导出紧凑视频”。

命令行也可在生成静音检测计划时设置区间前后保留时长。`--keep-before` 和 `--keep-after` 的默认值均为 0.15 秒，表示静音候选边界两侧保留的时长：

```bash
captioncut silence-cut examples/silence_trimmer/sample.mp4 \
  --min-duration 1.5 --noise-db -35 \
  --keep-before 0.2 --keep-after 0.25 \
  --plan-output examples/silence_trimmer/plan.json --dry-run
```

计划生成后，可在 JSON 中将要保留的静音段 `remove` 改为 `false`，再通过 `--segments` 导出。编辑后的区间边界会作为最终选择使用，CLI 不会在导出时再次应用前后保留时长：

```bash
captioncut silence-cut examples/silence_trimmer/sample.mp4 \
  --segments examples/silence_trimmer/plan.json \
  --output examples/silence_trimmer/compact.mp4
```

样片生成方式和完整复现步骤见[静音剪辑样例说明](examples/silence_trimmer/README.md)。

## 为视频片段设置音频淡入淡出

导入带音轨的视频，设置“片段起点（秒）”和“片段终点（秒）”，再填写下方的“淡入时长（秒）”和“淡出时长（秒）”。每项填 0 秒即可关闭对应效果，两项时长之和不得超过片段时长。点击“生成片段试听”，然后按播放器上的播放按钮。调整片段范围或淡入淡出时长后，可以重新生成试听。

确认效果后点击“导出视频”。如果已添加字幕，按钮会显示为“导出带字幕视频”。下载的 MP4 会使用所选片段范围和音频渐变，并烧录已设置的字幕和样式。原始素材会保留。

在仓库根目录运行 `captioncut serve`，即可用自带的合成音轨样例试用。

在网页中打开 `examples/audio_export/sample.mp4`，将片段起点设为 1 秒、终点设为 5 秒，淡入和淡出各设为 1 秒。生成试听并播放，确认能听到音量在片段开头渐强、结尾渐弱后，点击“导出视频”。

## 添加背景音乐并在人声出现时自动压低

导入视频后，在音频设置中上传一份独立背景音乐文件，并选择视频中包含旁白的人声音轨。设置背景音乐音量（0 到 2 倍，默认 1）、淡入和淡出时长（默认均为 0 秒）、压低强度（默认 12 dB）以及说话结束后的恢复时间（默认 0.6 秒）。淡入和淡出时长之和不能超过当前片段时长；音乐短于成片片段时会循环铺满。

压低由所选旁白轨道的实际声音响度触发，说话时音乐降低，说话结束后按恢复时间平滑回升；字幕通常与人声同步，但系统不读取字幕时段来触发压低。点击“试听自动压低”可试听当前片段范围的混音，播放后调整参数并重新生成。确认效果后点击“导出视频”或“导出带字幕视频”；FFmpeg 会在成片中应用相同的音乐音量、淡入淡出和压低设置，并保留所选片段范围、画面与字幕。原视频和音乐文件都会保留。

旧的命令行 `captioncut audio-duck` 用于处理视频内已经分开的旁白和背景音轨。音轨序号从 0 开始，先查看序号，再把旁白所在的序号传给 `--voice-track`：

```bash
captioncut audio-duck input.mp4 --list-tracks
captioncut audio-duck input.mp4 --voice-track 1 --amount-db 18 --recovery 0.6 \
  --preview -o /tmp/captioncut-ducking-preview.m4a
captioncut audio-duck input.mp4 --voice-track 1 --amount-db 18 --recovery 0.6 \
  -o /tmp/captioncut-ducking.mp4
```

`--amount-db` 设置背景压低强度，`--recovery` 设置说话结束后的恢复时长；试听和成片使用相同参数。

## 框选画面局部打码

运行 `captioncut serve` 并导入视频后，在视频预览下方找到“局部打码”。点击“新增打码框”，再在画面上拖动鼠标框出手机号、地址或其他固定区域；最多可添加 5 个框。拖动框体可移动区域，拖动角点可调整大小。每个区域都能单独设置“开始（秒）”“结束（秒）”和“模糊强度”，也可以用“起点设为播放位置”或“终点设为播放位置”快速设定时间。点击“生成打码预览帧”可查看选定时刻实际应用滤镜后的画面；确认遮挡范围后，点击“导出打码视频”，CaptionCut 会通过 FFmpeg 生成一份带局部模糊效果的新视频，并保留音轨。原视频不会被修改。

可用仓库中的原创短片练习全程框和限时框。示例包含两个固定文字区域和合成音轨：

```bash
python3 examples/region_blur/generate_sample.py --output /tmp/captioncut-region-blur-original.mp4
captioncut serve
```

在网页中打开 `/tmp/captioncut-region-blur-original.mp4`，分别框选两个文字区域；为一个区域保留完整时间范围，为另一个填写较短的开始和结束时间。拖动播放头检查限时区域生效前、生效中和结束后的实际滤镜预览，再导出新视频。

仓库也附带一组可直接查看的成品：[原创原片](examples/region_blur/original.mp4)、[实际滤镜预览帧](examples/region_blur/preview.jpg)和[打码导出视频](examples/region_blur/blurred.mp4)。预览帧取自 1.5 秒，展示全程区域和 1 至 2 秒限时区域同时生效的效果。

样片生成命令、区域与时间设置、媒体规格及复现步骤见[局部打码样例说明](examples/region_blur/README.md)。

![原创样片的实际打码预览帧](examples/region_blur/preview.jpg)

区域按视频画面中的固定位置应用，不会识别或跟踪移动的人、物体或文字。如果敏感内容在画面中移动，需要手动为不同位置添加区域并设置相应的生效时间。

## 按字幕章节切分短片

生成原创 8 秒几何动画并启动网页，选择生成的视频和 [章节字幕样例](examples/chapters.srt)：

```bash
python examples/generate_sample.py --output /tmp/captioncut-demo.mp4
captioncut serve
```

在“按字幕拆分短片”区域，将“生成方式”设为“识别章节标题”，点击“生成片段”；也可选择“指定分割时间”并输入逗号分隔的秒数。样例的章节标题位于 0 秒和 4 秒，会生成两个各 4 秒的片段。可逐段修改名称与起止时间，通过 ↑/↓ 调整导出顺序，或点击“在播放位置新增”添加片段。用每段的“预览片段”检查播放范围，确认后点击“批量导出视频和字幕”，再通过结果列表中的“下载视频”和“下载对应字幕”分别保存 MP4 和 SRT。

导出的文件以顺序号和片段名称命名，视频使用当前字幕样式烧录文字。对应 SRT 从片段起点重新计时，跨越切分点的字幕会分别保留在两段中。样例中的“一个想法，从这里延续到下一章。”会分别出现在第一段的 3.5–4 秒和第二段的 0–0.5 秒。

命令行可先预览切分计划，再批量导出。以下命令使用同一个章节样例，在输出目录生成两组 MP4 和 SRT：

```bash
captioncut chapters /tmp/captioncut-demo.mp4 \
  --subtitles examples/chapters.srt --output /tmp/captioncut-chapters/ \
  --chapters --dry-run
captioncut chapters /tmp/captioncut-demo.mp4 \
  --subtitles examples/chapters.srt --output /tmp/captioncut-chapters/ \
  --chapters
```

指定时间点时，用 `--points` 替代 `--chapters`。例如按 2.5 秒和 5 秒切成三段：

```bash
captioncut chapters /tmp/captioncut-demo.mp4 \
  --subtitles examples/sample.srt --output /tmp/captioncut-clips/ \
  --points 2.5,5
```

如需在命令行中调整片段名称、起止时间或顺序，可先将切分计划保存为 JSON。编辑 JSON 中每段的 `name`、`start`、`end` 字段后，用 `--segments` 载入并导出；片段会按起始时间排序。

```bash
captioncut chapters /tmp/captioncut-demo.mp4 \
  --subtitles examples/sample.srt --output /tmp/captioncut-clips/ \
  --points 2.5,5 --plan-output /tmp/captioncut-plan.json --dry-run
# 编辑 /tmp/captioncut-plan.json 后按计划导出
captioncut chapters /tmp/captioncut-demo.mp4 \
  --subtitles examples/sample.srt --output /tmp/captioncut-clips/ \
  --segments /tmp/captioncut-plan.json
```

章节模式识别以“第X章/节/篇/部”、“Chapter N”或“【章节】”开头的字幕，视频起点和结尾会自动补齐。需要匹配其他标题格式时，命令行可传入 `--chapter-pattern` 正则表达式；包含命名捕获组 `(?P<title>...)` 时会用该组作为片段名称，否则使用整行字幕文本。运行 `captioncut chapters --help` 查看完整参数。

## 选择并预览字幕样式

导入视频和 SRT 后，在字幕剪辑台的“字幕样式”区域选择“经典白字”“醒目黄字”“半透明底板”或“纯色底板”，即可一键套用。点击某条字幕定位到画面，或播放视频，查看当前台词的实际预览效果。

需要微调时，从字体输入框的推荐列表选择本机已安装的常用字体，也可以直接输入其他已安装字体的名称。设置字号，用颜色选择器调整文字、描边和背景颜色，并通过“背景不透明度”控制底板效果，0% 为透明、100% 为纯色。还可以调整描边宽度，以及字幕在画面中的水平和垂直位置。每次修改都会立即更新播放器中的字幕，字幕文本和时间轴编辑可照常使用。

确认预览后点击“导出带字幕视频”，FFmpeg 会将所选字体、字号、颜色和背景烧录到成片中。导出的 SRT 保存字幕文本和时间。样式与字幕内容会保存在项目中，之后可重新打开继续编辑。

要复用当前外观，点击“保存为预设”并输入名称。之后从“样式预设”列表选择预设，再点击“套用”，也可重命名或删除预设。

选择预设后点击“设为默认”，新建的视频项目会自动使用该样式。再次点击“取消默认”可清除默认设置。一个工作区同时只能有一个默认预设。已有项目继续使用各自保存的样式，选择并套用预设即可更新该项目。

预设保存在当前 CaptionCut 工作区的 `subtitle-style-presets.json` 文件中。默认工作区是启动命令所在目录的 `.captioncut/` 文件夹，也可以用 `captioncut serve --workspace <目录>` 指定工作区。项目会保存当前字幕和样式，重启网页服务后可从项目列表重新打开。

命令行渲染可用 `--style-preset` 选择内置样式（`classic` / `经典白字`、`yellow` / `醒目黄字`、`soft-box` / `半透明底板`、`solid-box` / `纯色底板`），也可按名称或 ID 复用已保存样式。使用自定义工作区时，将同一目录传给 `--workspace`。`--style-preset` 与 `--style-file` 不能同时使用；不指定样式选项时仍使用原有默认样式，保存的默认预设不会自动改变命令行渲染。

```bash
export TMPDIR="${TMPDIR:-$(mktemp -d)}"
python examples/generate_sample.py --output "$TMPDIR/captioncut-demo.mp4"
captioncut render "$TMPDIR/captioncut-demo.mp4" \
  -s examples/sample.srt -o "$TMPDIR/captioncut-yellow.mp4" \
  --style-preset "醒目黄字"
```

## 自动跟随主体制作竖屏短视频

仓库附带[原创横屏示例](examples/vertical_reframe/sample.mp4)，包含左右边缘标记、9:16 与 1:1 取景边界、水平移动的人物占位和合成音轨。可直接用示例，也可以重新生成：

```bash
python3 examples/vertical_reframe/generate_sample.py --output /tmp/captioncut-vertical-demo.mp4
captioncut serve
```

在浏览器打开终端显示的本地地址，导入 `/tmp/captioncut-vertical-demo.mp4`，如需字幕，再导入 `examples/vertical_reframe/sample.srt`。在“输出比例”中选择 9:16、1:1 或保留原比例。

选择“固定位置裁切”后拖动预览上的取景框，固定保留指定区域。选择“自动跟随主体”后，CaptionCut 会在本机分析视频并生成随时间变化的取景轨迹；分析期间会显示进度提示。播放或拖动左侧原视频的播放位置时，右侧“最终画面预览”会同步显示对应时刻的竖屏构图。主体清楚、背景相对稳定且主体有明显移动的素材通常更适合自动跟随。选择“完整画面加模糊背景”会完整保留原画面，并用放大模糊的副本填满输出画布；原比例模式则保留输入画幅。

最终画面预览会同步显示字幕和选定构图。固定取景模式下确认位置后，或自动跟随模式下确认轨迹预览后，可按需填写片段起点和终点（秒，留空表示导出完整视频），再点击“导出视频”。FFmpeg 会按预览中的画布尺寸和固定位置或跟随轨迹生成成片，并保留所选时间范围内的音轨；成片会下载到本机，原视频不会被覆盖。改比例、切换方式或调整取景框后，预览和字幕布局会随之更新。自动跟随轨迹保存在当前项目设置中，重新打开项目时会针对当前视频重新分析。

命令行也可直接导出并烧录 SRT 字幕。下面的示例选择靠右的 9:16 取景，并导出第 1 至 7 秒：

```bash
captioncut crop /tmp/captioncut-vertical-demo.mp4 \
  --ratio 9:16 --mode crop --horizontal 78 --vertical 50 \
  --subtitles examples/vertical_reframe/sample.srt \
  --output /tmp/captioncut-portrait.mp4 \
  --start 1 --end 7 --font-size 32 --position 8
```

保留完整画面并使用模糊背景时，可将 `--mode crop` 改为 `--mode blur`；`--ratio` 也可设为 `1:1` 或 `original`。水平和垂直位置范围为 0 到 100，分别代表从左到右、从上到下移动取景框。运行 `captioncut crop --help` 查看完整参数。示例生成脚本为 `examples/vertical_reframe/generate_sample.py`，配套字幕为 `examples/vertical_reframe/sample.srt`。

如需验证网页中的主体跟随分析、轨迹预览和竖屏导出，可使用[原创移动主体样片与实测记录](examples/subject_reframe/README.md)。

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

批量处理时，可把视频目录传给命令，并把输出目录传给 `-o`。命令会扫描输入目录的第一层，每个音频文件按源视频文件名生成：

```bash
captioncut audio-export clips/ \
  --output exported-audio/ --format mp3
```

`--format aac` 会生成 `.m4a` 文件；若需要 ADTS `.aac` 文件，可在单文件导出时将输出路径写为 `.aac`。运行 `captioncut audio-export --help` 查看完整参数。

## 检查字幕并生成问题报告

渲染或导出前，可先检查 SRT 或 WebVTT（VTT）字幕并生成报告。报告按条目列出序号、时间范围、字幕文本、问题类型和改进建议，并汇总发现的问题；可用于定位时间异常、字幕重叠或单行过长等需要复核的内容。

默认生成 Markdown 报告并输出到终端，也可指定报告文件；将 `--format` 设为 `json` 可生成 JSON 报告：

```bash
captioncut lint subtitles.srt --format markdown --output report.md
captioncut lint subtitles.vtt --format json --output report.json
```

单行字幕长度默认以 42 个字符为上限，可通过 `--max-chars` 调整检查阈值，例如 `--max-chars 36`。检查只读取源字幕，不会修改字幕文件；它是现有 `captioncut render` 和网页导出流程之前的独立校对步骤，不会替代或改变原有导出方式。

## 独立烧录字幕

只需将一份字幕烧录进完整视频时，可直接使用 `captioncut burn`，无需启动网页。输入支持 SRT 或 WebVTT；用 `-o` 明确指定新视频的保存位置，例如：

```bash
captioncut burn input.mp4 \
  -s captions.srt \
  -o output-captioned.mp4 \
  --style-preset soft-box
```

`--style-preset` 可选 `classic`（经典白字）、`yellow`（醒目黄字）、`soft-box`（半透明底板）或 `solid-box`（纯色底板）；省略时使用默认样式。也可用 `--style-file style.json` 读取样式文件，或用 `--font-size`、`--color`、`--position-x`、`--position-y` 微调样式。烧录需要 FFmpeg 的 `ffmpeg`、`ffprobe` 命令和本机可显示中文的字体；安装方式见“系统要求与安装”。

该命令只读取源视频和字幕，将带字幕的新视频写到 `-o` 指定的位置，不会改写源文件；输出路径不能与输入视频或字幕相同。

## 命令行导出

首次使用命令行时，先按“系统要求与安装”配置 FFmpeg 和中文字体，并在 `TMPDIR` 中创建虚拟环境、安装 CaptionCut。以下命令在该临时目录中生成样片，导出带字幕视频和裁剪后的 SRT，再检查导出文件。

```bash
python examples/generate_sample.py --output "$TMPDIR/captioncut-demo.mp4"
captioncut render "$TMPDIR/captioncut-demo.mp4" \
  --subtitles examples/sample.srt \
  --output "$TMPDIR/captioncut-demo-captioned.mp4" \
  --srt-output "$TMPDIR/captioncut-demo-clipped.srt" \
  --start 1 --end 6 --offset 0.2 --font-size 36 --position bottom
test -s "$TMPDIR/captioncut-demo-captioned.mp4"
test -s "$TMPDIR/captioncut-demo-clipped.srt"
ffprobe -v error -show_entries format=duration \
  -of default=noprint_wrappers=1:nokey=1 "$TMPDIR/captioncut-demo-captioned.mp4"
```

`--start` 和 `--end` 的单位为秒。裁剪后的 SRT 会将字幕时间换算到新视频起点，并保留落在片段内的字幕部分。输出路径应与输入视频、输入字幕不同。原文件不会被覆盖。

要先检查整体字幕偏移，再导出校正后的 SRT 和烧录视频，可先用 `preview` 生成短预览，再用 `render` 导出。`--offset` 单位为秒，精度为毫秒（`0.001` 秒 = `1` 毫秒）；正数延后，负数提前：

```bash
export TMPDIR="${TMPDIR:-$(mktemp -d)}"
python examples/generate_sample.py --output "$TMPDIR/captioncut-offset-demo.mp4"
captioncut preview "$TMPDIR/captioncut-offset-demo.mp4" \
  -s examples/sample.srt --start 0 --duration 5 --offset 0.3 \
  -o "$TMPDIR/captioncut-offset-preview.mp4"
captioncut render "$TMPDIR/captioncut-offset-demo.mp4" \
  -s examples/sample.srt --offset 0.3 \
  --srt-output "$TMPDIR/captioncut-offset-corrected.srt" \
  -o "$TMPDIR/captioncut-offset-burned.mp4"
```

先播放 `captioncut-offset-preview.mp4` 检查偏移效果；确认后，第二条完整渲染命令会同时导出按相同偏移校正的 SRT 和烧录字幕的视频。原始 SRT 保持不变。

也可以先生成一段带字幕的预览视频，再用相同的字号、颜色和画面位置导出成片。以下命令处理前面生成的 `captioncut-demo.mp4` 的第 1 至 5 秒。预览用起点和时长指定范围，渲染用起点和终点。

```bash
captioncut preview "$TMPDIR/captioncut-demo.mp4" \
  -s examples/sample.srt -o "$TMPDIR/captioncut-demo-preview.mp4" \
  --start 1 --duration 4 --font-size 36 --color '#FFFFFF' \
  --position-x 50 --position-y 92
captioncut render "$TMPDIR/captioncut-demo.mp4" \
  -s examples/sample.srt -o "$TMPDIR/captioncut-demo-burned.mp4" \
  --start 1 --end 5 --font-size 36 --color '#FFFFFF' \
  --position-x 50 --position-y 92
```

`--position-x` 和 `--position-y` 的范围均为 0 到 100，分别按画面宽度从左向右、按画面高度从上向下定位字幕。预览默认从 0 秒开始，时长为 3 秒，字号为 40、颜色为 `#FFFFFF`，水平位置为 50%、垂直位置为 92%。

查看完整参数：

```bash
captioncut --help
captioncut preview --help
captioncut render --help
captioncut burn --help
captioncut bilingual-align --help
captioncut translate --help
captioncut translation-review --help
captioncut chapters --help
captioncut crop --help
captioncut audio-export --help
captioncut audio-duck --help
captioncut silence-cut --help
captioncut retime --help
python -m captioncut.gif_export --help
```

## 开发检查

本节仅供开发者和 CI 检查使用。普通用户不需要 `uv`、开发依赖或 Playwright；普通安装和网页使用请参阅前面的“快速开始”和“系统要求与安装”。

开发检查需要 `uv`、FFmpeg 和中文字幕字体。这里的开发环境位于 `$TMPDIR/venv`，与普通安装使用的 `$TMPDIR/captioncut-venv` 独立；以下 `uv run` 命令自动使用开发环境，无需激活普通安装环境。先按 CI 工作流安装依赖，并将环境和缓存放在临时目录：

```bash
export TMPDIR="${TMPDIR:-$(mktemp -d)}"
mkdir -p "$TMPDIR"
export UV_PROJECT_ENVIRONMENT="$TMPDIR/venv"
export UV_CACHE_DIR="$TMPDIR/uv-cache"
export PYTHONPYCACHEPREFIX="$TMPDIR/captioncut-pycache"
uv sync --locked --group dev
```

浏览器冒烟测试需要可运行的 Playwright Chromium。默认复用 Playwright 标准缓存中的浏览器；若已设置 `PLAYWRIGHT_BROWSERS_PATH`，也会沿用该路径。仅在全新环境确实缺少匹配版本的浏览器或系统依赖时才需安装；安装命令会使用当前路径设置，不会覆盖它：

```bash
uv run python -m playwright install --with-deps --only-shell chromium
```

准备好后，可运行命令行检查与真实媒体、浏览器冒烟测试：

```bash
uv run python -m compileall -q src/captioncut
uv run captioncut --help
uv run captioncut replace --help
uv run captioncut serve --help
uv run captioncut render --help
uv run captioncut burn --help
uv run captioncut bilingual-align --help
uv run captioncut translate --help
uv run captioncut translation-review --help
uv run captioncut chapters --help
uv run captioncut crop --help
uv run captioncut audio-export --help
uv run captioncut audio-duck --help
uv run captioncut silence-cut --help
uv run captioncut retime --help
uv run python -m captioncut.gif_export --help
uv run ruff check .
uv run pytest -q
uv run pytest -q tests/test_burn_subtitles_cli.py
uv run python scripts/smoke_burn_subtitles.py
uv run python scripts/smoke_two_anchor_sync.py
```

单独运行冷安装与导出恢复检查并保留日志、退出码和当前 SHA，避免整组开发示例后续失败时丢失这一步的证据：

```bash
EVIDENCE_DIR="$(mktemp -d "$TMPDIR/captioncut-export-evidence.XXXXXX")"
git rev-parse HEAD >"$EVIDENCE_DIR/head-sha.txt"
export_status=0
set -o pipefail
python scripts/smoke_captioncut_ci_recovery.py 2>&1 | tee "$EVIDENCE_DIR/export.log" || export_status=$?
printf '%s\n' "$export_status" >"$EVIDENCE_DIR/exit-code.txt"
printf '导出退出码：%s；证据目录：%s\n' "$export_status" "$EVIDENCE_DIR"
test "$export_status" -eq 0
```

随后运行 CI 的静态检查和完整测试：

```bash
export RUFF_CACHE_DIR="$TMPDIR/ruff-cache"
uv run --locked ruff check . && uv run --locked pytest -q -o "cache_dir=$TMPDIR/pytest-cache"
```

`smoke_captioncut_ci_recovery.py` 无参数，调用 `scripts/smoke_ci_export_recovery.sh`；需要可写且有足够空间的 `TMPDIR`，以及可从 `PATH` 找到的 `uv`、`ffmpeg`、`ffprobe` 和 `python`。脚本创建 `TMPDIR` 后会将其解析为绝对路径，再创建临时工作目录并切换到该目录。每次运行使用独立的空 UV 缓存和新虚拟环境，执行非 editable 安装；随后切换到临时工作目录调用刚安装的 `captioncut` CLI，并验证 CLI 来源、精确 SRT 内容、`ffprobe` 检测的 H.264/AAC 编码与时长、真实字幕帧，以及用 `ffmpeg -xerror` 完整解码。它是需要访问包索引的真实冷安装；不要设置 `UV_OFFLINE`，也不要用预热缓存冒充冷启动。UV 环境、导出产物及中间工作目录位于逐次临时子目录，脚本退出时会清理；用上面的 `tee` 保留的日志、退出码和 SHA 证据目录则可继续排障。此检查不需要 Chromium；运行浏览器冒烟测试时，才需要安装或配置与 Playwright 匹配的 Chromium，见上文浏览器依赖说明。

排障时先保留日志和退出码，并从最早的有效异常区分依赖下载失败与安装后的 CLI／FFmpeg 导出失败；不要在安装失败后改用旧环境的 CLI 冒充验证通过。导出失败时先确认 `ffmpeg`、`ffprobe` 与中文字幕字体可用。只清理本次运行的临时文件，不要删除整个 `TMPDIR`。本地检查成功只证明相应工作树的安装与导出链路，不代表远端 CI 已通过。

### 历史失败：根因仍未证实

CI 失败时，先定位具体运行、核对其 `head_sha`，并从最早失败的步骤开始排查；checkout warning 不能替代首错证据。已核对的公开运行摘要为：

- #250（run ID `50861411092`，SHA `d1469489b359db8758e72db21cd40b8c1b00687d`）的 `caption-replace` job 在“安装 FFmpeg、语音样例生成器与中文字幕字体”步骤运行 `sudo apt-get update && sudo apt-get install -y ffmpeg espeak-ng fonts-noto-cjk` 并退出 100；摘要没有 apt stderr，因此底层失败原因仍未证实。
- #259（run ID `51167046104`，SHA `367da525976b4590e57717dce1f67204c5a41e5a`）的 `browser-webvtt-and-retiming` job 退出 124。
- #260（run ID `51179961800`，SHA `80bc66269c46218a9e5b48618c6f973a30f13dcb`）因 `subtitles-and-bilingual` job 超过 6 分钟上限而取消。

上述失败属于不同 job 和提交；不能把 apt 步骤退出码直接当成底层根因，也不能把取消后出现的 “operation was canceled” 当作首错。

可对应的本地导出失败提供了首个有效异常，但它只证明本机隔离环境的依赖下载问题：在失败提交 `50a9451d19b8da8f82ea49df9533162232471aeb`、无预热 UV 缓存的临时目录中运行修复前命令：

```bash
TMPDIR="$(mktemp -d)" bash scripts/smoke_ci_export_recovery.sh
```

首个异常发生在导出前的 `uv sync`：解析 `hatchling>=1.26` 时访问 `https://pypi.org/simple/hatchling/`，重试 3 次后出现 `client error (Connect)`、`tcp connect error`、`Connection refused (os error 111)`。因此该证据的根因边界是“隔离冷启动环境无法连接 PyPI”，不是 GitHub Actions #250 的 apt 根因；原 Actions 摘要缺少 apt stderr，仍不能补推出其根因。

### 历史成功与本次 CI 状态

- 历史运行 `51254030723`（#261）的精确 `head_sha` 为 `445e91b00f67a6a51a9b9792ea045ddb9be3cefd`，`status=completed`、`conclusion=success`，五个必需 job 均成功；该结果只覆盖这个父提交，不能作为后续提交的绿灯。
- #262（run `51263987344`）的精确 `head_sha` 为 `7f7c8d8c0135a1b5165370a341d6acbb0086efbe`；`caption-replace`（job `158352529354`）第 6 步“安装 FFmpeg、语音样例生成器与中文字幕字体”记录为 UTC `2026-12-23T06:15:49Z`–`2026-12-23T06:21:55Z`、`conclusion=cancelled`，annotation 确认 job 达到 6 分钟上限。尚无该步骤的 apt stdout/stderr，底层原因仍未确认，不能据此认定未知 apt 错误已修复或该提交远端通过。

相对 `TMPDIR` 曾是本地 shell 脚本的路径处理缺陷，现由脚本规范化路径处理；修复该本地问题不说明 #250 的 apt exit 100 或 #262 六分钟取消的根因，也不能证明远端问题已修复。

验收当前提交的远端 CI 时，先将目标 run 的完整 `head_sha` 与该提交的完整 SHA 逐字符核对，再确认 run 为 `status=completed`、`conclusion=success`。以下五个 job 均须为 `status=completed`、`conclusion=success`：

- `static-and-cli`
- `browser-webvtt-and-retiming`
- `media-exports`
- `subtitles-and-bilingual`
- `caption-replace`

其他 SHA 的成功记录、本地冒烟通过或仍在运行的 run 都不能替代这些结果。

2026-12-27 对同一基线做了安装／导出入口前后复现。添加 Python 入口前，直接运行已有 shell 冒烟；添加入口后，以全新 UV 缓存运行 Python 包装入口：

```bash
before_cache="$(mktemp -d "$TMPDIR/captioncut-recovery-before-cache.XXXXXX")"
env -u UV_OFFLINE UV_CACHE_DIR="$before_cache" PYTHONPYCACHEPREFIX="$TMPDIR/captioncut-recovery-before-pycache" bash scripts/smoke_ci_export_recovery.sh >"$TMPDIR/recovery-before.log" 2>&1

after_cache="$(mktemp -d "$TMPDIR/captioncut-recovery-after-cache.XXXXXX")"
env -u UV_OFFLINE UV_CACHE_DIR="$after_cache" PYTHONPYCACHEPREFIX="$TMPDIR/captioncut-recovery-after-pycache" python scripts/smoke_captioncut_ci_recovery.py >"$TMPDIR/recovery-after.log" 2>&1
```

前一次在基线 SHA `7f7c8d8c0135a1b5165370a341d6acbb0086efbe` 上退出码为 `0`、耗时 `187` 秒；后一次在该基线上新增入口的工作树退出码为 `0`、耗时 `375` 秒。两次都完成隔离非 editable 安装、CLI 字幕导出、`ffprobe` 编码／时长检查、字幕画面检查和完整解码；对应日志与退出码保存在 `$TMPDIR/recovery-{before,after}.log` 和 `$TMPDIR/recovery-{before,after}-status.txt`。这证明已有本地安装／导出链路可用，但没有复现 #262 的 apt 步骤超时，也没有证实或修复其底层根因；新入口只将该实跑检查接入更方便的 Python 命令。

后续提交的精确 SHA、远端运行状态、结论和必需 job 结果记录在对应 PR/Issue 中；父提交绿灯、本地冒烟成功或缺失状态都不能替代这些证据。历史失败的根因仍保留各自的证据边界。

只需验证字幕时间平移时，可运行：

```bash
uv run python scripts/smoke_subtitle_time_shift.py --artifacts-dir "$TMPDIR/captioncut-time-shift-artifacts"
```

此测试复用上述开发依赖和 Playwright Chromium，在本机生成样片，验证 CLI 正、负、零偏移、跨零裁切、部分移除与全移除拒绝写出，以及网页播放预览、实际下载 SRT 与 CLI 输出一致，并检查原始字幕不变。`--artifacts-dir` 必须位于 `$TMPDIR` 下；运行成功后会保存 `cli-{zero,positive,negative,partial}.srt`、`web-{zero,positive,negative,partial}.srt`、`negative-offset-preview.png`、`partial-cues-removed.png`、`all-cues-removed.png`、正负偏移的 `*-offset-seek.png`，以及含实际命令、返回码和输出的 `command-evidence.json` 与检查汇总 `summary.json`。

只需验证字幕翻译、校对与导出时，可运行：

```bash
uv run pytest -q tests/test_subtitle_translation*.py
```

翻译测试通过可控响应验证成功和失败路径，不会向 MyMemory 发送字幕，也不消耗在线额度；真实在线翻译仍需要单独联网验证。

只需单独验证背景音乐混音时，可运行：

```bash
uv run pytest -q tests/test_audio_ducking_smoke.py
```

该冒烟测试会用 FFmpeg 生成人声视频和独立音乐，启动本地网页服务，上传音乐、试听混音并导出 MP4，检查说话时压低、恢复、淡入淡出和导出音轨。其余测试也会生成并导出真实视频，检查画幅、时长、字幕烧录、网页预览与下载。项目不依赖语音识别模型或 API 密钥；字幕翻译为可选联网功能。

只需验证字幕批量替换时，可运行 CI 中的完整回归命令，并实跑 CLI 与真实网页预览、应用及 SRT 下载：

```bash
uv run pytest -q tests/test_batch_caption_replace.py tests/test_caption_replace_cli.py tests/test_batch_caption_replace_smoke.py tests/test_subtitle_text_replace_smoke.py
python scripts/smoke_subtitle_text_replace.py
```

网页冒烟测试需要开发依赖和 Playwright Chromium。专用字幕替换冒烟会用真实 SRT 验证中文人名、多行字幕和零命中，启动本地网页并实际下载、重读替换后的 SRT；截图、下载文件和操作记录默认保存在 `$TMPDIR`，也可分别通过 `CAPTIONCUT_REPLACE_SMOKE_SCREENSHOT`、`CAPTIONCUT_REPLACE_SMOKE_DOWNLOAD` 和 `CAPTIONCUT_REPLACE_SMOKE_LOG` 指定保存位置。浏览器回归测试还会检查播放器预览及视频导出。
