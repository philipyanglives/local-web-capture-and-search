#!/usr/bin/env python3
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import html
import importlib.metadata
import json
import mimetypes
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Iterable, Optional, Union

from document_converters import (
    ConversionResult,
    FormatInfo,
    detect_format,
    extract_document,
    format_capabilities,
)

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore[assignment]


VERSION = "0.2.0"
MAX_RESPONSE_BYTES = 100_000_000
MAX_HTML_BYTES = 15_000_000
MAX_IMAGE_BYTES = 8_000_000
DEFAULT_MAX_IMAGES = 20
USER_AGENT = "LocalWebCaptureAndSearch/0.2 (+local archive; no cloud fallback)"
MARKDOWN_ACCEPT = (
    "text/markdown, text/html;q=0.8, application/xhtml+xml;q=0.8, "
    "application/pdf, application/octet-stream;q=0.7, */*;q=0.5"
)

TRACKING_PARAMS = {
    "fbclid",
    "gclid",
    "mc_cid",
    "mc_eid",
    "ref",
    "ref_src",
    "source",
}

VOID_TAGS = {
    "area",
    "base",
    "br",
    "col",
    "embed",
    "hr",
    "img",
    "input",
    "link",
    "meta",
    "param",
    "source",
    "track",
    "wbr",
}

SKIP_TAGS = {
    "script",
    "style",
    "noscript",
    "template",
    "svg",
    "canvas",
    "iframe",
    "form",
    "button",
    "select",
    "nav",
    "footer",
    "aside",
}

BLOCK_TAGS = {
    "article",
    "body",
    "dd",
    "div",
    "dl",
    "dt",
    "figcaption",
    "figure",
    "footer",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "header",
    "main",
    "ol",
    "p",
    "pre",
    "section",
    "table",
    "ul",
    "blockquote",
    "hr",
}

NOISE_ID_CLASS_RE = re.compile(
    r"(?:^|[\s_-])(?:advert|advertisement|breadcrumb|comment|comments|cookie|footer|"
    r"modal|navbar|nav|newsletter|popup|qr[_-]?code|recommend|related|share|sidebar|"
    r"site-header|social|sponsor|subscribe|toolbar)(?:$|[\s_-])",
    re.IGNORECASE,
)

POSITIVE_ID_CLASS_RE = re.compile(
    r"(?:^|[\s_-])(?:article|content|entry|main|markdown|post|rich[_-]?media|story|"
    r"text|js_content)(?:$|[\s_-])",
    re.IGNORECASE,
)

CHALLENGE_RE = re.compile(
    r"(?:enable javascript|javascript is required|access denied|verify you are human|"
    r"captcha|checking your browser|请开启\s*javascript|人机验证|验证码|访问受限)",
    re.IGNORECASE,
)

WECHAT_NOISE_LINES = {
    "预览时标签不可点",
    "继续滑动看下一个",
    "微信扫一扫关注该公众号",
    "轻触阅读原文",
    "阅读原文",
    "微信扫一扫",
}


class LocalResearchError(Exception):
    pass


class FetchError(LocalResearchError):
    pass


class AdapterError(LocalResearchError):
    pass


@dataclass
class FetchResult:
    final_url: str
    status: int
    content_type: str
    charset: Optional[str]
    body: bytes
    headers: dict[str, str]


@dataclass
class DomNode:
    tag: str
    attrs: dict[str, str] = field(default_factory=dict)
    children: list[Union["DomNode", str]] = field(default_factory=list)
    parent: Optional["DomNode"] = None


class DomBuilder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = DomNode("#document")
        self.stack: list[DomNode] = [self.root]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        tag = tag.lower()
        node = DomNode(
            tag,
            {key.lower(): value or "" for key, value in attrs},
            parent=self.stack[-1],
        )
        self.stack[-1].children.append(node)
        if tag not in VOID_TAGS:
            self.stack.append(node)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                return

    def handle_data(self, data: str) -> None:
        if not data:
            return
        parent_tags = {node.tag for node in self.stack}
        if parent_tags & {"script", "style", "noscript", "template"}:
            return
        self.stack[-1].children.append(data)


def eprint(*args: object) -> None:
    print(*args, file=sys.stderr)


def default_root() -> Path:
    value = os.environ.get("LOCAL_RESEARCH_HOME")
    if value:
        return Path(value).expanduser()
    return Path.home() / "Research"


def now_times() -> tuple[str, str]:
    tz_name = os.environ.get("LOCAL_RESEARCH_TZ", "Asia/Shanghai")
    tzinfo: Optional[dt.tzinfo]
    if ZoneInfo is not None:
        try:
            tzinfo = ZoneInfo(tz_name)
        except Exception:
            tzinfo = None
    else:
        tzinfo = None
    now_utc = dt.datetime.now(dt.timezone.utc)
    local = now_utc.astimezone(tzinfo) if tzinfo else now_utc.astimezone()
    return (
        now_utc.isoformat(timespec="seconds").replace("+00:00", "Z"),
        local.isoformat(timespec="seconds"),
    )


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(value: str) -> str:
    return sha256_bytes(value.encode("utf-8"))


def normalize_url(value: str) -> str:
    raw = value.strip()
    if not raw:
        raise LocalResearchError("URL 为空")
    if not re.match(r"^https?://", raw, re.IGNORECASE):
        raw = "https://" + raw
    parsed = urllib.parse.urlsplit(raw)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raise LocalResearchError(f"不支持的 URL：{value}")
    if parsed.username or parsed.password:
        raise LocalResearchError("不支持包含内嵌凭据的 URL")

    scheme = parsed.scheme.lower()
    hostname = parsed.hostname.lower()
    try:
        port = parsed.port
    except ValueError as exc:
        raise LocalResearchError(f"URL 端口无效：{value}") from exc
    netloc = hostname
    if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        netloc = f"{hostname}:{port}"

    path = parsed.path or "/"
    query_pairs = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
    filtered = [
        (key, val)
        for key, val in query_pairs
        if key.lower() not in TRACKING_PARAMS
        and not key.lower().startswith("utm_")
        and key.lower() not in {"spm", "from", "share_token"}
    ]
    query = urllib.parse.urlencode(filtered, doseq=True)
    return urllib.parse.urlunsplit((scheme, netloc, path, query, ""))


def source_id_from_url(url: str) -> str:
    return sha256_text(url)[:12]


def decode_text(data: bytes, charset: Optional[str]) -> str:
    candidates: list[str] = []
    if charset:
        candidates.append(charset)
    head = data[:4096].decode("ascii", errors="ignore")
    match = re.search(r"charset\s*=\s*[\"']?\s*([A-Za-z0-9._-]+)", head, re.IGNORECASE)
    if match:
        candidates.append(match.group(1))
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


