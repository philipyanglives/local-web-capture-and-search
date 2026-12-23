# 本地网页采集与检索

`local-web-capture-and-search` 是一个面向 Codex 的本地调研技能：把网页保存为可追溯的 Markdown 资料，下载图片，建立 SQLite FTS5 索引，并在后续调研时先检索本地证据。

整个采集与检索链路严格在本机运行，不调用 `r.jina.ai`、`s.jina.ai`、Firecrawl 或其他云端抓取 API。

## 主要功能

- 把 URL 采集为干净的 Markdown 笔记、元数据和本地资源
- 支持原生 `text/markdown` 协商、内置 HTML 抽取和本地 Defuddle
- 支持本地 Crawl4AI 作为 JavaScript 页面后备和批量抓取入口
- 针对微信公众号文章使用专用正文定位和常见噪音清理
- 默认复用已有本地资料，避免重复浏览和重复消耗上下文
- 使用 `--refresh check` 检查更新，并保留历史版本
- 使用内容哈希去重，图片按内容寻址保存
- 使用 SQLite FTS5 trigram 索引支持中文子串检索
- 可选用 SingleFile CLI 保存高保真整页证据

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

检查本地环境：

```bash
python3 ~/.codex/skills/local-web-capture-and-search/scripts/research.py doctor
```

采集网页：

```bash
python3 ~/.codex/skills/local-web-capture-and-search/scripts/research.py capture \
  "https://example.com/article" \
  --collection market-a
```

重新检查页面是否更新：

```bash
python3 ~/.codex/skills/local-web-capture-and-search/scripts/research.py capture \
  "https://example.com/article" \
  --collection market-a \
  --refresh check
```

检索本地资料：

```bash
python3 ~/.codex/skills/local-web-capture-and-search/scripts/research.py search \
  "价格策略" \
  --collection market-a
```

查看来源元数据：

```bash
python3 ~/.codex/skills/local-web-capture-and-search/scripts/research.py show SOURCE_ID \
  --collection market-a
```

默认资料库位于 `~/Research`。可以通过 `LOCAL_RESEARCH_HOME` 环境变量或 `--root` 参数修改。

## 可选的本地适配器

核心 CLI 只依赖 Python 标准库和 SQLite。以下工具用于增强特定场景，技能不会自动安装它们：

```bash
# 推荐的 HTML 转 Markdown 抽取器
npm install -g defuddle

# 本地 JavaScript 渲染与批量抓取后备
pip install crawl4ai
crawl4ai-setup

# 可选的高保真整页快照
npm install -g single-file-cli
```

再次运行 `doctor` 可以查看实际安装与就绪状态。

## 资料库结构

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

## 当前边界

- v0.1 暂不转换 PDF 和 Office 文档
- 需要登录的网站应使用本地浏览器 Profile，不要把 Cookie 或凭据写入资料库
- `failed` 和 `partial` 采集不会被当作完整资料
- 所有缺失能力都明确报告，不会自动回退到云端服务

更完整的规则见 [SKILL.md](./SKILL.md) 和 `references/` 目录。
