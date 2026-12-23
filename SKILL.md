---
name: local-web-capture-and-search
description: "将网页采集为可检索的本地调研资料库，并在再次浏览前检索已保存证据。适用于市场调研资料收集、URL 转 Markdown 归档、安全去重刷新、本地全文检索，以及微信公众号、动态页面和登录页面的本地采集。严格本地运行，不调用任何云端阅读、搜索或抓取 API。"
---

# 本地网页采集与检索

使用技能自带 CLI 建立并查询本地资料库。资料库本身就是成果：一次采集、保留来源、按章节建立索引，之后只检索相关片段。

## 强制边界

- 采集、正文抽取、索引和检索都必须在本机完成。
- 禁止调用 `r.jina.ai`、`s.jina.ai`、`md.genedai.me`、Firecrawl、托管版 Crawl4AI 或其他云端抓取 API。
- 可选适配器只能是本地可执行程序或本地容器。本地适配器失败时，不得增加云端回退。
- 不得擅自安装缺失的适配器。将其视为能力缺口，并把 `doctor` 给出的本地安装提示告知用户。
- 不得把 Cookie、凭据、浏览器 Profile 或访问令牌写入资料库元数据。

## 命令入口

使用以下命令运行技能：

```bash
python3 ~/.codex/skills/local-web-capture-and-search/scripts/research.py <command>
```

通过 `$LOCAL_RESEARCH_HOME` 或 `--root` 指定资料库根目录。两者都未设置时，默认使用 `~/Research`。

## 工作流

### 1. 先检索已有资料

再次浏览某个主题之前，先检索本地资料库：

```bash
python3 ~/.codex/skills/local-web-capture-and-search/scripts/research.py search "检索词" --collection market-a
```

检索结果会返回命中的章节、片段、来源 ID 和本地笔记路径。先读取片段；只有用户要求全文，或片段不足以支撑判断时，才读取笔记中的相关行范围。除非确有需要，不要把整篇笔记放进上下文。

引用时应同时包含本地文件路径和原始来源 URL。

### 2. 只采集缺失或过期的来源

每个调研项目使用一个 collection：

```bash
python3 ~/.codex/skills/local-web-capture-and-search/scripts/research.py capture \
  "https://example.com/article" \
  --collection market-a
```

默认的 `--refresh reuse` 会直接返回已有本地资料，不再次联网。需要检查更新时使用 `--refresh check`：

```bash
python3 ~/.codex/skills/local-web-capture-and-search/scripts/research.py capture \
  "https://example.com/article" \
  --collection market-a \
  --refresh check
```

CLI 会写入 Markdown 笔记、元数据、可选本地图片和 SQLite FTS5 索引，只返回路径与状态，不把完整正文直接塞入上下文。

### 3. 路由失败时检查本地能力

诊断 `partial` 或 `failed` 采集之前，先运行：

```bash
python3 ~/.codex/skills/local-web-capture-and-search/scripts/research.py doctor
```

`auto` 路由会先使用本地原生 Markdown 响应，再尝试本地 HTML 抽取器和内置抽取器。如果结果较弱且本地 Crawl4AI 可用，会再尝试本地浏览器运行时。CLI 绝不回退到托管服务。

选择引擎、理解 `partial`/`failed` 或诊断后备路由时，阅读 [references/routing.md](./references/routing.md)。

### 4. 检查与汇报

使用 `show` 查看元数据，默认不输出正文：

```bash
python3 ~/.codex/skills/local-web-capture-and-search/scripts/research.py show SOURCE_ID --collection market-a
```

只有在用户明确需要正文时，才使用 `show --content`。

汇报采集结果时至少包含：

- `status`：`ok`、`partial` 或 `failed`
- 本地笔记路径
- 原始来源 URL
- 抽取器/路由与所有警告
- 本次是复用缓存还是重新检查

不得把 `partial` 或 `failed` 描述为完整采集。保留警告并说明缺失内容。

## 资料库结构

归档结构和索引由 CLI 管理：

```text
<root>/<collection>/
├── index.sqlite
└── sources/<source-id>/
    ├── note.md
    ├── meta.json
    ├── assets/
    ├── raw.html          # 可选原始 HTML
    ├── snapshot.html     # 可选 SingleFile 快照
    └── history/          # 内容变化时保留的历史版本
```

引用来源时不要手工修改 `meta.json`、文件名或资源路径。需要修改或排查资料格式时，先阅读 [references/archive-schema.md](./references/archive-schema.md)。

## 平台与引擎说明

- 处理微信公众号、动态页面、登录页面或 PDF/Office 内容时，阅读 [references/platform-adapters.md](./references/platform-adapters.md)。
- 默认保持 `auto` 路由简单。只有在用户指定本地后端或诊断需要时，才显式设置 `--engine`。
- `--snapshot` 在本地 SingleFile 可用时生成高保真证据快照。该项可选且可能占用大量空间，不应默认开启。
- 不得因为命令退出码为 0 就认定网页采集成功。必须检查返回的采集状态与警告。
