import assert from "node:assert/strict";
import test from "node:test";
import remarkMath from "remark-math";
import remarkParse from "remark-parse";
import { unified } from "unified";
import { remarkCleanEmptyCitations } from "../src/components/chat/markdown-citations.ts";

test("removes empty prose citations while preserving code, math, and source links", () => {
  const processor = unified().use(remarkParse).use(remarkMath).use(remarkCleanEmptyCitations);
  const root = processor.runSync(processor.parse(
    "Public sources []()\n\nIndependent records ().\n\nA formula $f()$ and `run ()`.\n\n"
    + "[Source](https://example.org)\n\n```text\ncode []()\n```",
  ));
  const [emptyLink, emptyParens, formula, validLink, code] = root.children;
  assert.deepEqual(emptyLink.children.map(({ value }) => value), ["Public sources "]);
  assert.equal(emptyParens.children[0].value, "Independent records.");
  assert.deepEqual(formula.children.filter(({ type }) => type !== "text").map(({ value }) => value), ["f()", "run ()"]);
  assert.equal(validLink.children[0].url, "https://example.org");
  assert.equal(code.value, "code []()");
});
