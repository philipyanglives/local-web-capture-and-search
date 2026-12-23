# 平台与特殊内容适配

## 微信公众号

CLI 能识别 `mp.weixin.qq.com` 和 `weixin.qq.com`。使用内置路径时，会优先定位文章正文根节点（`js_content` 或 `rich_media_content`），移除常见页尾/分享噪音，并把正文图片下载到本地。

使用方式：

```bash
python3 ~/.codex/skills/local-web-capture-and-search/scripts/research.py capture \
  "https://mp.weixin.qq.com/s/..." \
  --collection market-a \
  --engine wechat
```

如果直接抓取被拦截，使用 Crawl4AI 或其他本地浏览器工具配合专用 Profile。不得切换到 Jina、Firecrawl 或其他托管阅读器，也不得把被拦截文章描述为已归档。

## JavaScript 较重的页面与 SPA

内置抽取器只执行静态 HTTP 请求。JavaScript 空壳必须被视为 `partial` 或 `failed`，不能当成正常文章。

本地 Crawl4AI 可用时，`auto` 可以使用 `crwl` 重试并选择质量更好的本地结果。登录页面使用显式本地浏览器 Profile：

```bash
python3 ~/.codex/skills/local-web-capture-and-search/scripts/research.py capture \
  "https://example.com/app/article" \
  --collection market-a \
  --engine crawl4ai \
  --browser-profile research-site-a
```

浏览器 Profile 必须与资料库分开保存，不得提交到版本库。

## PDF 与 Office 文档

版本 0.1 的核心 CLI 尚未包含 PDF/Office 转换。遇到不支持的内容类型时会明确失败，不会把文档发送到云端服务。PDF/Office 支持属于后续可选本地适配器决策。

## 高保真证据快照

`--snapshot` 可选择调用本地 SingleFile CLI，在 Markdown 笔记旁写入 `snapshot.html` 与 SingleFile manifest。视觉布局、证据保全或离线还原很重要时，快照会很有用。

```bash
python3 ~/.codex/skills/local-web-capture-and-search/scripts/research.py capture \
  "https://example.com/report" \
  --collection market-a \
  --snapshot
```

SingleFile 是可选组件，生成的文件可能很大，不应默认对每个 URL 开启。CLI 不使用 SingleFile 的公开时间戳证明功能，因为该功能会把哈希发送到外部服务。

## 社交平台与登录站点

不得把 Cookie 或凭据写入 `meta.json`、Markdown frontmatter 或资料库根目录。网站确有合法登录要求时，优先使用专用本地浏览器 Profile。遵守访问控制和网站条款；允许采集失败，不得用托管服务绕过访问限制。
