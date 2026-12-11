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
  assert.match(markup, /Could not read this page directly \(HTTP 403, site restricts automated access\)<\/summary>/);
  assert.match(markup, /Public search can help fill in details/);
  assert.match(markup, /upload a PDF or screenshot/);
  assert.doesNotMatch(markup, /Verbose HTTP error|Try a public API/);
});
