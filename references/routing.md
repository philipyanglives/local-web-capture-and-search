# 本地路由与失败处理规则

CLI 是本地控制层，不调用托管阅读器、搜索 API 或云端抓取服务。

## 自动路由顺序

`--engine auto` 按以下顺序执行：

1. 由本地进程请求 URL，同时声明 `Accept: text/markdown` 与 HTML 备选类型。
2. 如果服务器返回 Markdown 或明显的 Markdown 风格纯文本，保存为 `native_markdown`。
3. 如果返回 HTML，优先使用本地 Defuddle；未安装时使用内置 HTML 抽取器。
4. 如果返回 PDF、Office、ODT、EPUB、OFD、CSV、JSON 等文件，先保存 `original.<扩展名>`，再用对应的本地解析器生成 Markdown。
5. 对微信公众号域名优先定位专用正文根节点，并清理常见公众号噪音。
6. 如果网页结果为 `partial` 或 `failed`，且本地 Crawl4AI（`crwl`）可用，再尝试 Crawl4AI，并保留本地质量更好的结果。
7. 文件格式无法自动提取时保留原文件并标记 `partial`，不直接失败。仍无可用内容时返回 `failed`，同时记录尝试过的路由和错误。绝不进行云端回退。

显式引擎选项：

| 引擎 | 行为 |
|---|---|
| `auto` | 使用上面的本地路由链。 |
| `native` | 只接受原生 Markdown 风格响应，不解析 HTML。 |
| `defuddle` | 必须使用本地 `defuddle`；未安装时明确失败。 |
| `builtin` | 只使用内置零依赖抽取器。 |
| `crawl4ai` | 直接使用本地 `crwl`，适合 JavaScript 较重的页面。 |
| `wechat` | 只接受微信公众号文章 URL，并使用专用本地路径。 |

## 质量状态

- `ok`：已提取足够的本地正文。
- `partial`：有内容，但篇幅较短、像 JavaScript/验证壳，或仅来自受限来源。
- `failed`：没有提取到可用正文。不得创建伪装成成功采集的笔记。

状态是给 Agent 的信号，不能替代人工检查。用户需要基于网页做事实判断时，应检查命中的章节并说明不确定性。

## 刷新与去重规则

- `--refresh reuse` 是默认值；规范化 URL 已建立索引时不再联网。
- `--refresh check` 会重新请求页面并比较清洗后的内容哈希。内容变化时，旧笔记和元数据保存在 `history/`，当前笔记被替换。
- `--refresh check` 返回 `cached: true`，表示已重新检查且内容哈希未变化。
- `--save-html` 会保存本地直接抓取到的原始 HTML，适合排查正文抽取错误。

## 可选的本地适配器

技能不得自动安装以下组件：

- Defuddle：`npm install -g defuddle`，推荐的 HTML 转 Markdown 抽取器。适配器通过 Node API 调用并强制设置 `useAsync: false`，以禁用第三方异步抽取器。若安装在自定义目录，可将 `LOCAL_RESEARCH_NODE_MODULES` 设为包含 `defuddle` 包的目录。
- Crawl4AI：`pip install crawl4ai && crawl4ai-setup`，本地 Playwright 浏览器后备和批量抓取工具。
- SingleFile CLI：`npm install -g single-file-cli`，可选的高保真整页快照工具。

可选适配器已安装但执行失败时，把错误保留在 `attempts` 和 `warnings` 中，不要寻找托管替代服务。

## 常见诊断

| 现象 | 本地处理 |
|---|---|
| `Unsupported content type` | 检查 URL 是否为 PDF 或 Office 文件；v0.1 尚未转换这类文件。 |
| 结果 `partial` 且只有 JavaScript 壳 | 安装或启用本地 Crawl4AI 后重试，或使用该站点专用的本地登录 Profile。 |
| 扫描版 PDF 没有正文 | 原始 PDF 已保存；在 `doctor` 确认 PDF 引擎后，需要本地 OCR 才能建立全文索引。 |
| 旧版 DOC/XLS/PPT 无法解析 | 安装 LibreOffice 后重试；你也可以直接使用已保存的原始文件。 |
| 图片或未知格式为 `partial` | 这是设计行为：原文件已经下载，当前版本不自动做图片 OCR 或未知格式解析。 |
| 微信公众号标题缺失或正文很短 | 使用 `--engine wechat` 重试；页面被拦截时改用本地浏览器 Profile，不要调用托管 API。 |
| 网站需要登录 | 使用该站点专用的本地浏览器 Profile，并把凭据放在资料库之外。 |
| Defuddle 未安装 | 使用内置抽取器，或在用户同意后本地安装 Defuddle。 |
| 快照缺失 | 采集仍可成功；快照是可选证据，不是主要文本笔记。 |