def fetch_url(url: str, timeout: int) -> FetchResult:
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": MARKDOWN_ACCEPT,
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Cache-Control": "no-cache",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            length = response.headers.get("Content-Length")
            if length and int(length) > MAX_RESPONSE_BYTES:
                raise FetchError(f"响应超过 {MAX_RESPONSE_BYTES} 字节上限")
            body = response.read(MAX_RESPONSE_BYTES + 1)
            if len(body) > MAX_RESPONSE_BYTES:
                raise FetchError(f"响应超过 {MAX_RESPONSE_BYTES} 字节上限")
            headers = {key.lower(): value for key, value in response.headers.items()}
            content_type = headers.get("content-type", "").split(";", 1)[0].strip().lower()
            charset = response.headers.get_content_charset()
            if content_type in {"text/html", "application/xhtml+xml"} and len(body) > MAX_HTML_BYTES:
                raise FetchError(f"HTML 响应超过 {MAX_HTML_BYTES} 字节上限")
            return FetchResult(
                final_url=response.geturl(),
                status=response.status,
                content_type=content_type,
                charset=charset,
                body=body,
                headers=headers,
            )
    except urllib.error.HTTPError as exc:
        raise FetchError(f"HTTP {exc.code}: {exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise FetchError(f"网络错误：{exc.reason}") from exc
    except TimeoutError as exc:
        raise FetchError(f"请求在 {timeout} 秒后超时") from exc


def is_markdown_like(text: str) -> bool:
    stripped = text.strip()
    if len(stripped) < 80:
        return False
    signals = [
        bool(re.search(r"(?m)^#{1,6}\s+\S", stripped)),
        bool(re.search(r"(?m)^\s*(?:[-*+]|\d+\.)\s+\S", stripped)),
        bool(re.search(r"\[[^\]]+\]\([^)]+\)", stripped)),
        bool(re.search(r"(?m)^>\s+\S", stripped)),
        "```" in stripped,
    ]
    return sum(signals) >= 2


def iter_nodes(node: DomNode) -> Iterable[DomNode]:
    yield node
    for child in node.children:
        if isinstance(child, DomNode):
            yield from iter_nodes(child)


def node_text(node: DomNode) -> str:
    parts: list[str] = []

    def walk(current: DomNode) -> None:
        if current.tag in SKIP_TAGS:
            return
        for child in current.children:
            if isinstance(child, str):
                parts.append(child)
            else:
                walk(child)

    walk(node)
    return re.sub(r"\s+", " ", "".join(parts)).strip()


def node_identity(node: DomNode) -> str:
    return " ".join(
        value
        for value in (
            node.attrs.get("id", ""),
            node.attrs.get("class", ""),
            node.attrs.get("role", ""),
        )
        if value
    ).lower()


def parse_html_document(raw_html: str) -> tuple[DomNode, dict[str, Any]]:
    builder = DomBuilder()
    builder.feed(raw_html)
    builder.close()
    root = builder.root
    metadata = extract_metadata(root, raw_html)
    return root, metadata


def first_node(root: DomNode, tag: str) -> Optional[DomNode]:
    for node in iter_nodes(root):
        if node.tag == tag:
            return node
    return None


def extract_metadata(root: DomNode, raw_html: str) -> dict[str, Any]:
    meta: dict[str, str] = {}
    canonical = ""
    language = ""
    title_tag = ""

    for node in iter_nodes(root):
        if node.tag == "html":
            language = node.attrs.get("lang", "") or node.attrs.get("xml:lang", "")
        elif node.tag == "title":
            title_tag = node_text(node)
        elif node.tag == "meta":
            key = (
                node.attrs.get("property")
                or node.attrs.get("name")
                or node.attrs.get("itemprop")
                or ""
            ).strip().lower()
            content = node.attrs.get("content", "").strip()
            if key and content and key not in meta:
                meta[key] = content
        elif node.tag == "link" and "canonical" in node.attrs.get("rel", "").lower():
            canonical = node.attrs.get("href", "").strip()

    json_ld: dict[str, Any] = {}
    for match in re.finditer(
        r"<script[^>]+type\s*=\s*[\"']application/ld\+json[\"'][^>]*>(.*?)</script>",
        raw_html,
        re.IGNORECASE | re.DOTALL,
    ):
        candidate = html.unescape(match.group(1)).strip()
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        fill_json_ld_fields(parsed, json_ld)

    title = (
        meta.get("og:title")
        or meta.get("twitter:title")
        or json_ld.get("headline")
        or title_tag
        or ""
    )
    description = (
        meta.get("og:description")
        or meta.get("description")
        or json_ld.get("description")
        or ""
    )
    author = (
        meta.get("author")
        or meta.get("article:author")
        or json_ld.get("author")
        or ""
    )
    published = (
        meta.get("article:published_time")
        or meta.get("datepublished")
        or meta.get("date")
        or json_ld.get("datePublished")
        or ""
    )
    site = meta.get("og:site_name") or json_ld.get("publisher") or ""

    return {
        "title": clean_inline_text(title),
        "description": clean_inline_text(description),
        "author": clean_inline_text(author),
        "published_at": clean_inline_text(published),
        "language": (language or meta.get("content-language") or "").strip(),
        "site": clean_inline_text(site),
        "canonical_url": canonical,
        "image": meta.get("og:image") or json_ld.get("image") or "",
    }


def fill_json_ld_fields(value: Any, output: dict[str, Any]) -> None:
    if isinstance(value, list):
        for item in value:
            fill_json_ld_fields(item, output)
        return
    if not isinstance(value, dict):
        return

    for key in ("headline", "description", "datePublished"):
        if key not in output and isinstance(value.get(key), str):
            output[key] = value[key]

    if "author" not in output:
        author = value.get("author")
        if isinstance(author, str):
            output["author"] = author
        elif isinstance(author, dict) and isinstance(author.get("name"), str):
            output["author"] = author["name"]
        elif isinstance(author, list) and author:
            names = [
                item if isinstance(item, str) else item.get("name")
                for item in author
                if isinstance(item, (str, dict))
            ]
            names = [name for name in names if isinstance(name, str) and name.strip()]
            if names:
                output["author"] = ", ".join(names)

    if "publisher" not in output:
        publisher = value.get("publisher")
        if isinstance(publisher, dict) and isinstance(publisher.get("name"), str):
            output["publisher"] = publisher["name"]
        elif isinstance(publisher, str):
            output["publisher"] = publisher

    if "image" not in output:
        image = value.get("image")
        if isinstance(image, str):
            output["image"] = image
        elif isinstance(image, dict) and isinstance(image.get("url"), str):
            output["image"] = image["url"]

    for key in ("@graph", "itemListElement", "mainEntity"):
        if key in value:
            fill_json_ld_fields(value[key], output)


def clean_inline_text(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def count_links_text(node: DomNode) -> int:
    total = 0
    for current in iter_nodes(node):
        if current.tag == "a" and not _is_nested_anchor(current):
            total += len(node_text(current))
    return total


def _is_nested_anchor(node: DomNode) -> bool:
    parent = node.parent
    while parent:
        if parent.tag == "a":
            return True
        parent = parent.parent
    return False


def choose_content_node(root: DomNode, final_url: str) -> DomNode:
    if urllib.parse.urlsplit(final_url).hostname in {"mp.weixin.qq.com", "weixin.qq.com"}:
        for node in iter_nodes(root):
            identity = node_identity(node)
            if "js_content" in identity or "rich_media_content" in identity:
                if len(node_text(node)) > 40:
                    return node

    body = first_node(root, "body") or root
    candidates: list[tuple[float, int, DomNode]] = []
    for order, node in enumerate(iter_nodes(root)):
        if node.tag not in {"article", "body", "div", "main", "section"}:
            continue
        identity = node_identity(node)
        if node.tag != "body" and NOISE_ID_CLASS_RE.search(identity):
            continue
        text = node_text(node)
        text_length = len(text)
        if text_length < 60:
            continue

        paragraphs = sum(
            1
            for descendant in iter_nodes(node)
            if descendant.tag == "p" and len(node_text(descendant)) >= 20
        )
        link_density = count_links_text(node) / max(text_length, 1)
        score = float(text_length) + min(paragraphs, 40) * 80.0

        if node.tag == "article":
            score = score * 1.3 + 500.0
        elif node.tag == "main":
            score = score * 1.2 + 400.0
        elif POSITIVE_ID_CLASS_RE.search(identity):
            score = score * 1.15 + 250.0

        if link_density > 0.55:
            score *= 0.2
        elif link_density > 0.35:
            score *= 0.65

        if node.attrs.get("role", "").lower() == "main":
            score += 300.0
        candidates.append((score, order, node))

    if not candidates:
        return body
    candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return candidates[0][2]


def should_skip_node(node: DomNode) -> bool:
    if node.tag in SKIP_TAGS:
        return True
    style = node.attrs.get("style", "").lower().replace(" ", "")
    if "display:none" in style or "visibility:hidden" in style:
        return True
    if node.tag in {"html", "body", "article", "main"}:
        return False
    identity = node_identity(node)
    return bool(identity and NOISE_ID_CLASS_RE.search(identity))


def absolute_url(base_url: str, value: str) -> str:
    value = html.unescape(value.strip())
    if not value or value.startswith("#"):
        return value
    if re.match(r"^(?:data|mailto|tel|javascript):", value, re.IGNORECASE):
        return value
    return urllib.parse.urljoin(base_url, value)


def render_inline(node: Union[DomNode, str], base_url: str) -> str:
    if isinstance(node, str):
        return re.sub(r"\s+", " ", node)
    if should_skip_node(node):
        return ""

    tag = node.tag
    if tag == "br":
        return "\n"
    if tag == "img":
        source = ""
        for attr in ("data-src", "data-original", "data-actualsrc", "data-url", "src"):
            if node.attrs.get(attr):
                source = absolute_url(base_url, node.attrs[attr])
                break
        if not source:
            return ""
        alt = clean_inline_text(node.attrs.get("alt", ""))
        return f"![{alt}]({source})"

    inner = "".join(render_inline(child, base_url) for child in node.children)
    if tag in {"a"}:
        href = absolute_url(base_url, node.attrs.get("href", ""))
        label = inner.strip() or href
        if not href or href.startswith("javascript:"):
            return label
        return f"[{label}]({href})"
    if tag in {"strong", "b"}:
        stripped = inner.strip()
        return f"**{stripped}**" if stripped else ""
    if tag in {"em", "i"}:
        stripped = inner.strip()
        return f"*{stripped}*" if stripped else ""
    if tag in {"del", "s", "strike"}:
        stripped = inner.strip()
        return f"~~{stripped}~~" if stripped else ""
    if tag == "code":
        stripped = inner.strip().replace("`", "\\`")
        return f"`{stripped}`" if stripped else ""
    return inner


def raw_pre_text(node: DomNode) -> str:
    parts: list[str] = []

    def walk(current: DomNode) -> None:
        for child in current.children:
            if isinstance(child, str):
                parts.append(child)
            else:
                walk(child)

    walk(node)
    return "".join(parts).strip("\n")


def detect_code_language(node: DomNode) -> str:
    candidates: list[str] = []
    for current in iter_nodes(node):
        candidates.extend(
            value for value in (current.attrs.get("class", ""), current.attrs.get("data-lang", "")) if value
        )
    joined = " ".join(candidates)
    match = re.search(r"(?:language-|lang-)([A-Za-z0-9_+-]+)", joined)
    return match.group(1) if match else ""


def render_list(node: DomNode, base_url: str, ordered: bool) -> list[str]:
    lines: list[str] = []
    index = 1
    for child in node.children:
        if not isinstance(child, DomNode) or child.tag != "li":
            continue
        blocks = render_blocks(child, base_url, is_root=False)
        if not blocks:
            index += 1
            continue
        marker = f"{index}." if ordered else "-"
        first = blocks[0].strip()
        if first:
            lines.append(f"{marker} {first}")
        for continuation in blocks[1:]:
            for continuation_line in continuation.splitlines():
                if continuation_line.strip():
                    lines.append(f"  {continuation_line.strip()}")
        index += 1
    return ["\n".join(lines)] if lines else []


def collect_table_rows(node: DomNode, base_url: str) -> list[list[str]]:
    rows: list[list[str]] = []

    def walk(current: DomNode) -> None:
        if current.tag == "tr":
            cells = [
                child
                for child in current.children
                if isinstance(child, DomNode) and child.tag in {"th", "td"}
            ]
            if cells:
                rows.append(
                    [
                        clean_inline_text(
                            "".join(render_inline(child, base_url) for child in cell.children)
                        ).replace("|", "\\|")
                        for cell in cells
                    ]
                )
            return
        for child in current.children:
            if isinstance(child, DomNode):
                walk(child)

    walk(node)
    return rows


def render_table(node: DomNode, base_url: str) -> list[str]:
    rows = collect_table_rows(node, base_url)
    if not rows:
        return []
    width = max(len(row) for row in rows)
    normalized = [row + [""] * (width - len(row)) for row in rows]
    header = normalized[0]
    body = normalized[1:]
    lines = [
        "| " + " | ".join(header) + " |",
        "| " + " | ".join("---" for _ in range(width)) + " |",
    ]
    lines.extend("| " + " | ".join(row) + " |" for row in body)
    return ["\n".join(lines)]


def render_block(node: DomNode, base_url: str) -> list[str]:
    if should_skip_node(node):
        return []
    tag = node.tag
    if tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
        level = int(tag[1])
        text = clean_inline_text("".join(render_inline(child, base_url) for child in node.children))
        return [f"{'#' * level} {text}"] if text else []
    if tag == "p":
        text = "".join(render_inline(child, base_url) for child in node.children).strip()
        return [text] if text else []
    if tag == "pre":
        code = raw_pre_text(node)
        if not code.strip():
            return []
        language = detect_code_language(node)
        return [f"```{language}\n{code}\n```"]
    if tag == "blockquote":
        blocks = render_blocks(node, base_url, is_root=False)
        content: list[str] = []
        for block in blocks:
            content.extend(block.splitlines())
        quoted = ["> " + line for line in content]
        return ["\n".join(quoted)] if content else []
    if tag == "ul":
        return render_list(node, base_url, ordered=False)
    if tag == "ol":
        return render_list(node, base_url, ordered=True)
    if tag == "table":
        return render_table(node, base_url)
    if tag == "hr":
        return ["---"]
    return render_blocks(node, base_url, is_root=False)


def render_blocks(node: DomNode, base_url: str, is_root: bool = False) -> list[str]:
    output: list[str] = []
    inline_buffer: list[str] = []

    def flush_inline() -> None:
        text = clean_inline_text("".join(inline_buffer))
        inline_buffer.clear()
        if text:
            output.append(text)

    for child in node.children:
        if isinstance(child, str):
            inline_buffer.append(re.sub(r"\s+", " ", child))
            continue
        if child.tag in BLOCK_TAGS:
            flush_inline()
            output.extend(render_block(child, base_url))
        else:
            inline_buffer.append(render_inline(child, base_url))
    flush_inline()
    return output


def finalize_markdown(markdown: str, title: str) -> str:
    text = markdown.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()

    lines = text.splitlines()
    while lines and not lines[0].strip():
        lines.pop(0)
    if lines and title:
        heading = re.match(r"^#{1,2}\s+(.+?)\s*$", lines[0])
        if heading and clean_inline_text(heading.group(1)).casefold() == clean_inline_text(title).casefold():
            lines.pop(0)
            while lines and not lines[0].strip():
                lines.pop(0)
    return "\n\n".join(
        block.strip()
        for block in re.split(r"\n{2,}", "\n".join(lines))
        if block.strip()
    ) + "\n"


def extract_builtin(raw_html: str, final_url: str) -> tuple[str, dict[str, Any]]:
    root, metadata = parse_html_document(raw_html)
    content = choose_content_node(root, final_url)
    blocks = render_blocks(content, final_url, is_root=False)
    markdown = finalize_markdown("\n\n".join(blocks), metadata.get("title", ""))
    if not markdown.strip():
        raise AdapterError("内置抽取器没有找到可读正文")
    return markdown, metadata


def find_defuddle_node_modules() -> Optional[Path]:
    configured = os.environ.get("LOCAL_RESEARCH_NODE_MODULES")
    if configured:
        candidate = Path(configured).expanduser()
        if (candidate / "defuddle" / "package.json").exists():
            return candidate

    executable = shutil.which("defuddle")
    if executable:
        resolved = Path(executable).resolve()
        for parent in [resolved.parent, *resolved.parents]:
            package_file = parent / "package.json"
            if not package_file.exists():
                continue
            try:
                package = json.loads(package_file.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if package.get("name") == "defuddle":
                return parent.parent

    npm = shutil.which("npm")
    if npm:
        try:
            process = subprocess.run(
                [npm, "root", "-g"],
                text=True,
                capture_output=True,
                timeout=5,
                check=False,
            )
            candidate = Path(process.stdout.strip())
            if (
                process.returncode == 0
                and (candidate / "defuddle" / "package.json").exists()
            ):
                return candidate
        except Exception:
            pass
    return None


def run_defuddle(raw_html: str, base_url: str, timeout: int) -> tuple[str, dict[str, Any]]:
    executable = shutil.which("defuddle")
    if not executable:
        raise AdapterError("Defuddle 未安装")
    node = shutil.which("node")
    if not node:
        raise AdapterError("本地 Defuddle 适配器需要 Node.js")
    node_modules = find_defuddle_node_modules()
    if not node_modules:
        raise AdapterError("无法定位已安装的 Defuddle Node.js 包")

    helper = Path(__file__).with_name("defuddle_local.mjs")
    environment = os.environ.copy()
    environment["LOCAL_RESEARCH_NODE_MODULES"] = str(node_modules)
    command = [node, str(helper)]
    try:
        process = subprocess.run(
            command,
            input=raw_html,
            text=True,
            capture_output=True,
            timeout=timeout,
            env=environment,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise AdapterError(f"Defuddle 在 {timeout} 秒后超时") from exc
    if process.returncode != 0:
        detail = process.stderr.strip() or process.stdout.strip() or f"exit {process.returncode}"
        raise AdapterError(f"Defuddle 执行失败：{detail[:500]}")

    try:
        payload = json.loads(process.stdout)
    except json.JSONDecodeError as exc:
        raise AdapterError("Defuddle 返回了无效 JSON") from exc

    markdown = payload.get("contentMarkdown") or ""
    if not isinstance(markdown, str) or not markdown.strip():
        raise AdapterError("Defuddle 没有返回 Markdown 正文")

    metadata = {
        "title": clean_inline_text(str(payload.get("title") or "")),
        "description": clean_inline_text(str(payload.get("description") or "")),
        "author": clean_inline_text(str(payload.get("author") or "")),
        "published_at": clean_inline_text(str(payload.get("published") or "")),
        "language": clean_inline_text(str(payload.get("language") or "")),
        "site": clean_inline_text(str(payload.get("site") or "")),
        "canonical_url": "",
        "image": str(payload.get("image") or ""),
    }
    return absolutize_markdown_links(markdown, base_url), metadata


def run_crawl4ai(url: str, timeout: int, profile: Optional[str]) -> str:
    executable = shutil.which("crwl")
    if not executable:
        raise AdapterError("Crawl4AI CLI（crwl）未安装")
    command = [executable, url, "-o", "markdown", "--bypass-cache"]
    if profile:
        command.extend(["-p", profile])
    try:
        process = subprocess.run(
            command,
            text=True,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise AdapterError(f"Crawl4AI 在 {timeout} 秒后超时") from exc
    if process.returncode != 0:
        detail = process.stderr.strip() or process.stdout.strip() or f"exit {process.returncode}"
        raise AdapterError(f"Crawl4AI 执行失败：{detail[:500]}")
    markdown = process.stdout.strip()
    if not markdown:
        raise AdapterError("Crawl4AI 没有返回 Markdown 正文")
    return markdown.replace("\r\n", "\n").replace("\r", "\n") + "\n"


def run_single_file(url: str, output: Path, wait_ms: int, timeout: int) -> None:
    executable = shutil.which("single-file")
    if not executable:
        raise AdapterError("SingleFile CLI 未安装")
    command = [executable, url, str(output), "--manifest"]
    if wait_ms > 0:
        command.append(f"--browser-wait-delay={wait_ms}")
    try:
        process = subprocess.run(
            command,
            text=True,
            capture_output=True,
            timeout=max(timeout, 45),
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise AdapterError("SingleFile 执行超时") from exc
    if process.returncode != 0:
        detail = process.stderr.strip() or process.stdout.strip() or f"exit {process.returncode}"
        raise AdapterError(f"SingleFile 执行失败：{detail[:500]}")
    if not output.exists():
        raise AdapterError("SingleFile 执行完成，但没有生成快照")


def first_markdown_heading(markdown: str) -> str:
    for line in markdown.splitlines():
        match = re.match(r"^#{1,2}\s+(.+?)\s*$", line)
        if match:
            return clean_inline_text(match.group(1))
    for line in markdown.splitlines():
        if line.strip():
            return clean_inline_text(re.sub(r"[*_`#>-]", "", line))[:160]
    return ""


def absolutize_markdown_links(markdown: str, base_url: str) -> str:
    pattern = re.compile(r"(!?\[[^\]]*\]\()([^)\s]+)(\))")

    def replace(match: re.Match[str]) -> str:
        target = match.group(2)
        if target.startswith(("#", "mailto:", "tel:", "data:")):
            return match.group(0)
        absolute = urllib.parse.urljoin(base_url, html.unescape(target))
        return f"{match.group(1)}{absolute}{match.group(3)}"

    return pattern.sub(replace, markdown)


def download_images(
    markdown: str,
    base_url: str,
    assets_dir: Path,
    max_images: int,
    max_image_bytes: int,
    timeout: int,
) -> tuple[str, list[dict[str, str]], list[str]]:
    pattern = re.compile(r"(!\[([^\]]*)\]\()([^)\s]+)(\))")
    downloaded: dict[str, str] = {}
    records: list[dict[str, str]] = []
    warnings: list[str] = []
    image_count = 0

    def replace(match: re.Match[str]) -> str:
        nonlocal image_count
        target = absolute_url(base_url, match.group(3))
        if not re.match(r"^https?://", target, re.IGNORECASE):
            return match.group(0)
        if target in downloaded:
            return f"{match.group(1)}{downloaded[target]}{match.group(4)}"
        if image_count >= max_images:
            return match.group(0)
        image_count += 1
        try:
            request = urllib.request.Request(
                target,
                headers={"User-Agent": USER_AGENT, "Accept": "image/*,*/*;q=0.5"},
            )
            with urllib.request.urlopen(request, timeout=timeout) as response:
                length = response.headers.get("Content-Length")
                if length and int(length) > max_image_bytes:
                    raise FetchError(f"图片超过 {max_image_bytes} 字节上限")
                data = response.read(max_image_bytes + 1)
                if len(data) > max_image_bytes:
                    raise FetchError(f"图片超过 {max_image_bytes} 字节上限")
                content_type = response.headers.get_content_type().lower()
                if content_type and not content_type.startswith("image/"):
                    raise FetchError(f"意外的内容类型：{content_type}")
            digest = sha256_bytes(data)
            extension = image_extension(content_type, urllib.parse.urlsplit(target).path)
            assets_dir.mkdir(parents=True, exist_ok=True)
            filename = f"{digest[:16]}{extension}"
            destination = assets_dir / filename
            if not destination.exists():
                destination.write_bytes(data)
            relative = f"assets/{filename}"
            downloaded[target] = relative
            records.append(
                {
                    "source_url": target,
                    "local_path": relative,
                    "sha256": digest,
                }
            )
            return f"{match.group(1)}{relative}{match.group(4)}"
        except Exception as exc:
            warnings.append(f"图片下载失败：{target}：{exc}")
            return match.group(0)

    updated = pattern.sub(replace, markdown)
    return updated, records, warnings


def image_extension(content_type: str, path: str) -> str:
    extension = mimetypes.guess_extension(content_type or "")
    if extension == ".jpe":
        extension = ".jpg"
    allowed = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".avif", ".bmp"}
    if extension in allowed:
        return extension
    suffix = Path(path).suffix.lower()
    return suffix if suffix in allowed else ".bin"


def clean_wechat_markdown(markdown: str) -> str:
    lines: list[str] = []
    for line in markdown.splitlines():
        collapsed = line.strip().strip("*_ ")
        if collapsed in WECHAT_NOISE_LINES:
            continue
        if re.fullmatch(r"作者\s*\|\s*.+", collapsed):
            continue
        lines.append(line.rstrip())
    cleaned = "\n".join(lines)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip() + "\n"


def text_units(markdown: str) -> int:
    without_code = re.sub(r"```.*?```", "", markdown, flags=re.DOTALL)
    without_syntax = re.sub(r"[#>*_`~\[\]\(\)!|>-]", "", without_code)
    cjk = len(re.findall(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]", without_syntax))
    latin = len(re.findall(r"[A-Za-z0-9]+", without_syntax))
    return cjk + latin


def quality_status(markdown: str) -> str:
    normalized = clean_inline_text(markdown)
    if CHALLENGE_RE.search(normalized[:5000]):
        return "partial"
    units = text_units(markdown)
    if units < 8:
        return "failed"
    if units < 120:
        return "partial"
    return "ok"


def quality_rank(status: str, markdown: str) -> tuple[int, int]:
    rank = {"failed": 0, "partial": 1, "ok": 2}.get(status, 0)
    return rank, text_units(markdown)


def conversion_quality_status(result: ConversionResult, markdown: str) -> str:
    if not result.textual:
        return "partial"
    if result.warnings:
        return "partial"
    return "ok" if text_units(markdown) >= 8 else "partial"


def yaml_scalar(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    return json.dumps(str(value), ensure_ascii=False)


def build_frontmatter(metadata: dict[str, Any]) -> str:
    keys = [
        ("source_id", "id"),
        ("title", "title"),
        ("source_url", "source_url"),
        ("final_url", "final_url"),
        ("canonical_url", "canonical_url"),
        ("author", "author"),
        ("published_at", "published_at"),
        ("captured_at", "captured_at"),
        ("language", "language"),
        ("status", "status"),
        ("extractor", "extractor"),
        ("format", "format"),
        ("original_file", "original_file"),
        ("content_sha256", "content_sha256"),
    ]
    lines = ["---"]
    for meta_key, yaml_key in keys:
        value = metadata.get(meta_key)
        if value not in (None, ""):
            lines.append(f"{yaml_key}: {yaml_scalar(value)}")
    warnings = metadata.get("warnings") or []
    if warnings:
        lines.append("warnings:")
        for warning in warnings:
            lines.append(f"  - {yaml_scalar(warning)}")
    lines.append("---")
    return "\n".join(lines) + "\n\n"


def strip_frontmatter(markdown: str) -> str:
    if markdown.startswith("---\n"):
        marker = markdown.find("\n---\n", 4)
        if marker >= 0:
            return markdown[marker + 5 :].lstrip("\n")
    return markdown


def chunk_markdown(markdown: str, max_chars: int = 2200) -> list[tuple[str, str]]:
    lines = strip_frontmatter(markdown).splitlines()
    blocks: list[tuple[str, str]] = []
    current_heading = ""
    current_lines: list[str] = []

    def flush() -> None:
        if not current_lines:
            return
        text = "\n".join(current_lines).strip()
        current_lines.clear()
        if not text:
            return
        if len(text) <= max_chars:
            blocks.append((current_heading, text))
            return
        paragraphs = [part.strip() for part in re.split(r"\n{2,}", text) if part.strip()]
        buffer: list[str] = []
        length = 0
        for paragraph in paragraphs:
            if buffer and length + len(paragraph) + 2 > max_chars:
                blocks.append((current_heading, "\n\n".join(buffer)))
                buffer = []
                length = 0
            buffer.append(paragraph)
            length += len(paragraph) + 2
        if buffer:
            blocks.append((current_heading, "\n\n".join(buffer)))

    for line in lines:
        heading_match = re.match(r"^#{1,6}\s+(.+?)\s*#*\s*$", line)
        if heading_match:
            flush()
            current_heading = clean_inline_text(heading_match.group(1))
            current_lines.append(line)
        else:
            current_lines.append(line)
    flush()
    return blocks


def connect_db(collection_dir: Path) -> sqlite3.Connection:
    collection_dir.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(collection_dir / "index.sqlite")
    connection.execute("PRAGMA busy_timeout = 5000")
    connection.execute("PRAGMA journal_mode = WAL")
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS sources (
            source_id TEXT PRIMARY KEY,
            source_url TEXT NOT NULL,
            final_url TEXT NOT NULL,
            canonical_url TEXT NOT NULL,
            title TEXT NOT NULL,
            author TEXT NOT NULL,
            language TEXT NOT NULL,
            captured_at TEXT NOT NULL,
            last_checked_at TEXT NOT NULL,
            status TEXT NOT NULL,
            extractor TEXT NOT NULL,
            content_sha256 TEXT NOT NULL,
            note_path TEXT NOT NULL,
            meta_path TEXT NOT NULL
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
        """
    )
    tokenizer = "trigram"
    try:
        connection.execute(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS sections_fts USING fts5(
                source_id UNINDEXED,
                section_index UNINDEXED,
                heading,
                body,
                tokenize='trigram'
            )
            """
        )
    except sqlite3.OperationalError:
        tokenizer = "unicode61"
        connection.execute(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS sections_fts USING fts5(
                source_id UNINDEXED,
                section_index UNINDEXED,
                heading,
                body,
                tokenize='unicode61'
            )
            """
        )
    connection.execute(
        "INSERT OR IGNORE INTO meta(key, value) VALUES('schema_version', '1')"
    )
    connection.execute(
        "INSERT OR REPLACE INTO meta(key, value) VALUES('fts_tokenizer', ?)",
        (tokenizer,),
    )
    connection.commit()
    return connection


def find_source_by_url(connection: sqlite3.Connection, url: str) -> Optional[dict[str, Any]]:
    connection.row_factory = sqlite3.Row
    row = connection.execute(
        """
        SELECT * FROM sources
        WHERE source_url = ? OR final_url = ? OR canonical_url = ?
        ORDER BY last_checked_at DESC
        LIMIT 1
        """,
        (url, url, url),
    ).fetchone()
    return dict(row) if row else None


def find_source_by_id(connection: sqlite3.Connection, source_id: str) -> Optional[dict[str, Any]]:
    connection.row_factory = sqlite3.Row
    row = connection.execute(
        "SELECT * FROM sources WHERE source_id = ?", (source_id,)
    ).fetchone()
    return dict(row) if row else None


def upsert_source(
    collection_dir: Path,
    metadata: dict[str, Any],
    full_note: str,
) -> None:
    connection = connect_db(collection_dir)
    try:
        with connection:
            connection.execute(
                """
                INSERT INTO sources (
                    source_id, source_url, final_url, canonical_url, title, author,
                    language, captured_at, last_checked_at, status, extractor,
                    content_sha256, note_path, meta_path
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(source_id) DO UPDATE SET
                    source_url=excluded.source_url,
                    final_url=excluded.final_url,
                    canonical_url=excluded.canonical_url,
                    title=excluded.title,
                    author=excluded.author,
                    language=excluded.language,
                    captured_at=excluded.captured_at,
                    last_checked_at=excluded.last_checked_at,
                    status=excluded.status,
                    extractor=excluded.extractor,
                    content_sha256=excluded.content_sha256,
                    note_path=excluded.note_path,
                    meta_path=excluded.meta_path
                """,
                (
                    metadata["source_id"],
                    metadata["source_url"],
                    metadata["final_url"],
                    metadata["canonical_url"],
                    metadata["title"],
                    metadata["author"],
                    metadata["language"],
                    metadata["captured_at"],
                    metadata["last_checked_at"],
                    metadata["status"],
                    metadata["extractor"],
                    metadata["content_sha256"],
                    metadata["note_path"],
                    metadata["meta_path"],
                ),
            )
            connection.execute(
                "DELETE FROM sections_fts WHERE source_id = ?",
                (metadata["source_id"],),
            )
            for index, (heading, body) in enumerate(chunk_markdown(full_note)):
                connection.execute(
                    """
                    INSERT INTO sections_fts(source_id, section_index, heading, body)
                    VALUES (?, ?, ?, ?)
                    """,
                    (metadata["source_id"], index, heading, body),
                )
    finally:
        connection.close()


def archive_previous(source_dir: Path, old_meta: dict[str, Any]) -> None:
    old_note = source_dir / "note.md"
    if not old_note.exists():
        return
    capture_id = str(old_meta.get("capture_id") or old_meta.get("content_sha256", "")[:12] or "previous")
    history_dir = source_dir / "history" / capture_id
    history_dir.mkdir(parents=True, exist_ok=True)
    historical_note = old_note.read_text(encoding="utf-8")
    historical_note = historical_note.replace("](assets/", "](../../assets/")
    (history_dir / "note.md").write_text(historical_note, encoding="utf-8")
    (history_dir / "meta.json").write_text(
        json.dumps(old_meta, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    old_original = str(old_meta.get("original_file") or "")
    if old_original:
        original_path = source_dir / old_original
        if original_path.exists():
            shutil.copy2(original_path, history_dir / original_path.name)


def write_capture(
    collection_dir: Path,
    metadata: dict[str, Any],
    markdown: str,
    raw_html: Optional[bytes],
    save_html: bool,
    original_bytes: Optional[bytes] = None,
    original_name: Optional[str] = None,
) -> tuple[Path, str]:
    source_id = metadata["source_id"]
    source_dir = collection_dir / "sources" / source_id
    source_dir.mkdir(parents=True, exist_ok=True)
    meta_path = source_dir / "meta.json"

    old_meta: Optional[dict[str, Any]] = None
    if meta_path.exists():
        try:
            old_meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            old_meta = None
        if old_meta and old_meta.get("content_sha256") != metadata["content_sha256"]:
            archive_previous(source_dir, old_meta)

    full_note = build_frontmatter(metadata) + markdown
    note_path = source_dir / "note.md"
    note_path.write_text(full_note, encoding="utf-8")
    if original_bytes is not None and original_name:
        (source_dir / original_name).write_bytes(original_bytes)
    metadata["note_path"] = str(note_path)
    metadata["meta_path"] = str(meta_path)
    meta_path.write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    if save_html and raw_html is not None:
        (source_dir / "raw.html").write_bytes(raw_html)

    upsert_source(collection_dir, metadata, full_note)
    return note_path, full_note


def image_paths_in_note(markdown: str) -> list[str]:
    return re.findall(r"!\[[^\]]*\]\((assets/[^)\s]+)\)", markdown)


def load_cached_result(collection_dir: Path, row: dict[str, Any]) -> dict[str, Any]:
    meta_path = Path(row["meta_path"])
    if meta_path.exists():
        try:
            metadata = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            metadata = {}
    else:
        metadata = {}
    return {
        "ok": True,
        "cached": True,
        "status": row["status"],
        "source_id": row["source_id"],
        "title": row["title"],
        "source_url": row["source_url"],
        "path": row["note_path"],
        "route": row["extractor"],
        "format": metadata.get("format", ""),
        "original_file": metadata.get("original_file", ""),
        "warnings": metadata.get("warnings", []),
    }


def capture_one(
    raw_url: str,
    collection_dir: Path,
    engine: str,
    refresh: str,
    save_html: bool,
    snapshot: bool,
    snapshot_wait_ms: int,
    download_image_files: bool,
    max_images: int,
    timeout: int,
    image_timeout: int,
    browser_profile: Optional[str],
) -> dict[str, Any]:
    requested_url = normalize_url(raw_url)
    connection = connect_db(collection_dir)
    try:
        existing = find_source_by_url(connection, requested_url)
    finally:
        connection.close()

    if existing and refresh == "reuse":
        return load_cached_result(collection_dir, existing)

    warnings: list[str] = []
    metadata: dict[str, Any] = {}
    markdown = ""
    route = engine
    final_url = requested_url
    content_type = ""
    raw_html: Optional[bytes] = None
    raw_html_text = ""
    original_bytes: Optional[bytes] = None
    original_name = ""
    original_info: Optional[FormatInfo] = None
    conversion_result: Optional[ConversionResult] = None
    status = "failed"
    direct_error: Optional[str] = None
    route_attempts: list[dict[str, str]] = []

    if engine in {"auto", "native", "defuddle", "builtin", "wechat"}:
        try:
            fetched = fetch_url(requested_url, timeout)
            final_url = fetched.final_url
            content_type = fetched.content_type

            if content_type in {"text/markdown", "application/markdown"}:
                markdown = decode_text(fetched.body, fetched.charset)
                title = first_markdown_heading(markdown)
                metadata = {"title": title}
                route = "native_markdown"
                route_attempts.append({"route": route, "result": "ok"})
            elif (
                content_type in {"text/html", "application/xhtml+xml"}
                or (not content_type and b"<html" in fetched.body[:2048].lower())
                or (
                    content_type in {"", "application/octet-stream"}
                    and Path(urllib.parse.urlsplit(final_url).path).suffix.lower()
                    in {".html", ".htm", ".xhtml"}
                )
            ):
                raw_html = fetched.body
                raw_html_text = decode_text(fetched.body, fetched.charset)
                _, html_meta = parse_html_document(raw_html_text)
                metadata.update(html_meta)

                is_wechat = urllib.parse.urlsplit(final_url).hostname in {
                    "mp.weixin.qq.com",
                    "weixin.qq.com",
                }
                if engine == "native":
                    raise FetchError("native 引擎要求服务器返回 Markdown")
                if engine == "wechat" and not is_wechat:
                    raise FetchError("wechat 引擎只接受微信公众号文章 URL")
                extractor_order: list[str]
                if engine in {"defuddle", "builtin"}:
                    extractor_order = ["defuddle"] if engine == "defuddle" else ["builtin"]
                else:
                    extractor_order = ["defuddle", "builtin"] if shutil.which("defuddle") else ["builtin"]

                last_error: Optional[Exception] = None
                for extractor in extractor_order:
                    if extractor == "defuddle" and not shutil.which("defuddle"):
                        last_error = AdapterError("Defuddle 未安装")
                        continue
                    try:
                        if extractor == "defuddle":
                            extracted_md, extracted_meta = run_defuddle(
                                raw_html_text, final_url, timeout
                            )
                            route = "wechat+defuddle" if is_wechat else "defuddle"
                        else:
                            extracted_md, extracted_meta = extract_builtin(
                                raw_html_text, final_url
                            )
                            route = "wechat" if is_wechat else "builtin"
                        metadata.update(
                            {
                                key: value
                                for key, value in extracted_meta.items()
                                if value not in (None, "")
                            }
                        )
                        markdown = extracted_md
                        if is_wechat:
                            markdown = clean_wechat_markdown(markdown)
                        route_attempts.append({"route": extractor, "result": "ok"})
                        last_error = None
                        break
                    except Exception as exc:
                        last_error = exc
                        route_attempts.append({"route": extractor, "result": str(exc)})
                if last_error is not None and not markdown:
                    raise last_error
            elif content_type == "text/plain" and is_markdown_like(
                decode_text(fetched.body, fetched.charset)
            ):
                markdown = decode_text(fetched.body, fetched.charset)
                metadata = {"title": first_markdown_heading(markdown)}
                route = "native_markdown"
                route_attempts.append({"route": route, "result": "ok"})
            else:
                original_info = detect_format(
                    final_url,
                    fetched.headers,
                    content_type,
                    fetched.body,
                )
                original_bytes = fetched.body
                original_name = f"original{original_info.extension}"
                filename = (
                    Path(urllib.parse.urlsplit(final_url).path).name
                    or f"document{original_info.extension}"
                )
                try:
                    conversion_result = extract_document(
                        fetched.body,
                        original_info,
                        filename,
                        timeout,
                        fetched.charset,
                    )
                    metadata.update(
                        {
                            key: value
                            for key, value in conversion_result.metadata.items()
                            if value not in (None, "")
                        }
                    )
                    markdown = conversion_result.markdown
                    warnings.extend(conversion_result.warnings)
                    route = conversion_result.extractor
                    route_attempts.append(
                        {
                            "route": route,
                            "result": "ok" if conversion_result.textual else "partial",
                        }
                    )
                except Exception as exc:
                    title = Path(filename).stem or "原始文件"
                    warnings.append(
                        f"{original_info.label} 文本提取失败：{exc}；已保留原始文件"
                    )
                    metadata.update({"title": title, "format": original_info.label})
                    markdown = (
                        f"# {title}\n\n"
                        f"> 原始文件已直接下载并保存为 `{original_name}`。\n"
                    )
                    route = "download_only"
                    route_attempts.append(
                        {"route": route, "result": f"文本提取失败：{exc}"}
                    )
        except Exception as exc:
            direct_error = str(exc)
            route_attempts.append({"route": engine, "result": direct_error})

    if engine == "crawl4ai":
        direct_error = "Direct fetch skipped by explicit crawl4ai engine"

    if conversion_result is not None:
        status = conversion_quality_status(conversion_result, markdown)
    else:
        status = quality_status(markdown) if markdown else "failed"

    needs_browser_fallback = (
        original_bytes is None
        and (
            engine == "crawl4ai"
            or (
                engine == "auto"
                and route != "native_markdown"
                and (
                    status == "failed"
                    or direct_error is not None
                    or (
                        status == "partial"
                        and raw_html_text
                        and re.search(r"<script\b", raw_html_text, re.IGNORECASE)
                    )
                )
            )
        )
    )
    crawl4ai_ready = False
    crawl4ai_detail = ""
    if needs_browser_fallback and shutil.which("crwl") is not None:
        _, crawl4ai_ready, crawl4ai_detail = crawl4ai_readiness()
        if not crawl4ai_ready:
            warnings.append(f"Crawl4AI 已安装但未就绪：{crawl4ai_detail}")
            route_attempts.append({"route": "crawl4ai", "result": crawl4ai_detail})
            if engine == "crawl4ai":
                direct_error = f"Crawl4AI 未就绪：{crawl4ai_detail}"
    elif engine == "crawl4ai" and shutil.which("crwl") is None:
        direct_error = "Crawl4AI CLI（crwl）未安装"

    can_try_crawl4ai = (
        needs_browser_fallback
        and crawl4ai_ready
        and (engine == "crawl4ai" or direct_error is not None or status != "ok")
    )
    if can_try_crawl4ai:
        try:
            crawled = run_crawl4ai(
                requested_url,
                max(timeout, 45),
                browser_profile,
            )
            crawled_status = quality_status(crawled)
            if not markdown or quality_rank(crawled_status, crawled) > quality_rank(
                status, markdown
            ):
                markdown = crawled
                status = crawled_status
                route = "crawl4ai"
                final_url = requested_url
                crawled_title = first_markdown_heading(crawled)
                if crawled_title:
                    metadata["title"] = crawled_title
                warnings.append("正文来自本地 Crawl4AI 浏览器后备")
            route_attempts.append({"route": "crawl4ai", "result": crawled_status})
            direct_error = None
        except Exception as exc:
            route_attempts.append({"route": "crawl4ai", "result": str(exc)})
            if engine == "crawl4ai":
                direct_error = str(exc)
    elif engine == "auto" and status != "ok" and shutil.which("crwl") is None:
        warnings.append("Crawl4AI 未安装，无法启用动态页面后备")

    if conversion_result is not None:
        status = conversion_quality_status(conversion_result, markdown)
    else:
        status = quality_status(markdown) if markdown else "failed"
    if (
        route == "native_markdown"
        and status == "partial"
        and text_units(markdown) >= 8
        and not CHALLENGE_RE.search(markdown[:5000])
    ):
        status = "ok"
    if original_bytes is not None and status == "failed":
        status = "partial"
    if not markdown.strip() or status == "failed":
        failure_reason = direct_error or "没有提取到可读正文"
        return {
            "ok": False,
            "cached": False,
            "status": "failed",
            "source_id": None,
            "title": metadata.get("title", ""),
            "source_url": requested_url,
            "path": None,
            "route": route,
            "warnings": warnings,
            "error": failure_reason,
            "attempts": route_attempts,
        }

    markdown = finalize_markdown(markdown, metadata.get("title", ""))
    markdown = absolutize_markdown_links(markdown, final_url)

    asset_records: list[dict[str, str]] = []

    canonical_raw = str(metadata.get("canonical_url") or "").strip()
    try:
        canonical_url = normalize_url(urllib.parse.urljoin(final_url, canonical_raw)) if canonical_raw else normalize_url(final_url)
    except LocalResearchError:
        canonical_url = normalize_url(final_url)

    connection = connect_db(collection_dir)
    try:
        existing_by_canonical = find_source_by_url(connection, canonical_url)
    finally:
        connection.close()
    source_id = (
        existing_by_canonical["source_id"]
        if existing_by_canonical
        else existing["source_id"]
        if existing
        else source_id_from_url(canonical_url)
    )
    assets_dir = collection_dir / "sources" / source_id / "assets"

    if download_image_files and max_images > 0 and original_bytes is None:
        markdown, asset_records, image_warnings = download_images(
            markdown,
            final_url,
            assets_dir,
            max_images,
            MAX_IMAGE_BYTES,
            image_timeout,
        )
        warnings.extend(image_warnings)

    content_sha256 = (
        sha256_bytes(original_bytes)
        if original_bytes is not None
        and conversion_result is not None
        and not conversion_result.textual
        else sha256_text(markdown)
    )
    capture_id = content_sha256[:12]
    captured_at, captured_at_local = now_times()
    title = clean_inline_text(str(metadata.get("title") or "")) or first_markdown_heading(markdown)
    if not title:
        title = urllib.parse.urlsplit(final_url).netloc or final_url
    original_sha256 = sha256_bytes(original_bytes) if original_bytes is not None else ""
    format_label = clean_inline_text(
        str(
            metadata.get("format")
            or (
                "Markdown 文档"
                if route == "native_markdown"
                else "HTML 网页"
                if raw_html is not None
                else ""
            )
        )
    )

    entry_metadata: dict[str, Any] = {
        "schema_version": 1,
        "source_id": source_id,
        "capture_id": capture_id,
        "status": status,
        "title": title,
        "source_url": requested_url,
        "final_url": normalize_url(final_url),
        "canonical_url": canonical_url,
        "author": clean_inline_text(str(metadata.get("author") or "")),
        "published_at": clean_inline_text(str(metadata.get("published_at") or "")),
        "captured_at": captured_at,
        "captured_at_local": captured_at_local,
        "last_checked_at": captured_at,
        "language": clean_inline_text(str(metadata.get("language") or "")),
        "extractor": route,
        "format": format_label,
        "content_type": content_type,
        "warnings": warnings,
        "content_sha256": content_sha256,
        "original_file": original_name,
        "original_sha256": original_sha256,
        "original_size": len(original_bytes) if original_bytes is not None else 0,
        "text_units": text_units(markdown),
        "assets": asset_records,
        "attempts": route_attempts,
        "raw_html_saved": bool(save_html and raw_html is not None),
        "snapshot_requested": snapshot,
        "snapshot_saved": False,
        "snapshot_skipped_reason": (
            "文件类来源已保留原始文件，无需 SingleFile 网页快照"
            if snapshot and original_bytes is not None
            else ""
        ),
    }

    # Write content before attempting an optional, expensive snapshot.
    note_path, _ = write_capture(
        collection_dir,
        entry_metadata,
        markdown,
        raw_html,
        save_html,
        original_bytes,
        original_name,
    )

    if snapshot and original_bytes is None:
        snapshot_path = collection_dir / "sources" / source_id / "snapshot.html"
        try:
            run_single_file(final_url, snapshot_path, snapshot_wait_ms, timeout)
            entry_metadata["snapshot_saved"] = snapshot_path.exists()
        except Exception as exc:
            entry_metadata["warnings"].append(str(exc))
        # Persist snapshot status and warning without changing content hash or index.
        meta_path = Path(entry_metadata["meta_path"])
        meta_path.write_text(
            json.dumps(entry_metadata, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    return {
        "ok": True,
        "cached": bool(existing and refresh == "check" and existing.get("content_sha256") == content_sha256),
        "status": status,
        "source_id": source_id,
        "title": title,
        "source_url": requested_url,
        "path": str(note_path),
        "route": route,
        "format": entry_metadata.get("format", ""),
        "original_file": entry_metadata.get("original_file", ""),
        "warnings": entry_metadata["warnings"],
        "attempts": route_attempts,
    }


def collection_paths(root: Path, collection: Optional[str]) -> list[tuple[str, Path]]:
    if collection:
        return [(collection, root / collection)]
    if not root.exists():
        return []
    paths: list[tuple[str, Path]] = []
    for child in sorted(root.iterdir()):
        if child.is_dir() and (child / "index.sqlite").exists():
            paths.append((child.name, child))
    return paths


def search_terms(query: str) -> list[str]:
    return [
        term
        for term in re.findall(r"[\w\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]+", query)
        if term
    ]


def build_fts_query(terms: list[str]) -> Optional[str]:
    usable = [term for term in terms if len(term) >= 3]
    if not usable:
        return None
    return " AND ".join(f'"{term.replace(chr(34), chr(34) * 2)}"' for term in usable)


def make_snippet(body: str, query_terms: list[str], width: int) -> str:
    collapsed = re.sub(r"\s+", " ", body).strip()
    lower = collapsed.casefold()
    positions = [
        lower.find(term.casefold())
        for term in query_terms
        if lower.find(term.casefold()) >= 0
    ]
    center = min(positions) if positions else 0
    radius = max(width // 2, 80)
    start = max(0, center - radius)
    end = min(len(collapsed), center + radius)
    prefix = "..." if start > 0 else ""
    suffix = "..." if end < len(collapsed) else ""
    return prefix + collapsed[start:end].strip() + suffix


def search_collection(
    collection_name: str,
    collection_dir: Path,
    query: str,
    limit: int,
    snippet_width: int,
) -> list[dict[str, Any]]:
    if not collection_dir.exists() or not (collection_dir / "index.sqlite").exists():
        return []
    terms = search_terms(query)
    fts_query = build_fts_query(terms)
    connection = connect_db(collection_dir)
    connection.row_factory = sqlite3.Row
    rows: list[sqlite3.Row] = []
    try:
        if fts_query:
            try:
                rows = connection.execute(
                    """
                    SELECT sources.*,
                           sections_fts.section_index AS section_index,
                           sections_fts.heading AS section_heading,
                           sections_fts.body AS section_body,
                           bm25(sections_fts) AS rank
                    FROM sections_fts
                    JOIN sources ON sources.source_id = sections_fts.source_id
                    WHERE sections_fts MATCH ?
                    ORDER BY rank ASC, sources.captured_at DESC
                    LIMIT ?
                    """,
                    (fts_query, limit),
                ).fetchall()
            except sqlite3.OperationalError:
                rows = []
        if not rows:
            like_terms = terms or [query.strip()]
            where = " AND ".join(
                "(sections_fts.heading LIKE ? OR sections_fts.body LIKE ?)"
                for _ in like_terms
            )
            params: list[str] = []
            for term in like_terms:
                pattern = f"%{term}%"
                params.extend([pattern, pattern])
            params.append(str(limit))
            rows = connection.execute(
                f"""
                SELECT sources.*,
                       sections_fts.section_index AS section_index,
                       sections_fts.heading AS section_heading,
                       sections_fts.body AS section_body,
                       0.0 AS rank
                FROM sections_fts
                JOIN sources ON sources.source_id = sections_fts.source_id
                WHERE {where}
                ORDER BY sources.captured_at DESC
                LIMIT ?
                """,
                params,
            ).fetchall()
    finally:
        connection.close()

    results: list[dict[str, Any]] = []
    for row in rows:
        results.append(
            {
                "collection": collection_name,
                "source_id": row["source_id"],
                "title": row["title"],
                "source_url": row["source_url"],
                "canonical_url": row["canonical_url"],
                "captured_at": row["captured_at"],
                "status": row["status"],
                "path": row["note_path"],
                "section": row["section_heading"] or "",
                "snippet": make_snippet(row["section_body"], terms, snippet_width),
                "rank": float(row["rank"]),
            }
        )
    return results


def find_source(collection_dir: Path, source_id: str) -> Optional[dict[str, Any]]:
    if not collection_dir.exists() or not (collection_dir / "index.sqlite").exists():
        return None
    connection = connect_db(collection_dir)
    try:
        return find_source_by_id(connection, source_id)
    finally:
        connection.close()


def get_version(command: str, args: list[str], timeout: int = 5) -> str:
    executable = shutil.which(command)
    if not executable:
        return ""
    try:
        process = subprocess.run(
            [executable, *args],
            text=True,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
        output = (process.stdout or process.stderr).strip().splitlines()
        return output[0].strip() if output else ""
    except Exception:
        return ""


def crawl4ai_readiness() -> tuple[bool, bool, str]:
    if shutil.which("crwl") is None:
        return False, False, "crwl 未安装"
    doctor = shutil.which("crawl4ai-doctor")
    if not doctor:
        return True, False, "crawl4ai-doctor 不可用"
    try:
        process = subprocess.run(
            [doctor],
            text=True,
            capture_output=True,
            timeout=20,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return True, False, "浏览器健康检查超时"
    combined = "\n".join(part for part in (process.stdout, process.stderr) if part)
    lower = combined.lower()
    failed = any(
        marker in lower
        for marker in ("test failed", "browserType.launch".lower(), "[error]", "traceback")
    )
    ready = process.returncode == 0 and not failed
    if ready:
        return True, True, "浏览器健康检查通过"
    detail = next(
        (
            line.strip()
            for line in combined.splitlines()
            if "test failed" in line.lower() or "browserType.launch" in line.lower()
        ),
        "浏览器健康检查失败",
    )
    detail = re.sub(r"[^\x20-\x7e]+", " ", detail)
    detail = re.sub(r"\s+", " ", detail).strip()
    return True, False, detail[:300]


def doctor_report() -> dict[str, Any]:
    connection = sqlite3.connect(":memory:")
    try:
        connection.execute(
            "CREATE VIRTUAL TABLE fts_probe USING fts5(body, tokenize='trigram')"
        )
        connection.execute("INSERT INTO fts_probe(body) VALUES(?)", ("市场价格策略",))
        fts_ok = bool(
            connection.execute(
                "SELECT rowid FROM fts_probe WHERE fts_probe MATCH ?",
                ('"价格策略"',),
            ).fetchone()
        )
        fts_tokenizer = "trigram"
    except sqlite3.OperationalError:
        fts_ok = False
        fts_tokenizer = "unavailable"
    finally:
        connection.close()

    try:
        crawl4ai_version = importlib.metadata.version("crawl4ai")
    except importlib.metadata.PackageNotFoundError:
        crawl4ai_version = get_version("crwl", ["--version"])
        if crawl4ai_version.startswith("Usage:"):
            crawl4ai_version = ""
    crawl4ai_installed, crawl4ai_ready, crawl4ai_detail = crawl4ai_readiness()
    defuddle_installed = shutil.which("defuddle") is not None
    defuddle_ready = bool(
        defuddle_installed
        and shutil.which("node") is not None
        and find_defuddle_node_modules() is not None
    )

    adapters = {
        "defuddle": {
            "installed": defuddle_installed,
            "ready": defuddle_ready,
            "version": get_version("defuddle", ["--version"]),
            "role": "推荐的 HTML 转 Markdown 抽取器",
            "install_hint": "npm install -g defuddle",
        },
        "crawl4ai": {
            "installed": crawl4ai_installed,
            "ready": crawl4ai_ready,
            "version": crawl4ai_version,
            "details": crawl4ai_detail,
            "role": "推荐的本地 Playwright 后备，用于 JS 与批量抓取",
            "install_hint": "crawl4ai-setup",
        },
        "single-file": {
            "installed": shutil.which("single-file") is not None,
            "version": get_version("single-file", ["--version"]),
            "role": "可选的高保真整页快照工具",
            "install_hint": "npm install -g single-file-cli",
        },
    }
    return {
        "ok": fts_ok,
        "version": VERSION,
        "python": sys.version.split()[0],
        "sqlite": sqlite3.sqlite_version,
        "fts5": {"available": fts_ok, "tokenizer": fts_tokenizer},
        "local_only": True,
        "default_root": str(default_root()),
        "adapters": adapters,
        "formats": format_capabilities(),
    }


def print_capture_result(result: dict[str, Any]) -> None:
    if result.get("ok"):
        flag = "已复用缓存" if result.get("cached") else "已保存"
        print(f"{flag} [{result['status']}] {result['title']}")
        print(f"  source_id：{result['source_id']}")
        print(f"  路径：{result['path']}")
        print(f"  路由：{result['route']}")
        if result.get("format"):
            print(f"  格式：{result['format']}")
        if result.get("original_file"):
            print(f"  原始文件：{result['original_file']}")
        for warning in result.get("warnings") or []:
            print(f"  警告：{warning}")
    else:
        print(f"失败 {result.get('source_url', '')}")
        print(f"  错误：{result.get('error', '未知错误')}")
        for attempt in result.get("attempts") or []:
            print(f"  尝试：{attempt.get('route')} -> {attempt.get('result')}")


def command_doctor(args: argparse.Namespace) -> int:
    report = doctor_report()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        state = "正常" if report["ok"] else "降级"
        print(f"{state} local-web-capture-and-search {report['version']}")
        print(f"Python: {report['python']}")
        print(f"SQLite: {report['sqlite']}")
        print(f"FTS5 trigram：{'可用' if report['ok'] else '不可用'}")
        print(f"默认资料库：{report['default_root']}")
        print("可选本地适配器：")
        for name, info in report["adapters"].items():
            mark = "已安装" if info["installed"] else "未安装"
            if info["installed"] and info.get("ready") is False:
                mark += "，未就绪"
            version = f" ({info['version']})" if info.get("version") else ""
            print(f"  {name}: {mark}{version} - {info['role']}")
            if info["installed"] and info.get("ready") is False:
                print(f"    详情：{info.get('details', '健康检查失败')}")
            if not info["installed"] or info.get("ready") is False:
                print(f"    安装：{info['install_hint']}")
        print("云端回退：已禁用")
        formats = report.get("formats", {})
        print("文档格式能力：")
        print(f"  PDF：{formats.get('pdf', {}).get('engine', '未知')}")
        print(
            "  DOCX/XLSX/PPTX/ODT/ODS/ODP："
            f"{formats.get('office_openxml', {}).get('engine', '未知')}"
        )
        print(f"  旧版 Office/RTF：{formats.get('legacy_office', {}).get('engine', '未知')}")
        print(
            "  EPUB/OFD："
            f"{formats.get('ebooks_and_chinese_docs', {}).get('engine', '未知')}"
        )
        print("  其他格式：直接保存 original.<扩展名>，标记为 partial")
    return 0 if report["ok"] else 1


def command_capture(args: argparse.Namespace) -> int:
    root = Path(args.root).expanduser() if args.root else default_root()
    collection_dir = root / args.collection
    results = []
    exit_code = 0
    for url in args.urls:
        try:
            result = capture_one(
                raw_url=url,
                collection_dir=collection_dir,
                engine=args.engine,
                refresh=args.refresh,
                save_html=args.save_html,
                snapshot=args.snapshot,
                snapshot_wait_ms=args.snapshot_wait_ms,
                download_image_files=not args.no_images,
                max_images=args.max_images,
                timeout=args.timeout,
                image_timeout=args.image_timeout,
                browser_profile=args.browser_profile,
            )
        except Exception as exc:
            result = {
                "ok": False,
                "cached": False,
                "status": "failed",
                "source_id": None,
                "title": "",
                "source_url": url,
                "path": None,
                "route": args.engine,
                "warnings": [],
                "error": str(exc),
                "attempts": [],
            }
        results.append(result)
        if not result.get("ok"):
            exit_code = 1
        if not args.json:
            print_capture_result(result)
    if args.json:
        print(json.dumps(results if len(results) > 1 else results[0], ensure_ascii=False, indent=2))
    return exit_code


def command_search(args: argparse.Namespace) -> int:
    root = Path(args.root).expanduser() if args.root else default_root()
    paths = collection_paths(root, args.collection)
    results: list[dict[str, Any]] = []
    for collection_name, collection_dir in paths:
        results.extend(
            search_collection(
                collection_name,
                collection_dir,
                args.query,
                args.limit,
                args.snippet_width,
            )
        )
    results.sort(key=lambda item: item["captured_at"], reverse=True)
    results.sort(key=lambda item: item["rank"])
    results = results[: args.limit]

    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
    else:
        if not results:
            print("本地调研资料中没有匹配结果。")
            return 1
        for index, result in enumerate(results, start=1):
            print(f"{index}. {result['title']} [{result['collection']}]")
            if result["section"]:
                print(f"   章节：{result['section']}")
            print(f"   来源：{result['source_url']}")
            print(f"   路径：{result['path']}")
            print(f"   命中：{result['snippet']}")
    return 0 if results else 1


def command_show(args: argparse.Namespace) -> int:
    root = Path(args.root).expanduser() if args.root else default_root()
    paths = collection_paths(root, args.collection)
    found: Optional[tuple[str, dict[str, Any]]] = None
    for collection_name, collection_dir in paths:
        row = find_source(collection_dir, args.source_id)
        if row:
            found = (collection_name, row)
            break
    if not found:
        print(f"未找到来源：{args.source_id}", file=sys.stderr)
        return 1

    collection_name, row = found
    note_path = Path(row["note_path"])
    if args.content:
        if not note_path.exists():
            print(f"本地笔记不存在：{note_path}", file=sys.stderr)
            return 1
        print(note_path.read_text(encoding="utf-8"), end="")
        return 0

    meta_path = Path(row["meta_path"])
    metadata: dict[str, Any] = {}
    if meta_path.exists():
        try:
            metadata = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            metadata = {}
    payload = {
        "collection": collection_name,
        "source": row,
        "metadata": metadata,
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"{row['title']} [{collection_name}]")
        print(f"source_id：{row['source_id']}")
        print(f"来源 URL：{row['source_url']}")
        print(f"采集时间：{row['captured_at']}")
        print(f"状态：{row['status']}")
        print(f"路由：{row['extractor']}")
        if metadata.get("format"):
            print(f"格式：{metadata['format']}")
        if metadata.get("original_file"):
            print(f"原始文件：{metadata['original_file']}")
        print(f"路径：{note_path}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "把网页采集到本地调研资料库，并在不调用云端 API 的前提下检索资料。"
        )
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {VERSION}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    doctor = subparsers.add_parser("doctor", help="检查本地依赖")
    doctor.add_argument("--root", help="资料库根目录（默认 LOCAL_RESEARCH_HOME 或 ~/Research）")
    doctor.add_argument("--json", action="store_true", help="输出 JSON")
    doctor.set_defaults(func=command_doctor)

    capture = subparsers.add_parser("capture", help="采集网页或下载 PDF、Office 等文件")
    capture.add_argument("urls", nargs="+", help="需要采集的网页或文件 URL")
    capture.add_argument("--collection", required=True, help="collection 名称")
    capture.add_argument("--root", help="资料库根目录")
    capture.add_argument(
        "--engine",
        choices=["auto", "native", "defuddle", "builtin", "crawl4ai", "wechat"],
        default="auto",
        help="采集引擎（默认 auto）",
    )
    capture.add_argument(
        "--refresh",
        choices=["reuse", "check"],
        default="reuse",
        help="复用已有本地资料，或重新检查来源是否更新",
    )
    capture.add_argument("--save-html", action="store_true", help="可用时保存原始 HTML")
    capture.add_argument("--snapshot", action="store_true", help="保存 SingleFile 快照")
    capture.add_argument(
        "--snapshot-wait-ms",
        type=int,
        default=0,
        help="SingleFile 额外等待渲染的毫秒数",
    )
    capture.add_argument("--no-images", action="store_true", help="保留远程图片 URL，不下载到本地")
    capture.add_argument(
        "--max-images",
        type=int,
        default=DEFAULT_MAX_IMAGES,
        help="最多下载到本地的图片数量",
    )
    capture.add_argument("--timeout", type=int, default=30, help="页面请求超时秒数")
    capture.add_argument("--image-timeout", type=int, default=15, help="图片请求超时秒数")
    capture.add_argument("--browser-profile", help="可选的 Crawl4AI 浏览器 Profile 名称")
    capture.add_argument("--json", action="store_true", help="输出 JSON")
    capture.set_defaults(func=command_capture)

    search = subparsers.add_parser("search", help="检索本地资料库")
    search.add_argument("query", help="关键词或短语")
    search.add_argument("--collection", help="只检索一个 collection")
    search.add_argument("--root", help="资料库根目录")
    search.add_argument("--limit", type=int, default=8, help="最多返回的结果数")
    search.add_argument(
        "--snippet-width",
        type=int,
        default=420,
        help="片段最大宽度",
    )
    search.add_argument("--json", action="store_true", help="输出 JSON")
    search.set_defaults(func=command_search)

    show = subparsers.add_parser("show", help="查看已采集来源的元数据或正文")
    show.add_argument("source_id", help="稳定的 source_id")
    show.add_argument("--collection", help="只检索一个 collection")
    show.add_argument("--root", help="资料库根目录")
    show.add_argument("--content", action="store_true", help="输出 Markdown 笔记正文")
    show.add_argument("--json", action="store_true", help="输出 JSON")
    show.set_defaults(func=command_show)

    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
