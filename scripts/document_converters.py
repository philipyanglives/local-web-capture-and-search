#!/usr/bin/env python3
from __future__ import annotations

import csv
import io
import json
import mimetypes
import os
import posixpath
import re
import shutil
import subprocess
import tempfile
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Optional


MAX_EXTRACT_CHARS = 2_000_000
MAX_TABLE_ROWS = 300
MAX_TABLE_COLS = 50


@dataclass
class FormatInfo:
    extension: str
    mime_type: str
    label: str
    kind: str


@dataclass
class ConversionResult:
    markdown: str
    metadata: dict[str, Any] = field(default_factory=dict)
    extractor: str = "download"
    warnings: list[str] = field(default_factory=list)
    textual: bool = True
    original_extension: str = ""


MIME_TO_FORMAT: dict[str, tuple[str, str, str]] = {
    "application/pdf": (".pdf", "PDF 文档", "pdf"),
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": (
        ".docx",
        "Word 文档",
        "docx",
    ),
    "application/vnd.ms-word.document.macroenabled.12": (
        ".docm",
        "Word 宏文档",
        "docx",
    ),
    "application/msword": (".doc", "Word 文档", "legacy_doc"),
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": (
        ".xlsx",
        "Excel 表格",
        "xlsx",
    ),
    "application/vnd.ms-excel.sheet.macroenabled.12": (
        ".xlsm",
        "Excel 宏表格",
        "xlsx",
    ),
    "application/vnd.ms-excel": (".xls", "Excel 表格", "legacy_xls"),
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": (
        ".pptx",
        "PowerPoint 演示文稿",
        "pptx",
    ),
    "application/vnd.ms-powerpoint.presentation.macroenabled.12": (
        ".pptm",
        "PowerPoint 宏演示文稿",
        "pptx",
    ),
    "application/vnd.ms-powerpoint": (".ppt", "PowerPoint 演示文稿", "legacy_ppt"),
    "application/vnd.oasis.opendocument.text": (".odt", "ODT 文档", "odt"),
    "application/vnd.oasis.opendocument.spreadsheet": (".ods", "ODS 表格", "ods"),
    "application/vnd.oasis.opendocument.presentation": (".odp", "ODP 演示文稿", "odp"),
    "application/epub+zip": (".epub", "EPUB 电子书", "epub"),
    "application/rtf": (".rtf", "RTF 文档", "rtf"),
    "text/rtf": (".rtf", "RTF 文档", "rtf"),
    "text/csv": (".csv", "CSV 表格", "csv"),
    "text/tab-separated-values": (".tsv", "TSV 表格", "tsv"),
    "application/json": (".json", "JSON 文件", "json"),
    "application/xml": (".xml", "XML 文件", "xml"),
    "text/xml": (".xml", "XML 文件", "xml"),
    "application/yaml": (".yaml", "YAML 文件", "yaml"),
    "application/x-yaml": (".yaml", "YAML 文件", "yaml"),
    "text/yaml": (".yaml", "YAML 文件", "yaml"),
    "application/toml": (".toml", "TOML 文件", "toml"),
    "application/sql": (".sql", "SQL 文件", "sql"),
    "application/ofd": (".ofd", "OFD 文档", "ofd"),
}

EXT_TO_FORMAT: dict[str, tuple[str, str, str]] = {
    ".pdf": ("application/pdf", "PDF 文档", "pdf"),
    ".docx": (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "Word 文档",
        "docx",
    ),
    ".docm": (
        "application/vnd.ms-word.document.macroenabled.12",
        "Word 宏文档",
        "docx",
    ),
    ".doc": ("application/msword", "Word 文档", "legacy_doc"),
    ".dotx": (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.template",
        "Word 模板",
        "docx",
    ),
    ".xlsx": (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "Excel 表格",
        "xlsx",
    ),
    ".xlsm": (
        "application/vnd.ms-excel.sheet.macroenabled.12",
        "Excel 宏表格",
        "xlsx",
    ),
    ".xls": ("application/vnd.ms-excel", "Excel 表格", "legacy_xls"),
    ".xltx": (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.template",
        "Excel 模板",
        "xlsx",
    ),
    ".pptx": (
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        "PowerPoint 演示文稿",
        "pptx",
    ),
    ".pptm": (
        "application/vnd.ms-powerpoint.presentation.macroenabled.12",
        "PowerPoint 宏演示文稿",
        "pptx",
    ),
    ".ppt": ("application/vnd.ms-powerpoint", "PowerPoint 演示文稿", "legacy_ppt"),
    ".potx": (
        "application/vnd.openxmlformats-officedocument.presentationml.template",
        "PowerPoint 模板",
        "pptx",
    ),
    ".ppsx": (
        "application/vnd.openxmlformats-officedocument.presentationml.slideshow",
        "PowerPoint 放映文件",
        "pptx",
    ),
    ".odt": ("application/vnd.oasis.opendocument.text", "ODT 文档", "odt"),
    ".ods": ("application/vnd.oasis.opendocument.spreadsheet", "ODS 表格", "ods"),
    ".odp": ("application/vnd.oasis.opendocument.presentation", "ODP 演示文稿", "odp"),
    ".epub": ("application/epub+zip", "EPUB 电子书", "epub"),
    ".ofd": ("application/ofd", "OFD 文档", "ofd"),
    ".rtf": ("application/rtf", "RTF 文档", "rtf"),
    ".csv": ("text/csv", "CSV 表格", "csv"),
    ".tsv": ("text/tab-separated-values", "TSV 表格", "tsv"),
    ".json": ("application/json", "JSON 文件", "json"),
    ".jsonl": ("application/jsonl", "JSONL 文件", "jsonl"),
    ".xml": ("application/xml", "XML 文件", "xml"),
    ".yaml": ("application/yaml", "YAML 文件", "yaml"),
    ".yml": ("application/yaml", "YAML 文件", "yaml"),
    ".toml": ("application/toml", "TOML 文件", "toml"),
    ".sql": ("text/plain", "SQL 文件", "sql"),
    ".txt": ("text/plain", "纯文本", "text"),
    ".log": ("text/plain", "文本日志", "text"),
    ".md": ("text/markdown", "Markdown 文档", "markdown"),
    ".markdown": ("text/markdown", "Markdown 文档", "markdown"),
    ".png": ("image/png", "PNG 图片", "image"),
    ".jpg": ("image/jpeg", "JPEG 图片", "image"),
    ".jpeg": ("image/jpeg", "JPEG 图片", "image"),
    ".webp": ("image/webp", "WebP 图片", "image"),
    ".gif": ("image/gif", "GIF 图片", "image"),
    ".bmp": ("image/bmp", "BMP 图片", "image"),
    ".tif": ("image/tiff", "TIFF 图片", "image"),
    ".tiff": ("image/tiff", "TIFF 图片", "image"),
    ".svg": ("image/svg+xml", "SVG 图片", "image"),
    ".zip": ("application/zip", "ZIP 压缩包", "zip"),
}


