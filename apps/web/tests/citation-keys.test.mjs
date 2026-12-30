import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import test from "node:test";
import ts from "typescript";
import { citationKeys } from "../src/components/chat/citation-keys.ts";

function loadSources() {
  const source = readFileSync(new URL("../src/components/chat/message.tsx", import.meta.url), "utf8");
  const { outputText } = ts.transpileModule(source, {
    compilerOptions: { jsx: ts.JsxEmit.ReactJSX, module: ts.ModuleKind.CommonJS },
  });
  const component = { exports: {} };
  const require = createRequire(import.meta.url);
  const dependencies = {
    "@/components/chat/citation-keys": { citationKeys },
    "@/components/chat/markdown-citations": {},
    "@/components/chat/markdown-math": {},
    "@/components/ui/badge": {},
    "@/components/ui/button": {},
    "@/lib/api/client": {},
  };
  new Function("require", "module", "exports", outputText)(
    (name) => dependencies[name] ?? require(name), component, component.exports,
  );
  return component.exports.Sources;
}

const Sources = loadSources();

test("distinguishes ZIP members that share an attachment and chunk index", () => {
  const citations = [
    { attachment_id: "archive-id", path: "reports/first.pdf", chunk_index: 0 },
    { attachment_id: "archive-id", path: "reports/second.pdf", chunk_index: 0 },
  ];

  assert.equal(new Set(citationKeys(citations)).size, citations.length);
});

test("keeps exact file and URL repeats while assigning stable unique keys", () => {
  const fileCitation = { attachment_id: "file-id", path: null, chunk_index: 3 };
  const urlCitation = { url: "https://example.org/source" };
  const initial = [fileCitation, urlCitation];
  const keys = citationKeys(initial);
  const extendedKeys = citationKeys([...initial, fileCitation, urlCitation]);

  assert.equal(new Set(extendedKeys).size, 4);
  assert.deepEqual(extendedKeys.slice(0, initial.length), keys);
  assert.notEqual(extendedKeys[0], extendedKeys[2]);
  assert.notEqual(extendedKeys[1], extendedKeys[3]);
});

test("renders every citation with a unique key in Sources", () => {
  const zipCitation = {
    attachment_id: "archive-id", filename: "records.zip", page_number: null,
    chunk_index: 0, snippet: "Record text", score: 1, path: "records/one.txt",
  };
  const citations = [
    zipCitation,
    { ...zipCitation, path: "records/two.txt" },
    zipCitation,
    { title: "Source", url: "https://example.org" },
    { title: "Source", url: "https://example.org" },
  ];
  const details = Sources({ citations });
  const listItems = details.props.children[1].props.children;

  assert.equal(listItems.length, citations.length);
  assert.equal(new Set(listItems.map(({ key }) => key)).size, citations.length);
});
