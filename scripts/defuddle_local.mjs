#!/usr/bin/env node
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";

const nodeModules = process.env.LOCAL_RESEARCH_NODE_MODULES;
if (!nodeModules) {
  throw new Error("LOCAL_RESEARCH_NODE_MODULES is not set");
}

const requireFromDefuddle = createRequire(
  path.join(nodeModules, "defuddle", "package.json"),
);
const { parseHTML } = requireFromDefuddle("linkedom");
const { Defuddle } = await import(
  pathToFileURL(path.join(nodeModules, "defuddle", "dist", "node.js")).href
);

const rawHtml = fs.readFileSync(0, "utf8");
const { document } = parseHTML(rawHtml);
const result = await Defuddle(document, undefined, {
  markdown: true,
  separateMarkdown: true,
  useAsync: false,
});

process.stdout.write(
  JSON.stringify({
    title: result.title,
    description: result.description,
    author: result.author,
    published: result.published,
    language: result.language,
    site: result.site,
    image: result.image,
    contentMarkdown: result.contentMarkdown,
    content: result.content,
  }),
);
