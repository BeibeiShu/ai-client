import assert from "node:assert/strict";
import test from "node:test";
import { buildArchiveTree } from "../src/lib/archive-tree.ts";

test("groups ZIP entries into sorted expandable directories", () => {
  const tree = buildArchiveTree([
    { path: "root.txt", size_bytes: 10, selected: true },
    { path: "docs/guide.md", size_bytes: 20, selected: true },
    { path: "docs/assets/logo.svg", size_bytes: 30, selected: false },
    { path: "docs/api.md", size_bytes: 40, selected: true },
  ]);

  assert.deepEqual(tree.map(({ name }) => name), ["docs", "root.txt"]);
  assert.deepEqual(tree[0].children.map(({ name }) => name), ["assets", "api.md", "guide.md"]);
  assert.equal(tree[0].children[0].children[0].entry.path, "docs/assets/logo.svg");
});
