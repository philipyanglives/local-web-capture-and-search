---
name: local-web-capture-and-search
description: "把网页、微信公众号文章、PDF、Word、Excel、PPT、电子书和表格等调研资料保存成可反复检索的本地资料库，让 Agent 下次先查已有证据，不必重新打开网页或反复把整篇内容塞进上下文。适合市场调研资料收集、多来源比较、长期资料沉淀、中文检索和保留来源版本的场景。严格本地处理，不调用云端抓取 API。"
---

# 本地网页采集与检索

## 为什么用

- **一次保存，多次复用**：网页、报告和表格只采集一次，之后让 Agent 从本地资料中找证据，减少重复浏览、复制粘贴和上下文浪费。
- **结论随时能回到来源**：每个资料都有原始 URL、抓取时间、正文、原始文件和内容哈希，方便复核与写进调研报告。
- **中文资料能真正搜到**：按章节切分并使用 SQLite FTS5 trigram 索引，适合中文文章、公众号、公告和报告。
- **网页与文档统一管理**：网页、微信公众号、PDF、Office、ODT、EPUB、OFD、CSV、JSON、RTF 等资料进入同一套资料包。
- **私有资料留在本机**：不上传云端阅读器，不调用托管抓取 API；没有可用解析器时直接保存原始文件。

## 什么时候用

- 做市场调研前收集文章、公众号、白皮书、PDF、表格和演示文稿。
- 同一篇资料以后可能反复查询、比较多个来源、写报告或向 Agent 追问。
- 希望 Agent 在新调研开始前先查已有本地证据，缺口明确后再联网补充。
- 需要保留来源、发布时间、抓取时间和版本差异，便于报告引用。
- 希望资料能离线回看，并且中文关键词可以检索。

## 什么时候不用

- 只需要临时读一眼网页并立即回答，确定不会复用。
- 需要搜索发现全新页面；本技能负责把已知 URL 收进资料库，不替代全网搜索。
- 需要企业知识库、权限管理、多人协作或复杂向量数据库。
- 需要绕过登录、付费墙或访问控制。

## 和其他技能的区别

- 不是单纯网页摘要器：它保存原始证据和可检索正文，不只保存一次性的总结。
- 不是单站点阅读器：网页、公众号、文档、表格和电子书进入同一个资料库。
- 不是剪藏插件：除了 Markdown，还包含去重、版本历史、原始文件、本地索引和后续检索。
- 不是通用知识库平台：专注“把网页与常见文档变成可复用调研资料”这一条本地工作流。

## 强制边界

- 采集、解析、索引和检索都在本机完成。
- 禁止调用 `r.jina.ai`、`s.jina.ai`、`md.genedai.me`、Firecrawl、托管版 Crawl4AI 或其他云端抓取 API。
- 本地适配器失败时不增加云端回退；无法提取正文时保留原始文件并明确标记。
- 不得自动安装可选适配器；需要安装时把 `doctor` 的提示告知用户。
- 不得把 Cookie、凭据、浏览器 Profile 或访问令牌写入资料库。

## 命令入口

```bash
python3 ~/.codex/skills/local-web-capture-and-search/scripts/research.py <command>
```

通过 `$LOCAL_RESEARCH_HOME` 或 `--root` 修改资料库根目录；默认是 `~/Research`。

## 工作流

### 1. 先查已有资料

再次浏览同一主题前，先检索本地资料库：

```bash
python3 ~/.codex/skills/local-web-capture-and-search/scripts/research.py search \
  "检索词" \
  --collection market-a
```

检索返回命中章节、片段、来源 ID 和本地笔记路径。先用片段回答问题；片段不足时再读取相关行范围，不要把整篇笔记都放进上下文。

### 2. 补采缺失资料

每个调研项目使用一个 collection。网页和文件 URL 都使用同一条命令：

```bash
python3 ~/.codex/skills/local-web-capture-and-search/scripts/research.py capture \
  "https://example.com/report.pdf" \
  --collection market-a
```

默认 `--refresh reuse` 直接复用已有资料。需要检查更新时使用：

```bash
python3 ~/.codex/skills/local-web-capture-and-search/scripts/research.py capture \
  "https://example.com/report.pdf" \
  --collection market-a \
  --refresh check
```

文件类来源会保存 `original.<扩展名>`。能解析的格式会同时生成可检索的 `note.md`；无法解析的格式仍会下载原文件，并标记为 `partial`，不会直接丢弃。

### 3. 检查本地能力

遇到扫描版 PDF、旧版 Office、动态页面或解析失败时，先运行：

```bash
python3 ~/.codex/skills/local-web-capture-and-search/scripts/research.py doctor
```

`doctor` 会显示 PDF 引擎、Office/ODF 解析器、旧版 Office 转换器以及可选浏览器适配器的实际状态。

### 4. 查看与汇报

查看元数据而不输出正文：

```bash
python3 ~/.codex/skills/local-web-capture-and-search/scripts/research.py show \
  SOURCE_ID \
  --collection market-a
```

需要正文时使用 `show --content`。汇报采集时必须包含：

- 状态：`ok`、`partial` 或 `failed`
- 本地笔记路径与原始文件路径（如有）
- 原始来源 URL
- 格式、抽取路由与警告
- 本次是复用缓存还是重新检查

不要把 `partial` 或 `failed` 描述为完整资料。扫描版 PDF 会保留原文件，但在完成 OCR 前不会假装正文已经完整提取。

## 支持的常见格式

| 格式 | 本地行为 |
|---|---|
| HTML、Markdown、纯文本 | 提取正文；HTML 图片可下载到本地 |
| PDF | 优先提取文本层并保留 `original.pdf`；扫描件保留原文件并标记 `partial` |
| DOCX/DOCM/DOC、XLSX/XLSM/XLS、PPTX/PPTM/PPT | 转成可检索 Markdown 并保留原始文件；旧版 Office 使用本地 LibreOffice |
| ODT/ODS/ODP | 内置解析并保留原始文件 |
| EPUB、OFD | 内置提取章节或文本对象，并保留原始文件 |
| CSV/TSV、JSON/JSONL、XML、YAML、TOML、SQL | 转成表格或结构化文本并保留原始文件 |
| RTF | 优先使用本机转换器并保留原始文件 |
| 图片、压缩包及其他未解析格式 | 直接下载原始文件，标记 `partial` |

## 资料库结构

```text
<root>/<collection>/
├── index.sqlite
└── sources/<source-id>/
    ├── note.md
    ├── meta.json
    ├── original.<ext>    # 文件类来源的原始下载
    ├── assets/
    ├── raw.html          # 可选
    ├── snapshot.html     # 可选 SingleFile 快照
    └── history/          # 内容变化时保留的历史版本
```

引用来源时不要手工修改 `meta.json`、文件名或资源路径。需要修改或排查资料格式时，先阅读 [references/archive-schema.md](./references/archive-schema.md)。

## 深入说明

- 路由、刷新和失败处理：[references/routing.md](./references/routing.md)
- 资料库字段与索引格式：[references/archive-schema.md](./references/archive-schema.md)
- 微信公众号、动态页面、PDF/Office 与其他格式：[references/platform-adapters.md](./references/platform-adapters.md)
- `--snapshot` 会调用本地 SingleFile 生成高保真网页快照；文件类来源不需要该功能。
