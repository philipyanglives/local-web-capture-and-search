# 本地网页采集与检索

`local-web-capture-and-search` 帮你把市场调研会用到的网页、微信公众号文章、PDF、Office 文档、电子书和表格，变成一套留在本机、可以反复检索的资料库。

它解决的不是“如何再总结一次网页”，而是：**资料只收集一次，后续调研、比较和写作都先复用已有证据，少重新翻网页，少重复把整篇内容塞进 Agent 上下文。**

## 为什么值得用

- **省时间**：同类问题不用重新打开十几篇网页或报告，直接搜索本地资料和命中章节。
- **省 Token**：Agent 先读取检索片段，而不是每次重新读取整页 HTML 或整篇文档。
- **找得到**：SQLite FTS5 trigram 索引支持中文子串检索，微信公众号、公告和中文报告也能搜。
- **可追溯**：每份资料保留原始 URL、抓取时间、正文、原始文件和内容哈希，方便写报告和复核。
- **网页和文档一起管**：HTML、微信公众号、PDF、Word、Excel、PPT、ODT、EPUB、OFD、CSV、JSON、RTF 进入同一套资料结构。
- **私有资料不外传**：采集、解析、索引和检索都在本机完成，不调用云端阅读器或抓取 API。
- **不会因为解析失败丢资料**：支持格式会生成 Markdown；暂不支持的格式直接下载 `original.<扩展名>` 并标记为 `partial`。

## 什么时候用

- 做市场调研、竞品分析或行业研究前，收集一批网页、公众号、PDF 报告和表格。
- 你看到一篇长文或一份报告，判断以后还会回来查。
- 同类资料会反复比较，或者需要保留来源和版本给报告引用。
- 你希望 Agent 在新调研前先查本地已有证据，只对缺口再联网补充。
- 希望在断网或页面失效后仍能查看已保存的资料。

## 什么时候不用

- 只是临时读一个页面并马上回答，确定不会复用。
- 需要搜索发现新页面；本技能负责收录已知 URL，不替代全网搜索。
- 需要企业知识库、多人权限、审批流程或复杂 RAG 平台。
- 需要绕过登录、付费墙或访问控制。

## 和其他技能的区别

- **不是网页摘要器**：摘要会丢信息，它保存可追溯的原始资料和可检索正文。
- **不是单站点阅读器**：网页、公众号、PDF、Office、电子书和结构化数据统一归档。
- **不是普通剪藏工具**：除了 Markdown，还包括图片本地化、去重、刷新检查、版本历史、原始文件和全文检索。
- **不是通用知识库平台**：范围更聚焦，专门解决“把外部调研资料变成可复用本地证据”。

## 支持的常见格式

| 格式 | 处理方式 |
|---|---|
| HTML、Markdown、纯文本 | 提取正文；HTML 图片可下载到本地 |
| PDF | 提取文本层并保留 `original.pdf`；扫描件保留原文件并标记 `partial` |
| DOCX/DOCM/DOC、XLSX/XLSM/XLS、PPTX/PPTM/PPT | 转成可检索 Markdown；旧版 Office 优先使用本地 LibreOffice |
| ODT/ODS/ODP | 内置解析并保留原始文件 |
| EPUB、OFD | 内置提取章节或文本对象并保留原始文件 |
| CSV/TSV、JSON/JSONL、XML、YAML、TOML、SQL、TXT、MD、RTF | 转成表格或结构化文本并保留原始文件 |
| 图片、压缩包及其他未解析格式 | 直接下载原始文件，生成占位笔记并标记 `partial` |

## 安装

macOS / Linux：

```bash
git clone https://github.com/philipyanglives/local-web-capture-and-search.git \
  ~/.codex/skills/local-web-capture-and-search
```

Windows PowerShell：

```powershell
git clone https://github.com/philipyanglives/local-web-capture-and-search.git `
  "$env:USERPROFILE\.codex\skills\local-web-capture-and-search"
```

安装后重新打开 Codex 会话，即可通过 `$local-web-capture-and-search` 使用。

## 快速开始

查看当前机器能处理哪些格式：

```bash
python3 ~/.codex/skills/local-web-capture-and-search/scripts/research.py doctor
```

采集网页或文件：

```bash
python3 ~/.codex/skills/local-web-capture-and-search/scripts/research.py capture \
  "https://example.com/report.pdf" \
  --collection market-a
```

检查来源是否更新：

```bash
python3 ~/.codex/skills/local-web-capture-and-search/scripts/research.py capture \
  "https://example.com/report.pdf" \
  --collection market-a \
  --refresh check
```

从本地资料中找证据：

```bash
python3 ~/.codex/skills/local-web-capture-and-search/scripts/research.py search \
  "价格策略" \
  --collection market-a
```

查看一份资料的来源与文件位置：

```bash
python3 ~/.codex/skills/local-web-capture-and-search/scripts/research.py show SOURCE_ID \
  --collection market-a
```

默认资料库位于 `~/Research`。可以通过 `LOCAL_RESEARCH_HOME` 或 `--root` 修改。

## 可选的本地增强

核心 CLI 只依赖 Python 标准库和 SQLite。以下工具用于增强特定场景，技能不会自动安装：

```bash
# 更稳定的 HTML 转 Markdown
npm install -g defuddle

# JavaScript 页面渲染与批量抓取后备
pip install crawl4ai
crawl4ai-setup

# 可选的高保真网页快照
npm install -g single-file-cli
```

PDF 会按环境自动选择本地引擎：PyMuPDF、pdfplumber、`pdftotext` 或 macOS PDFKit。旧版 Office 可使用本机 LibreOffice。

## 资料库结构

```text
<root>/<collection>/
├── index.sqlite
└── sources/<source-id>/
    ├── note.md
    ├── meta.json
    ├── original.<ext>    # 文件类来源的原始下载
    ├── assets/
    ├── raw.html          # 可选原始 HTML
    ├── snapshot.html     # 可选 SingleFile 快照
    └── history/          # 内容变化时保留的历史版本
```

## 当前边界

- 扫描版 PDF 会保留原始文件，但不会自动完成图片 OCR。
- 需要登录的网站应使用专用本地浏览器 Profile，不要把 Cookie 或凭据写入资料库。
- `partial` 表示原文件已保存，但正文解析可能不完整；不会被当作完整文本资料。
- 任何缺失能力都会明确报告，不会自动回退到云端服务。

更完整的规则见 [SKILL.md](./SKILL.md) 和 `references/` 目录。