def _base_mime(content_type: str) -> str:
    return (content_type or "").split(";", 1)[0].strip().lower()


def _safe_extension(value: str) -> str:
    extension = value.lower().strip()
    if extension and not extension.startswith("."):
        extension = "." + extension
    if re.fullmatch(r"\.[a-z0-9]{1,10}", extension):
        return extension
    return ""


def _filename_from_disposition(value: str) -> str:
    if not value:
        return ""
    for part in value.split(";")[1:]:
        key, _, raw = part.strip().partition("=")
        key = key.strip().lower()
        raw = raw.strip().strip('"')
        if key == "filename*":
            _, _, encoded = raw.partition("''")
            return urllib.parse.unquote(encoded or raw)
        if key == "filename" and raw:
            return urllib.parse.unquote(raw)
    return ""


def _zip_kind(data: bytes) -> tuple[str, str, str]:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = set(archive.namelist())
            if "word/document.xml" in names:
                return ".docx", "Word 文档", "docx"
            if "xl/workbook.xml" in names:
                return ".xlsx", "Excel 表格", "xlsx"
            if "ppt/presentation.xml" in names:
                return ".pptx", "PowerPoint 演示文稿", "pptx"
            if "OFD.xml" in names or any(name.startswith("Doc_0/") for name in names):
                return ".ofd", "OFD 文档", "ofd"
            if "mimetype" in names:
                try:
                    mimetype = archive.read("mimetype").decode("ascii", errors="ignore").strip()
                except Exception:
                    mimetype = ""
                if mimetype == "application/epub+zip":
                    return ".epub", "EPUB 电子书", "epub"
    except (zipfile.BadZipFile, OSError):
        pass
    return ".zip", "ZIP 压缩包", "zip"


def detect_format(
    final_url: str,
    headers: dict[str, str],
    content_type: str,
    data: bytes,
) -> FormatInfo:
    mime = _base_mime(content_type)
    disposition_name = _filename_from_disposition(headers.get("content-disposition", ""))
    url_name = urllib.parse.unquote(Path(urllib.parse.urlsplit(final_url).path).name)
    candidate_name = disposition_name or url_name
    extension = _safe_extension(Path(candidate_name).suffix)

    if extension and extension in EXT_TO_FORMAT:
        mapped_mime, label, kind = EXT_TO_FORMAT[extension]
        return FormatInfo(extension, mime or mapped_mime, label, kind)

    if mime in MIME_TO_FORMAT:
        mapped_extension, label, kind = MIME_TO_FORMAT[mime]
        return FormatInfo(mapped_extension, mime, label, kind)

    if mime in {"text/plain", "text/markdown"}:
        guessed = mimetypes.guess_extension(mime) or ".txt"
        kind = "markdown" if mime == "text/markdown" else "text"
        label = "Markdown 文档" if kind == "markdown" else "纯文本"
        return FormatInfo(guessed, mime, label, kind)

    if mime.startswith("image/"):
        guessed = mimetypes.guess_extension(mime) or ".img"
        return FormatInfo(guessed, mime, "图片", "image")

    if data.startswith(b"%PDF-"):
        return FormatInfo(".pdf", "application/pdf", "PDF 文档", "pdf")
    if data.startswith(b"{\\rtf"):
        return FormatInfo(".rtf", "application/rtf", "RTF 文档", "rtf")
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return FormatInfo(".png", "image/png", "PNG 图片", "image")
    if data.startswith(b"\xff\xd8\xff"):
        return FormatInfo(".jpg", "image/jpeg", "JPEG 图片", "image")
    if data.startswith((b"GIF87a", b"GIF89a")):
        return FormatInfo(".gif", "image/gif", "GIF 图片", "image")
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return FormatInfo(".webp", "image/webp", "WebP 图片", "image")
    if data.startswith(b"PK\x03\x04"):
        extension, label, kind = _zip_kind(data)
        return FormatInfo(extension, mime or "application/zip", label, kind)

    if extension:
        return FormatInfo(extension, mime, f"{extension[1:].upper()} 文件", "unknown")

    guessed = mimetypes.guess_extension(mime) if mime else None
    guessed = _safe_extension(guessed or "") or ".bin"
    return FormatInfo(guessed, mime, "未知文件", "unknown")


def decode_bytes(data: bytes, charset: Optional[str]) -> str:
    candidates: list[str] = []
    if charset:
        candidates.append(charset)
    if data.startswith(b"\xef\xbb\xbf"):
        candidates.append("utf-8-sig")
    candidates.extend(["utf-8", "gb18030"])
    seen: set[str] = set()
    for encoding in candidates:
        encoding = encoding.lower()
        if encoding in seen:
            continue
        seen.add(encoding)
        try:
            return data.decode(encoding, errors="strict")
        except (LookupError, UnicodeDecodeError):
            continue
    return data.decode("utf-8", errors="replace")


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _children_by_name(element: ET.Element, name: str) -> list[ET.Element]:
    return [child for child in list(element) if _local_name(child.tag) == name]


def _relationship_id(attributes: dict[str, str]) -> str:
    for key, value in attributes.items():
        if key.startswith("{") and _local_name(key).lower() == "id":
            return value
    return ""


