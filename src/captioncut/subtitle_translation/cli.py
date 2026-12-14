"""字幕翻译及其校对命令。"""

from __future__ import annotations

import argparse
from collections.abc import Iterable
from pathlib import Path

from ..subtitles import read_srt
from . import LANGUAGES, TranslationProject, translate_cues


def _language_code(value: str) -> str:
    if value not in LANGUAGES:
        supported = ", ".join(LANGUAGES)
        raise argparse.ArgumentTypeError(f"不支持的语言代码：{value}；可用代码：{supported}")
    return value


def _path(value: str) -> Path:
    return Path(value).expanduser()


def _resolved(path: Path) -> Path:
    return path.resolve()


def _same_file(left: Path, right: Path) -> bool:
    if _resolved(left) == _resolved(right):
        return True
    return left.exists() and right.exists() and left.samefile(right)


def _validate_outputs(
    outputs: Iterable[tuple[str, Path]], protected: Iterable[tuple[str, Path]]
) -> None:
    protected_paths = list(protected)
    seen_outputs: list[tuple[str, Path]] = []
    for label, path in outputs:
        for protected_label, protected_path in protected_paths:
            if _same_file(path, protected_path):
                raise ValueError(f"{label}不能覆盖{protected_label}。")
        for previous_label, previous_path in seen_outputs:
            if _same_file(path, previous_path):
                raise ValueError(f"{label}不能与{previous_label}使用同一路径。")
            resolved_path = _resolved(path)
            resolved_previous = _resolved(previous_path)
            if (
                resolved_path in resolved_previous.parents
                or resolved_previous in resolved_path.parents
            ):
                raise ValueError(f"{label}不能与{previous_label}互为父级路径。")
        if path.exists() and not path.is_file():
            raise ValueError(f"{label}必须是文件路径，不能是目录或其他类型。")
        for parent in path.parents:
            if parent.exists():
                if not parent.is_dir():
                    raise ValueError(f"{label}的上级路径不是目录：{parent}")
                break
        seen_outputs.append((label, path))


def _print_preview(project: TranslationProject) -> None:
    for index, (source, translation) in enumerate(
        zip(project.source_cues, project.translations), start=1
    ):
        source_text = source.text.replace("\n", " / ")
        translated_text = translation.replace("\n", " / ")
        print(
            f"{index}. {source.start:.3f}–{source.end:.3f} 秒 | "
            f"原文：{source_text} | 译文：{translated_text}"
        )


def _translate(args: argparse.Namespace) -> int:
    source_path = _path(args.input)
    review_path = _path(args.review_output)
    output_path = _path(args.output) if args.output else None
    outputs = [("校对 JSON 输出", review_path)]
    if output_path is not None:
        outputs.append(("SRT 输出", output_path))
    _validate_outputs(outputs, [("源字幕", source_path)])

    try:
        cues = read_srt(source_path)
    except ValueError:
        raise ValueError("源字幕格式无效；请检查 SRT 时间码和 UTF-8 编码。") from None
    print(
        "即将经网络把字幕文本发送至 MyMemory；不需要 API 密钥，"
        "但服务有额度和可用性限制。",
        flush=True,
    )
    project = translate_cues(cues, args.source_language, args.target_language)
    project.source_path = _resolved(source_path)

    project.save(review_path)
    print(f"翻译校对文件已保存：{review_path}")
    if output_path is not None:
        project.export(output_path, args.mode)
        print(f"译文字幕已导出：{output_path}")
    _print_preview(project)
    return 0


def _parse_edits(edits: list[list[str]], project: TranslationProject) -> list[tuple[int, str]]:
    parsed: list[tuple[int, str]] = []
    for index_text, text in edits:
        try:
            display_index = int(index_text)
        except ValueError as error:
            raise ValueError(f"字幕序号必须为正整数：{index_text}") from error
        if display_index < 1:
            raise ValueError("字幕序号从 1 开始。")
        index = display_index - 1
        if index >= len(project.translations):
            raise ValueError(f"字幕序号超出范围：{display_index}")
        if not text.strip():
            raise ValueError(f"第 {display_index} 条译文不能为空。")
        parsed.append((index, text))
    return parsed


def _translation_review(args: argparse.Namespace) -> int:
    review_path = _path(args.review)
    output_path = _path(args.output) if args.output else None
    if output_path is not None:
        _validate_outputs(
            [("SRT 输出", output_path)], [("输入校对 JSON", review_path)]
        )

    try:
        project = TranslationProject.load(review_path)
    except ValueError:
        raise ValueError("校对文件格式无效；请使用有效的翻译校对 JSON 文件。") from None
    protected = [("输入校对 JSON", review_path)]
    edits = _parse_edits(args.edits or [], project)
    if project.source_path is not None:
        source_path = Path(project.source_path).expanduser()
        protected.append(("源字幕", source_path))
        if edits:
            _validate_outputs([("校对 JSON 输出", review_path)], [("源字幕", source_path)])
    if output_path is not None:
        _validate_outputs([("SRT 输出", output_path)], protected)

    for index, text in edits:
        project.edit(index, text)

    if edits:
        project.save(review_path)
        print(f"校对内容已写回：{review_path}")
    if output_path is not None:
        project.export(output_path, args.mode)
        print(f"字幕已导出：{output_path}")
    _print_preview(project)
    return 0


def register_commands(commands: argparse._SubParsersAction) -> None:
    """将翻译和校对命令注册到 CaptionCut 主 CLI。"""

    translate = commands.add_parser(
        "translate",
        help="经网络使用 MyMemory 翻译 SRT 并生成校对文件",
        description=(
            "将字幕文本发送至 MyMemory 在线翻译服务；不需要 API 密钥，"
            "但服务有额度限制且可用性取决于网络及服务状态。"
        ),
    )
    translate.add_argument("input", metavar="INPUT.srt", help="输入 SRT 字幕文件")
    translate.add_argument(
        "--source-language",
        required=True,
        type=_language_code,
        metavar="CODE",
        help="源语言代码",
    )
    translate.add_argument(
        "--target-language",
        required=True,
        type=_language_code,
        metavar="CODE",
        help="目标语言代码",
    )
    translate.add_argument(
        "--review-output",
        required=True,
        metavar="REVIEW.json",
        help="保存原文、译文和时间轴的校对项目文件",
    )
    translate.add_argument("--output", metavar="OUT.srt", help="可选的 SRT 输出路径")
    translate.add_argument(
        "--mode",
        choices=("secondary", "bilingual"),
        default="secondary",
        help="SRT 导出为仅第二语言或双语；默认 secondary",
    )
    translate.set_defaults(run=_translate)

    review = commands.add_parser(
        "translation-review",
        help="预览、修改并导出翻译校对项目",
        description="校对文件可重复使用；--set 序号从 1 开始，且可重复指定。",
    )
    review.add_argument("review", metavar="REVIEW.json", help="翻译校对项目文件")
    review.add_argument(
        "--set",
        dest="edits",
        action="append",
        nargs=2,
        metavar=("序号", "文本"),
        help="设置指定条目的译文，可重复指定",
    )
    review.add_argument("--output", metavar="OUT.srt", help="可选的 SRT 输出路径")
    review.add_argument(
        "--mode",
        choices=("secondary", "bilingual"),
        default="secondary",
        help="SRT 导出为仅第二语言或双语；默认 secondary",
    )
    review.set_defaults(run=_translation_review)
