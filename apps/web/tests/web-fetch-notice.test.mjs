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

function loadStreamingTurn() {
  const streamingSource = readFileSync(new URL("../src/components/chat/streaming-turn.tsx", import.meta.url), "utf8");
  const { outputText } = ts.transpileModule(streamingSource, {
    compilerOptions: { jsx: ts.JsxEmit.ReactJSX, module: ts.ModuleKind.CommonJS },
  });
  const streaming = { exports: {} };
  const require = createRequire(import.meta.url);
  const dependencies = {
    "./message": {
      AssistantModelBadge: ({ name }) => createElement("h2", null, name),
      RichText: ({ text }) => createElement("p", null, text),
      Sources: () => null,
    },
    "./web-fetch-notice": component.exports,
  };
  new Function("require", "module", "exports", outputText)(
    (name) => dependencies[name] ?? require(name), streaming, streaming.exports,
  );
  return streaming.exports;
}

const { createStreamingResponse, StreamingTurn } = loadStreamingTurn();

function renderTurn(response, overrides = {}) {
  return renderToStaticMarkup(createElement(StreamingTurn, {
    content: "Read this page", files: [], options: {}, response, stopping: false,
    onUpdate() {},
    ...overrides,
  }));
}

test("renders only a single status line until an ordinary reply finishes", () => {
  const response = createStreamingResponse(null);
  const pending = renderTurn(response, { webFetchFailures: [] });
  assert.match(pending, /<p role="status"[^>]*>Thinking…<\/p>/);
  assert.equal(pending.match(/role="status"/g).length, 1);
  assert.doesNotMatch(pending, /<details\b|<summary\b/);

  response.append("Here is the answer.");
  response.publish({ stageLabel: "Thinking…" });
  const streaming = renderTurn(response);
  assert.match(streaming, /<p role="status"[^>]*>Responding…<\/p>/);
  assert.doesNotMatch(streaming, /<details\b|<summary\b/);

  response.publish({ finished: true });
  const complete = renderTurn(response);
  assert.match(complete, /Here is the answer\./);
  assert.doesNotMatch(complete, /role="status"|<details\b|<summary\b/);
});

test("places fetch failures inside the active assistant article before the first text delta", () => {
  const response = createStreamingResponse(null);
  response.publish({ model_name: "Test model" });
  const markup = renderTurn(response, {
    webFetchFailures: [
      { url: "https://example.org/", status_code: 403, error_type: "blocked" },
      { url: "https://example.net/", status_code: null, error_type: "timeout", reason: "The connection timed out.", suggested_next_step: "Try another source." },
    ],
  });
  const articles = markup.match(/<article\b[^>]*>.*?<\/article>/g);
  assert.equal(articles.length, 2);
  assert.doesNotMatch(articles[0], /HTTP 403/);
  assert.match(articles[1], /<h2>Test model<\/h2>.*<details[^>]*>.*HTTP 403.*Thinking…/);
  assert.match(articles[1], /<summary[^>]*>.*Direct page access is unavailable<\/summary>.*The connection timed out\. Try another source\./);
  assert.equal(markup.match(/<details\b/g).length, 2);
  assert.doesNotMatch(markup, /<details[^>]*\bopen(?:=|[\s>])/);
  assert.equal(markup.match(/HTTP 403/g).length, 1);
});

test("shows collapsed details when document generation is retried", () => {
  const response = createStreamingResponse(null);
  response.publish({ documentRetry: "The first attempt did not produce a document." });
  const markup = renderTurn(response);
  assert.match(markup, /<details[^>]*>.*<summary[^>]*>Document generation retried<\/summary>.*The first attempt did not produce a document\./);
  assert.doesNotMatch(markup, /<details[^>]*\bopen(?:=|[\s>])/);
});

test("routes notices through the active card and the matching saved assistant article", () => {
  const page = readFileSync(new URL("../src/app/page.tsx", import.meta.url), "utf8");
  assert.match(page, /<StreamingTurn \{\.\.\.turn\} webFetchFailures=\{notices\?\.failures\}/);
  assert.match(page, /<article key=\{message\.id\}[^\n]*>\s*\{message\.role === "assistant" \? <AssistantModelBadge[^]*?\{!turn && message\.role === "assistant" && notices\?\.assistantId === message\.id && \(\s*<div[^\n]*><WebFetchNoticeList failures=\{notices\.failures\}/);
  assert.equal(page.match(/<WebFetchNoticeList\b/g).length, 1);
  assert.doesNotMatch(page, /<ThoughtProcess\b/);
  assert.match(page, /failures\.some\(\(\{ url \}\) => url === event\.url\)/);
});