def _fenced(text: str, language: str = "") -> str:
    longest = max((len(match.group(0)) for match in re.finditer(r"`+", text)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}{language}\n{text.rstrip()}\n{fence}"


def _markdown_table(rows: list[list[str]]) -> str:
    if not rows:
        return ""
    width = max((len(row) for row in rows), default=0)
    if width == 0:
        return ""
    normalized = [
        [re.sub(r"\s+", " ", cell).strip().replace("|", "\\|") for cell in row]
        + [""] * (width - len(row))
        for row in rows
    ]
    header = normalized[0]
    output = [
        "| " + " | ".join(header) + " |",
        "| " + " | ".join("---" for _ in range(width)) + " |",
    ]
    for row in normalized[1:]:
        output.append("| " + " | ".join(row) + " |")
    return "\n".join(output)


def _limit_output(
    markdown: str,
    warnings: list[str],
    metadata: dict[str, Any],
) -> str:
    if len(markdown) <= MAX_EXTRACT_CHARS:
        return markdown
    cut = markdown.rfind("\n", 0, MAX_EXTRACT_CHARS)
    if cut < MAX_EXTRACT_CHARS // 2:
        cut = MAX_EXTRACT_CHARS
    warnings.append(f"提取文本超过 {MAX_EXTRACT_CHARS} 字符，已截断；完整内容保存在原始文件中")
    metadata["text_truncated"] = True
    return markdown[:cut].rstrip() + "\n"


def _raw_only_result(info: FormatInfo, filename: str, reason: str) -> ConversionResult:
    title = Path(filename).stem or "原始文件"
    extension = info.extension
    markdown = (
        f"# {title}\n\n"
        f"> 原始文件已直接下载并保存为 `original{extension}`。\n>\n"
        f"> {reason}\n"
    )
    return ConversionResult(
        markdown=markdown,
        metadata={"title": title, "format": info.label},
        extractor="download_only",
        warnings=[reason],
        textual=False,
        original_extension=extension,
    )


def _parse_pdf_date(value: str) -> str:
    if not value:
        return ""
    match = re.match(r"D:(\d{4})(\d{2})?(\d{2})?", value)
    if not match:
        return value
    year, month, day = match.groups()
    return "-".join(part for part in (year, month, day) if part)


def _extract_pdf(
    data: bytes,
    info: FormatInfo,
    filename: str,
    timeout: int,
) -> ConversionResult:
    pages: list[str] = []
    metadata: dict[str, Any] = {}
    warnings: list[str] = []
    extractor = ""
    backend_attempted = False

    fitz_module = None
    try:
        import fitz as fitz_module  # type: ignore[no-redef]
    except ImportError:
        fitz_module = None

    if fitz_module is not None:
        try:
            with fitz_module.open(stream=data, filetype="pdf") as document:
                backend_attempted = True
                page_count = document.page_count
                pdf_metadata = document.metadata or {}
                metadata.update(
                    {
                        "title": (pdf_metadata.get("title") or "").strip(),
                        "author": (pdf_metadata.get("author") or "").strip(),
                        "published_at": _parse_pdf_date(
                            pdf_metadata.get("creationDate") or ""
                        ),
                        "page_count": page_count,
                        "format": info.label,
                    }
                )
                for index, page in enumerate(document, start=1):
                    text = (page.get_text("text") or "").strip()
                    if text:
                        pages.append(f"## 第 {index} 页\n\n{text}" if page_count > 1 else text)
                extractor = "pymupdf"
        except Exception as exc:
            warnings.append(f"PyMuPDF 解析失败：{exc}")

    if not pages:
        try:
            import pdfplumber  # type: ignore[import-not-found]

            with pdfplumber.open(io.BytesIO(data)) as document:
                backend_attempted = True
                page_count = len(document.pages)
                metadata.setdefault("page_count", page_count)
                metadata.setdefault("format", info.label)
                for index, page in enumerate(document.pages, start=1):
                    text = (page.extract_text() or "").strip()
                    if text:
                        pages.append(f"## 第 {index} 页\n\n{text}" if page_count > 1 else text)
                if pages:
                    extractor = "pdfplumber"
        except ImportError:
            pass
        except Exception as exc:
            warnings.append(f"pdfplumber 解析失败：{exc}")

    pdftotext = shutil.which("pdftotext")
    if not pages and pdftotext:
        with tempfile.TemporaryDirectory(prefix="local-research-pdf-") as temp_dir:
            source = Path(temp_dir) / "input.pdf"
            source.write_bytes(data)
            try:
                backend_attempted = True
                process = subprocess.run(
                    [pdftotext, "-layout", str(source), "-"],
                    text=True,
                    capture_output=True,
                    timeout=max(timeout, 30),
                    check=False,
                )
                if process.returncode == 0 and process.stdout.strip():
                    pages.append(process.stdout.strip())
                    metadata.setdefault("format", info.label)
                    extractor = "pdftotext"
            except subprocess.TimeoutExpired:
                warnings.append("pdftotext 执行超时")

    if not pages and shutil.which("swift"):
        helper = Path(__file__).with_name("pdf_text.swift")
        if helper.exists():
            with tempfile.TemporaryDirectory(prefix="local-research-pdfkit-") as temp_dir:
                source = Path(temp_dir) / "input.pdf"
                source.write_bytes(data)
                try:
                    process = subprocess.run(
                        [shutil.which("swift") or "swift", str(helper), str(source)],
                        text=True,
                        capture_output=True,
                        timeout=max(timeout, 45),
                        check=False,
                    )
                    if process.returncode == 0 and process.stdout.strip():
                        backend_attempted = True
                        payload = json.loads(process.stdout)
                        page_count = int(payload.get("page_count") or 0)
                        page_texts = payload.get("pages") or []
                        for index, page_text in enumerate(page_texts, start=1):
                            text = str(page_text or "").strip()
                            if text:
                                pages.append(
                                    f"## 第 {index} 页\n\n{text}"
                                    if page_count > 1
                                    else text
                                )
                        metadata.update(
                            {
                                key: value
                                for key, value in {
                                    "title": str(payload.get("title") or "").strip(),
                                    "author": str(payload.get("author") or "").strip(),
                                    "published_at": str(
                                        payload.get("published_at") or ""
                                    ).strip(),
                                    "page_count": page_count,
                                    "format": info.label,
                                }.items()
                                if value not in ("", 0)
                            }
                        )
                        if pages:
                            extractor = "macos_pdfkit"
                except (subprocess.TimeoutExpired, json.JSONDecodeError) as exc:
                    warnings.append(f"macOS PDFKit 解析失败：{exc}")

    if not pages:
        if backend_attempted:
            reason = "PDF 未检测到可提取文本层，可能为扫描件；已保留原始文件，需要本地 OCR 才能建立全文索引"
        else:
            reason = "当前环境没有可用的本地 PDF 文本提取器；已保留原始文件"
        result = _raw_only_result(info, filename, reason)
        if backend_attempted:
            result.extractor = "pdf_no_text"
        result.metadata.update(metadata)
        result.warnings.extend(warnings)
        return result

    markdown = _limit_output("\n\n".join(pages), warnings, metadata)
    return ConversionResult(
        markdown=markdown,
        metadata=metadata,
        extractor=extractor or "pdf",
        warnings=warnings,
        textual=True,
        original_extension=info.extension,
    )


def _core_properties(archive: zipfile.ZipFile) -> dict[str, str]:
    output: dict[str, str] = {}
    try:
        root = ET.fromstring(archive.read("docProps/core.xml"))
    except (KeyError, ET.ParseError):
        return output
    mapping = {
        "title": "title",
        "creator": "author",
        "created": "published_at",
        "modified": "modified_at",
    }
    for element in root:
        key = mapping.get(_local_name(element.tag))
        value = (element.text or "").strip()
        if key and value:
            output[key] = value
    return output


def _docx_paragraph_text(paragraph: ET.Element) -> str:
    parts: list[str] = []
    for element in paragraph.iter():
        local = _local_name(element.tag)
        if local == "t" and element.text:
            parts.append(element.text)
        elif local == "tab":
            parts.append("\t")
        elif local in {"br", "cr"}:
            parts.append("\n")
    return "".join(parts).strip()


def _docx_paragraph_style(paragraph: ET.Element) -> tuple[int, bool]:
    level = 0
    is_list = False
    for element in list(paragraph):
        if _local_name(element.tag) != "pPr":
            continue
        for child in list(element):
            local = _local_name(child.tag)
            if local == "pStyle":
                value = ""
                for key, val in child.attrib.items():
                    if _local_name(key) == "val":
                        value = val
                match = re.search(r"(?:heading|标题)\s*([1-6])", value, re.IGNORECASE)
                if match:
                    level = int(match.group(1))
                elif value.lower() in {"title", "标题"}:
                    level = 1
            elif local == "outlineLvl":
                for key, val in child.attrib.items():
                    if _local_name(key) == "val" and val.isdigit():
                        level = min(int(val) + 1, 6)
            elif local == "numPr":
                is_list = True
    return level, is_list


def _extract_docx(data: bytes, info: FormatInfo, filename: str) -> ConversionResult:
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        return _raw_only_result(info, filename, f"Word 文件结构损坏：{exc}")

    with archive:
        metadata = _core_properties(archive)
        metadata["format"] = info.label
        try:
            root = ET.fromstring(archive.read("word/document.xml"))
        except (KeyError, ET.ParseError) as exc:
            return _raw_only_result(info, filename, f"无法读取 Word 正文：{exc}")

    body = next((node for node in root if _local_name(node.tag) == "body"), root)
    blocks: list[str] = []

    for child in list(body):
        local = _local_name(child.tag)
        if local == "p":
            text = _docx_paragraph_text(child)
            if not text:
                continue
            level, is_list = _docx_paragraph_style(child)
            if level:
                blocks.append(f"{'#' * level} {text}")
            elif is_list:
                blocks.append(f"- {text}")
            else:
                blocks.append(text)
        elif local == "tbl":
            rows: list[list[str]] = []
            for row in _children_by_name(child, "tr"):
                cells: list[str] = []
                for cell in _children_by_name(row, "tc"):
                    paragraphs = [
                        _docx_paragraph_text(p)
                        for p in cell.iter()
                        if _local_name(p.tag) == "p"
                    ]
                    cells.append("<br>".join(part for part in paragraphs if part))
                if cells:
                    rows.append(cells)
            table = _markdown_table(rows)
            if table:
                blocks.append(table)

    markdown = "\n\n".join(blocks)
    warnings: list[str] = []
    if not markdown.strip():
        result = _raw_only_result(info, filename, "Word 文档中没有找到正文文本；已保留原始文件")
        result.metadata.update(metadata)
        return result
    markdown = _limit_output(markdown, warnings, metadata)
    return ConversionResult(
        markdown=markdown,
        metadata=metadata,
        extractor="builtin_docx",
        warnings=warnings,
        textual=True,
        original_extension=info.extension,
    )


def _column_index(cell_reference: str) -> int:
    letters = ""
    for char in cell_reference:
        if char.isalpha():
            letters += char.upper()
        else:
            break
    if not letters:
        return 0
    index = 0
    for char in letters:
        index = index * 26 + (ord(char) - ord("A") + 1)
    return index - 1


def _xlsx_shared_strings(archive: zipfile.ZipFile) -> list[str]:
    try:
        root = ET.fromstring(archive.read("xl/sharedStrings.xml"))
    except (KeyError, ET.ParseError):
        return []
    strings: list[str] = []
    for item in root:
        if _local_name(item.tag) != "si":
            continue
        strings.append("".join(node.text or "" for node in item.iter() if _local_name(node.tag) == "t"))
    return strings


def _xlsx_sheet_targets(archive: zipfile.ZipFile) -> list[tuple[str, str]]:
    try:
        workbook = ET.fromstring(archive.read("xl/workbook.xml"))
        relationships = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
    except (KeyError, ET.ParseError):
        return []

    rel_map: dict[str, str] = {}
    for rel in relationships:
        if _local_name(rel.tag) != "Relationship":
            continue
        rel_id = next((value for key, value in rel.attrib.items() if _local_name(key) == "Id"), "")
        target = next((value for key, value in rel.attrib.items() if _local_name(key) == "Target"), "")
        if rel_id and target:
            rel_map[rel_id] = target

    output: list[tuple[str, str]] = []
    for sheet in workbook.iter():
        if _local_name(sheet.tag) != "sheet":
            continue
        name = next((value for key, value in sheet.attrib.items() if _local_name(key) == "name"), "")
        rel_id = _relationship_id(sheet.attrib)
        target = rel_map.get(rel_id, "")
        if not target:
            continue
        if target.startswith("/"):
            path = target.lstrip("/")
        else:
            path = posixpath.normpath(posixpath.join("xl", target))
        output.append((name or path, path))
    return output


def _extract_xlsx(data: bytes, info: FormatInfo, filename: str) -> ConversionResult:
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        return _raw_only_result(info, filename, f"Excel 文件结构损坏：{exc}")

    warnings: list[str] = []
    with archive:
        metadata = _core_properties(archive)
        metadata["format"] = info.label
        shared_strings = _xlsx_shared_strings(archive)
        sheets = _xlsx_sheet_targets(archive)
        blocks: list[str] = []
        sheet_names: list[str] = []
        truncated = False

        for sheet_name, sheet_path in sheets:
            try:
                root = ET.fromstring(archive.read(sheet_path))
            except (KeyError, ET.ParseError):
                continue
            rows: list[list[str]] = []
            for row in root.iter():
                if _local_name(row.tag) != "row":
                    continue
                if len(rows) >= MAX_TABLE_ROWS:
                    truncated = True
                    break
                values: dict[int, str] = {}
                for cell in list(row):
                    if _local_name(cell.tag) != "c":
                        continue
                    reference = cell.attrib.get("r", "")
                    column = _column_index(reference)
                    if column >= MAX_TABLE_COLS:
                        truncated = True
                        continue
                    cell_type = cell.attrib.get("t", "")
                    value = ""
                    for child in list(cell):
                        local = _local_name(child.tag)
                        if local == "v":
                            value = child.text or ""
                        elif local == "is":
                            value = "".join(
                                node.text or ""
                                for node in child.iter()
                                if _local_name(node.tag) == "t"
                            )
                        elif local == "f" and not value:
                            value = f"={child.text or ''}"
                    if cell_type == "s" and value.isdigit():
                        index = int(value)
                        value = shared_strings[index] if index < len(shared_strings) else value
                    if cell_type == "b":
                        value = "TRUE" if value == "1" else "FALSE"
                    values[column] = value.strip()
                if values:
                    width = min(max(values) + 1, MAX_TABLE_COLS)
                    rows.append([values.get(index, "") for index in range(width)])
            if rows:
                sheet_names.append(sheet_name)
                table = _markdown_table(rows)
                blocks.append(f"## {sheet_name}\n\n{table}")

        metadata["sheets"] = sheet_names
        if truncated:
            warnings.append(
                f"表格超过 {MAX_TABLE_ROWS} 行或 {MAX_TABLE_COLS} 列，笔记只保留预览；完整数据在原始文件中"
            )

    markdown = "\n\n".join(blocks)
    if not markdown.strip():
        result = _raw_only_result(info, filename, "Excel 表格中没有找到可显示的数据；已保留原始文件")
        result.metadata.update(metadata)
        return result
    markdown = _limit_output(markdown, warnings, metadata)
    return ConversionResult(
        markdown=markdown,
        metadata=metadata,
        extractor="builtin_xlsx",
        warnings=warnings,
        textual=True,
        original_extension=info.extension,
    )


def _pptx_slide_paths(archive: zipfile.ZipFile) -> list[str]:
    try:
        presentation = ET.fromstring(archive.read("ppt/presentation.xml"))
        relationships = ET.fromstring(
            archive.read("ppt/_rels/presentation.xml.rels")
        )
    except (KeyError, ET.ParseError):
        return sorted(
            (
                name
                for name in archive.namelist()
                if re.fullmatch(r"ppt/slides/slide\d+\.xml", name)
            ),
            key=lambda name: int(re.search(r"(\d+)\.xml$", name).group(1)),
        )

    rel_map: dict[str, str] = {}
    for rel in relationships:
        if _local_name(rel.tag) != "Relationship":
            continue
        rel_id = next((value for key, value in rel.attrib.items() if _local_name(key) == "Id"), "")
        target = next((value for key, value in rel.attrib.items() if _local_name(key) == "Target"), "")
        if rel_id and target:
            rel_map[rel_id] = target

    slides: list[str] = []
    for slide in presentation.iter():
        if _local_name(slide.tag) != "sldId":
            continue
        rel_id = _relationship_id(slide.attrib)
        target = rel_map.get(rel_id, "")
        if target:
            slides.append(posixpath.normpath(posixpath.join("ppt", target)))
    return slides


def _extract_pptx(data: bytes, info: FormatInfo, filename: str) -> ConversionResult:
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        return _raw_only_result(info, filename, f"PowerPoint 文件结构损坏：{exc}")

    warnings: list[str] = []
    with archive:
        metadata = _core_properties(archive)
        metadata["format"] = info.label
        slide_paths = _pptx_slide_paths(archive)
        blocks: list[str] = []

        for index, slide_path in enumerate(slide_paths, start=1):
            try:
                root = ET.fromstring(archive.read(slide_path))
            except (KeyError, ET.ParseError):
                continue
            paragraphs: list[str] = []
            for paragraph in root.iter():
                if _local_name(paragraph.tag) != "p":
                    continue
                text = "".join(
                    node.text or ""
                    for node in paragraph.iter()
                    if _local_name(node.tag) == "t"
                ).strip()
                if text:
                    paragraphs.append(text)
            if paragraphs:
                blocks.append(f"## 幻灯片 {index}\n\n" + "\n\n".join(paragraphs))

        metadata["slide_count"] = len(slide_paths)

    markdown = "\n\n".join(blocks)
    if not markdown.strip():
        result = _raw_only_result(info, filename, "PowerPoint 中没有找到文本内容；已保留原始文件")
        result.metadata.update(metadata)
        return result
    markdown = _limit_output(markdown, warnings, metadata)
    return ConversionResult(
        markdown=markdown,
        metadata=metadata,
        extractor="builtin_pptx",
        warnings=warnings,
        textual=True,
        original_extension=info.extension,
    )


def _extract_odf(data: bytes, info: FormatInfo, filename: str) -> ConversionResult:
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
        content = ET.fromstring(archive.read("content.xml"))
    except (zipfile.BadZipFile, KeyError, ET.ParseError) as exc:
        return _raw_only_result(info, filename, f"无法读取 ODF 内容：{exc}")

    warnings: list[str] = []
    metadata: dict[str, Any] = {"format": info.label}
    with archive:
        metadata.update(_core_properties(archive))

    if info.kind == "ods":
        metadata["title"] = Path(filename).stem
        blocks = []
        for table in content.iter():
            if _local_name(table.tag) != "table":
                continue
            rows: list[list[str]] = []
            for row in _children_by_name(table, "table-row"):
                cells: list[str] = []
                for cell in _children_by_name(row, "table-cell"):
                    cells.append(
                        " ".join(
                            (node.text or "").strip()
                            for node in cell.iter()
                            if _local_name(node.tag) == "p" and (node.text or "").strip()
                        )
                    )
                if cells:
                    rows.append(cells)
                if len(rows) >= MAX_TABLE_ROWS:
                    warnings.append("ODS 表格较大，笔记只保留前 300 行；完整数据在原始文件中")
                    break
            table_md = _markdown_table(rows)
            if table_md:
                blocks.append(table_md)
        markdown = "\n\n".join(blocks)
    else:
        paragraphs: list[str] = []
        for node in content.iter():
            local = _local_name(node.tag)
            if local not in {"p", "h"}:
                continue
            text = "".join(node.itertext()).strip()
            if not text:
                continue
            if local == "h":
                level = next(
                    (
                        value
                        for key, value in node.attrib.items()
                        if _local_name(key) == "outline-level" and value.isdigit()
                    ),
                    "1",
                )
                paragraphs.append(f"{'#' * min(int(level), 6)} {text}")
            else:
                paragraphs.append(text)
        markdown = "\n\n".join(paragraphs)

    if not markdown.strip():
        result = _raw_only_result(info, filename, "ODF 文件中没有找到正文；已保留原始文件")
        result.metadata.update(metadata)
        return result
    markdown = _limit_output(markdown, warnings, metadata)
    return ConversionResult(
        markdown=markdown,
        metadata=metadata,
        extractor=f"builtin_{info.kind}",
        warnings=warnings,
        textual=True,
        original_extension=info.extension,
    )


def _office_convert(
    data: bytes,
    source_extension: str,
    target_extension: str,
    timeout: int,
) -> Optional[bytes]:
    executable = shutil.which("soffice") or shutil.which("libreoffice")
    if not executable:
        return None
    with tempfile.TemporaryDirectory(prefix="local-research-office-") as temp_dir:
        temp = Path(temp_dir)
        source = temp / f"input{source_extension}"
        output_dir = temp / "output"
        output_dir.mkdir()
        profile_dir = temp / "profile"
        profile_dir.mkdir()
        source.write_bytes(data)
        try:
            process = subprocess.run(
                [
                    executable,
                    f"-env:UserInstallation={profile_dir.as_uri()}",
                    "--headless",
                    "--norestore",
                    "--nolockcheck",
                    "--convert-to",
                    target_extension.lstrip("."),
                    "--outdir",
                    str(output_dir),
                    str(source),
                ],
                text=True,
                capture_output=True,
                timeout=max(timeout, 30),
                check=False,
            )
        except subprocess.TimeoutExpired:
            return None
        if process.returncode != 0:
            return None
        outputs = list(output_dir.glob(f"*.{target_extension.lstrip('.')}"))
        if not outputs:
            return None
        return outputs[0].read_bytes()


def _extract_rtf(data: bytes, info: FormatInfo, filename: str, timeout: int) -> ConversionResult:
    textutil = shutil.which("textutil")
    if textutil:
        with tempfile.TemporaryDirectory(prefix="local-research-rtf-") as temp_dir:
            source = Path(temp_dir) / "input.rtf"
            source.write_bytes(data)
            try:
                process = subprocess.run(
                    [textutil, "-convert", "txt", "-stdout", str(source)],
                    text=True,
                    capture_output=True,
                    timeout=max(timeout, 20),
                    check=False,
                )
                if process.returncode == 0 and process.stdout.strip():
                    return ConversionResult(
                        markdown=process.stdout.strip() + "\n",
                        metadata={"format": info.label},
                        extractor="textutil",
                        textual=True,
                        original_extension=info.extension,
                    )
            except subprocess.TimeoutExpired:
                pass

    converted = _office_convert(data, info.extension, ".docx", timeout)
    if converted:
        result = _extract_docx(converted, info, filename)
        result.extractor = "libreoffice_rtf"
        return result

    raw_text = decode_bytes(data, None)
    text = re.sub(r"\\par[d]?\b", "\n", raw_text)
    text = re.sub(r"\\[a-zA-Z]+-?\d* ?", "", text)
    text = text.replace("{", "").replace("}", "")
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if text:
        return ConversionResult(
            markdown=text + "\n",
            metadata={"format": info.label},
            extractor="basic_rtf",
            warnings=["使用基础 RTF 清理器，复杂排版可能丢失"],
            textual=True,
            original_extension=info.extension,
        )
    return _raw_only_result(info, filename, "没有可用的本地 RTF 转换器；已保留原始文件")


def _extract_legacy_office(
    data: bytes,
    info: FormatInfo,
    filename: str,
    timeout: int,
) -> ConversionResult:
    targets = {
        "legacy_doc": (".docx", _extract_docx),
        "legacy_xls": (".xlsx", _extract_xlsx),
        "legacy_ppt": (".pptx", _extract_pptx),
    }
    if info.kind in targets:
        target_extension, extractor = targets[info.kind]
        converted = _office_convert(data, info.extension, target_extension, timeout)
        if converted:
            result = extractor(
                converted,
                FormatInfo(target_extension, info.mime_type, info.label, info.kind),
                filename,
            )
            result.extractor = f"libreoffice_{result.extractor}"
            result.original_extension = info.extension
            return result

    if info.kind == "legacy_doc":
        textutil = shutil.which("textutil")
        if textutil:
            with tempfile.TemporaryDirectory(prefix="local-research-doc-") as temp_dir:
                source = Path(temp_dir) / "input.doc"
                source.write_bytes(data)
                try:
                    process = subprocess.run(
                        [textutil, "-convert", "txt", "-stdout", str(source)],
                        text=True,
                        capture_output=True,
                        timeout=max(timeout, 20),
                        check=False,
                    )
                    if process.returncode == 0 and process.stdout.strip():
                        return ConversionResult(
                            markdown=process.stdout.strip() + "\n",
                            metadata={"format": info.label},
                            extractor="textutil_doc",
                            textual=True,
                            original_extension=info.extension,
                        )
                except subprocess.TimeoutExpired:
                    pass

    return _raw_only_result(
        info,
        filename,
        "当前环境没有可用的旧版 Office 转换器；已保留原始文件",
    )


def _extract_csv(
    data: bytes,
    info: FormatInfo,
    filename: str,
    charset: Optional[str],
) -> ConversionResult:
    text = decode_bytes(data, charset)
    delimiter = "\t" if info.kind == "tsv" else ","
    rows: list[list[str]] = []
    truncated = False
    try:
        reader = csv.reader(io.StringIO(text), delimiter=delimiter)
        for index, row in enumerate(reader):
            if index >= MAX_TABLE_ROWS:
                truncated = True
                break
            rows.append(row[:MAX_TABLE_COLS])
            if len(row) > MAX_TABLE_COLS:
                truncated = True
    except csv.Error as exc:
        return _raw_only_result(info, filename, f"CSV 解析失败：{exc}")

    markdown = _markdown_table(rows)
    warnings = []
    if truncated:
        warnings.append(
            f"表格超过 {MAX_TABLE_ROWS} 行或 {MAX_TABLE_COLS} 列，仅生成预览；完整数据在原始文件中"
        )
    if not markdown:
        return _raw_only_result(info, filename, "表格为空；已保留原始文件")
    return ConversionResult(
        markdown=markdown,
        metadata={"title": Path(filename).stem, "format": info.label, "row_count": len(rows)},
        extractor="builtin_csv",
        warnings=warnings,
        textual=True,
        original_extension=info.extension,
    )


def _extract_json_like(
    data: bytes,
    info: FormatInfo,
    filename: str,
    charset: Optional[str],
) -> ConversionResult:
    text = decode_bytes(data, charset)
    warnings: list[str] = []
    metadata: dict[str, Any] = {"title": Path(filename).stem, "format": info.label}
    if info.kind in {"json", "jsonl"}:
        try:
            if info.kind == "jsonl":
                items = [json.loads(line) for line in text.splitlines() if line.strip()]
                formatted = json.dumps(items, ensure_ascii=False, indent=2)
            else:
                formatted = json.dumps(json.loads(text), ensure_ascii=False, indent=2)
            markdown = _fenced(formatted, "json")
        except json.JSONDecodeError:
            warnings.append("JSON 解析失败，已按纯文本保存")
            markdown = _fenced(text, "text")
    elif info.kind == "xml":
        markdown = _fenced(text, "xml")
    elif info.kind in {"yaml", "toml", "sql"}:
        markdown = _fenced(text, info.kind)
    else:
        markdown = text
    markdown = _limit_output(markdown, warnings, metadata)
    return ConversionResult(
        markdown=markdown,
        metadata=metadata,
        extractor=f"builtin_{info.kind}",
        warnings=warnings,
        textual=bool(text.strip()),
        original_extension=info.extension,
    )


class _SimpleHtmlMarkdown(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[str] = []
        self.buffer: list[str] = []
        self.skip_depth = 0
        self.current_heading = 0

    def flush(self) -> None:
        text = re.sub(r"\s+", " ", "".join(self.buffer)).strip()
        self.buffer.clear()
        if not text:
            return
        if self.current_heading:
            self.blocks.append(f"{'#' * self.current_heading} {text}")
            self.current_heading = 0
        else:
            self.blocks.append(text)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        tag = tag.lower()
        if tag in {"script", "style", "noscript"}:
            self.skip_depth += 1
            return
        if self.skip_depth:
            return
        if tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            self.flush()
            self.current_heading = int(tag[1])
        elif tag in {"p", "div", "section", "article", "li", "br", "tr"}:
            self.flush()
            if tag == "li":
                self.buffer.append("- ")
        elif tag == "img":
            alt = next((value or "" for key, value in attrs if key.lower() == "alt"), "")
            if alt:
                self.buffer.append(f" {alt} ")

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in {"script", "style", "noscript"}:
            self.skip_depth = max(0, self.skip_depth - 1)
            return
        if self.skip_depth:
            return
        if tag in {
            "h1",
            "h2",
            "h3",
            "h4",
            "h5",
            "h6",
            "p",
            "div",
            "section",
            "article",
            "li",
            "tr",
        }:
            self.flush()

    def handle_data(self, data: str) -> None:
        if not self.skip_depth:
            self.buffer.append(data)


def _html_fragment_to_markdown(raw: str) -> str:
    parser = _SimpleHtmlMarkdown()
    parser.feed(raw)
    parser.close()
    parser.flush()
    return "\n\n".join(block for block in parser.blocks if block.strip())


def _extract_epub(data: bytes, info: FormatInfo, filename: str) -> ConversionResult:
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        return _raw_only_result(info, filename, f"EPUB 文件结构损坏：{exc}")

    with archive:
        try:
            container = ET.fromstring(archive.read("META-INF/container.xml"))
        except (KeyError, ET.ParseError) as exc:
            return _raw_only_result(info, filename, f"无法定位 EPUB 内容：{exc}")
        rootfile = next(
            (
                element
                for element in container.iter()
                if _local_name(element.tag) == "rootfile"
            ),
            None,
        )
        opf_path = ""
        if rootfile is not None:
            opf_path = next(
                (
                    value
                    for key, value in rootfile.attrib.items()
                    if _local_name(key) == "full-path"
                ),
                "",
            )
        if not opf_path:
            return _raw_only_result(info, filename, "EPUB 缺少 OPF 入口；已保留原始文件")
        try:
            opf = ET.fromstring(archive.read(opf_path))
        except (KeyError, ET.ParseError) as exc:
            return _raw_only_result(info, filename, f"无法读取 EPUB OPF：{exc}")

        manifest: dict[str, str] = {}
        metadata: dict[str, Any] = {"format": info.label}
        for element in opf.iter():
            local = _local_name(element.tag)
            if local == "item":
                item_id = element.attrib.get("id", "")
                href = element.attrib.get("href", "")
                if item_id and href:
                    manifest[item_id] = urllib.parse.unquote(href)
            elif local == "title" and not metadata.get("title") and element.text:
                metadata["title"] = element.text.strip()
            elif local == "creator" and not metadata.get("author") and element.text:
                metadata["author"] = element.text.strip()

        spine_ids = [
            element.attrib.get("idref", "")
            for element in opf.iter()
            if _local_name(element.tag) == "itemref"
        ]
        opf_dir = posixpath.dirname(opf_path)
        chapters: list[str] = []
        for item_id in spine_ids:
            href = manifest.get(item_id)
            if not href:
                continue
            chapter_path = posixpath.normpath(posixpath.join(opf_dir, href))
            try:
                raw = archive.read(chapter_path).decode("utf-8", errors="replace")
            except KeyError:
                continue
            chapter = _html_fragment_to_markdown(raw)
            if chapter:
                chapters.append(chapter)

    if not chapters:
        result = _raw_only_result(info, filename, "EPUB 中没有找到可读章节；已保留原始文件")
        result.metadata.update(metadata)
        return result
    warnings: list[str] = []
    markdown = _limit_output("\n\n".join(chapters), warnings, metadata)
    return ConversionResult(
        markdown=markdown,
        metadata=metadata,
        extractor="builtin_epub",
        warnings=warnings,
        textual=True,
        original_extension=info.extension,
    )


def _extract_ofd(data: bytes, info: FormatInfo, filename: str) -> ConversionResult:
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        return _raw_only_result(info, filename, f"OFD 文件结构损坏：{exc}")

    texts: list[str] = []
    fallback_texts: list[str] = []
    with archive:
        names = sorted(name for name in archive.namelist() if name.lower().endswith(".xml"))
        for name in names:
            try:
                root = ET.fromstring(archive.read(name))
            except ET.ParseError:
                continue
            for element in root.iter():
                local = _local_name(element.tag).lower()
                value = "".join(element.itertext()).strip()
                if local == "textcode" and value:
                    texts.append(value)
                elif local == "text" and value:
                    fallback_texts.append(value)

    if not texts:
        texts = fallback_texts

    if not texts:
        return _raw_only_result(
            info,
            filename,
            "OFD 中没有提取到文本对象；已保留原始文件",
        )
    warnings: list[str] = []
    metadata: dict[str, Any] = {
        "title": Path(filename).stem,
        "format": info.label,
    }
    markdown = _limit_output("\n\n".join(texts), warnings, metadata)
    return ConversionResult(
        markdown=markdown,
        metadata=metadata,
        extractor="builtin_ofd",
        warnings=warnings,
        textual=True,
        original_extension=info.extension,
    )


def extract_document(
    data: bytes,
    info: FormatInfo,
    filename: str,
    timeout: int = 30,
    charset: Optional[str] = None,
) -> ConversionResult:
    if info.kind == "pdf":
        return _extract_pdf(data, info, filename, timeout)
    if info.kind == "docx":
        return _extract_docx(data, info, filename)
    if info.kind == "xlsx":
        return _extract_xlsx(data, info, filename)
    if info.kind == "pptx":
        return _extract_pptx(data, info, filename)
    if info.kind in {"odt", "ods", "odp"}:
        return _extract_odf(data, info, filename)
    if info.kind in {"legacy_doc", "legacy_xls", "legacy_ppt"}:
        return _extract_legacy_office(data, info, filename, timeout)
    if info.kind == "rtf":
        return _extract_rtf(data, info, filename, timeout)
    if info.kind in {"csv", "tsv"}:
        return _extract_csv(data, info, filename, charset)
    if info.kind in {"json", "jsonl", "xml", "yaml", "toml", "sql", "text", "markdown"}:
        return _extract_json_like(data, info, filename, charset)
    if info.kind == "epub":
        return _extract_epub(data, info, filename)
    if info.kind == "ofd":
        return _extract_ofd(data, info, filename)
    if info.kind == "image":
        return _raw_only_result(
            info,
            filename,
            "图片已直接下载；当前版本不自动做图片 OCR",
        )
    if info.kind == "zip":
        return _raw_only_result(
            info,
            filename,
            "压缩包已直接下载；请解压后分别采集其中的文档",
        )
    return _raw_only_result(
        info,
        filename,
        f"当前版本不自动提取 {info.label} 内容；已直接保存原始文件",
    )


def format_capabilities() -> dict[str, Any]:
    try:
        import fitz  # noqa: F401

        pdf_engine = "PyMuPDF"
    except ImportError:
        try:
            import pdfplumber  # noqa: F401

            pdf_engine = "pdfplumber"
        except ImportError:
            pdf_engine = ""

    if not pdf_engine and shutil.which("pdftotext"):
        pdf_engine = "pdftotext"
    if not pdf_engine and shutil.which("swift"):
        helper = Path(__file__).with_name("pdf_text.swift")
        if helper.exists():
            pdf_engine = "macOS PDFKit"

    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    textutil = shutil.which("textutil")
    return {
        "pdf": {
            "extract": bool(pdf_engine),
            "engine": pdf_engine or "未检测到本地 PDF 文本提取器",
        },
        "office_openxml": {
            "extract": True,
            "formats": [
                ".docx",
                ".docm",
                ".xlsx",
                ".xlsm",
                ".pptx",
                ".pptm",
                ".odt",
                ".ods",
                ".odp",
            ],
            "engine": "内置解析器",
        },
        "legacy_office": {
            "extract": bool(soffice or textutil),
            "formats": [".doc", ".xls", ".ppt", ".rtf"],
            "engine": (
                "LibreOffice"
                if soffice
                else "macOS textutil"
                if textutil
                else "未安装；将直接下载原始文件"
            ),
        },
        "ebooks_and_chinese_docs": {
            "extract": True,
            "formats": [".epub", ".ofd"],
            "engine": "内置解析器",
        },
        "structured_text": {
            "extract": True,
            "formats": [
                ".csv",
                ".tsv",
                ".json",
                ".jsonl",
                ".xml",
                ".yaml",
                ".yml",
                ".toml",
                ".sql",
                ".txt",
                ".md",
            ],
            "engine": "内置解析器",
        },
        "direct_download_fallback": {
            "enabled": True,
            "formats": "所有未支持自动文本提取的格式",
            "behavior": "保存 original.<扩展名> 并返回 partial",
        },
    }
