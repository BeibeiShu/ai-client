import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import test from "node:test";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import ts from "typescript";

const source = readFileSync(new URL("../src/components/chat/web-fetch-notice.tsx", import.meta.url), "utf8");
const { outputText } = ts.transpileModule(source, {
  compilerOptions: { jsx: ts.JsxEmit.ReactJSX, module: ts.ModuleKind.CommonJS },
});
const component = { exports: {} };
new Function("require", "module", "exports", outputText)(createRequire(import.meta.url), component, component.exports);
const { WebFetchNoticeList } = component.exports;

test("renders a compact 403 notice with collapsed public search and upload guidance", () => {
  const markup = renderToStaticMarkup(createElement(WebFetchNoticeList, {
    failures: [{
      type: "web_fetch_failed",
      url: "https://example.org/profile/Ada-Example",
      status_code: 403,
      error_type: "blocked",
      reason: "Verbose HTTP error",
      suggested_next_step: "Try a public API.",
    }],
  }));

  assert.match(markup, /<details class=/);
  assert.doesNotMatch(markup, /<details[^>]*\bopen(?:=|[\s>])/);
  assert.match(markup, /without a commercial scraping index or proxy and respects site access limits/);
  assert.match(markup, /Direct page access is restricted by the site — using public search instead<\/summary>/);
  assert.doesNotMatch(markup, /<summary\b[^]*?HTTP 403[^]*?<\/summary>/);
  assert.match(markup, /<p class="text-xs">HTTP 403<\/p>/);
  assert.match(markup, /Public search results supplement the answer/);
  assert.match(markup, /upload a PDF or screenshot/);
  assert.doesNotMatch(markup, /Verbose HTTP error|Try a public API/);
});

test("places fetch failures inside the active assistant article before the first text delta", () => {
  const streamingSource = readFileSync(new URL("../src/components/chat/streaming-turn.tsx", import.meta.url), "utf8");
  const { outputText } = ts.transpileModule(streamingSource, {
    compilerOptions: { jsx: ts.JsxEmit.ReactJSX, module: ts.ModuleKind.CommonJS },
  });
  const streaming = { exports: {} };
  const require = createRequire(import.meta.url);
  const dependencies = {
    "./message": {
      AssistantModelBadge: ({ name }) => createElement("h2", null, name),
      Sources: () => null,
    },
    "./web-fetch-notice": component.exports,
  };
  new Function("require", "module", "exports", outputText)(
    (name) => dependencies[name] ?? require(name), streaming, streaming.exports,
  );
  const { createStreamingResponse, StreamingTurn } = streaming.exports;
  const response = createStreamingResponse(null);
  response.publish({ model_name: "Test model" });
  const markup = renderToStaticMarkup(createElement(StreamingTurn, {
    content: "Read this page", files: [], options: {}, response, stopping: false,
    onUpdate() {},
    webFetchFailures: [{ url: "https://example.org/", status_code: 403, error_type: "blocked" }],
  }));
  const articles = markup.match(/<article\b[^>]*>.*?<\/article>/g);
  assert.equal(articles.length, 2);
  assert.doesNotMatch(articles[0], /HTTP 403/);
  assert.match(articles[1], /<h2>Test model<\/h2>.*HTTP 403.*Thought process and retrieval/);
  assert.equal(markup.match(/HTTP 403/g).length, 1);
});

test("routes notices through the active card and the matching saved assistant article", () => {
  const page = readFileSync(new URL("../src/app/page.tsx", import.meta.url), "utf8");
  assert.match(page, /<StreamingTurn \{\.\.\.turn\} webFetchFailures=\{notices\?\.failures\}/);
  assert.match(page, /<article key=\{message\.id\}[^\n]*>\s*\{message\.role === "assistant" \? <AssistantModelBadge[^]*?\{!turn && message\.role === "assistant" && notices\?\.assistantId === message\.id && \(\s*<div[^\n]*><WebFetchNoticeList failures=\{notices\.failures\}/);
  assert.equal(page.match(/<WebFetchNoticeList\b/g).length, 1);
  assert.match(page, /failures\.some\(\(\{ url \}\) => url === event\.url\)/);
});
