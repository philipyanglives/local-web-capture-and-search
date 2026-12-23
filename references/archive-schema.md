# 本地资料库格式

每个 collection 相互独立：

```text
<root>/<collection>/
├── index.sqlite
└── sources/<source-id>/
    ├── note.md
    ├── meta.json
    ├── original.<ext>
    ├── assets/<sha256-prefix>.<ext>
    ├── raw.html
    ├── snapshot.html
    ├── snapshot.html.manifest.json
    └── history/<capture-id>/{note.md,meta.json}
```

## 身份标识与去重

- `source_id` 是规范化 canonical URL 的 SHA-256 前 12 位十六进制字符；没有 canonical URL 时使用最终 URL。
- `capture_id` 是清洗后 Markdown 内容哈希的前 12 位。
- URL 规范化会移除 `utm_*`、`fbclid`、`gclid` 以及常见的 `ref`/`source` 等跟踪参数。
- 内容哈希用于判断刷新是否真的发生了变化。
- 资源使用内容寻址方式保存在 `assets/`，内容相同时直接复用。

## `note.md`

笔记由精简稳定的 YAML frontmatter 和清洗后的 Markdown 正文组成：

```yaml
---
id: "source-id"
title: "..."
source_url: "https://..."
final_url: "https://..."
canonical_url: "https://..."
captured_at: "2026-12-23T..."
status: "ok"
extractor: "builtin"
format: "PDF 文档"
original_file: "original.pdf"
content_sha256: "..."
---
```

默认会把网页图片下载到 `assets/`，并把 Markdown 链接改写为相对路径。需要保留远程图片 URL 时使用 `--no-images`。PDF、Office、EPUB、OFD、CSV 等文件会保存为同目录下的 `original.<扩展名>`。

## `meta.json`

`meta.json` 是权威的机器可读记录，包含：

- schema 版本、source/capture ID、状态、标题、URL、作者、发布时间、采集时间和语言
- 抽取器路由、警告、路由尝试记录、内容哈希和文本单元数
- 格式名称、原始文件名、原始文件 SHA-256、原始文件大小和内容类型
- 本地资源记录，包括原始 URL、相对路径和 SHA-256
- 是否保存了原始 HTML 或 SingleFile 快照

不得写入密钥、Cookie 或浏览器凭据。

## SQLite 索引

`index.sqlite` 包含：

- `sources`：每个 `source_id` 一条当前记录，包含元数据和 note/meta 路径
- `sections_fts`：按标题切分并使用 FTS5 索引的 Markdown 片段
- `meta`：schema 版本和所选分词器

首选 `trigram` 分词器，因为支持中文子串匹配。本地 SQLite 不支持 `trigram` 时会回退到 `unicode61`。

## 检索契约

检索返回：

- collection 和 source ID
- 标题、原始 URL、采集时间、状态和本地笔记路径
- 命中的标题/章节及长度受限的片段
- 仅用于排序的内部排名

Agent 应先读取片段；需要更多上下文时，再按返回路径读取相关行。片段足以回答问题时，不要把整篇笔记粘贴到对话中。

## 版本历史

`--refresh check` 发现内容哈希变化时，会把旧笔记和元数据复制到 `history/<previous-capture-id>/`。资源继续按内容寻址保存在当前来源目录。如果旧版本有 `original.<扩展名>`，也会一并保留到历史目录。历史笔记中的 `assets/` 链接会改写为 `../../assets/`，确保从历史目录仍可查看。
