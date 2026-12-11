import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const message = readFileSync(new URL("../src/components/chat/message.tsx", import.meta.url), "utf8");

test("HTML attachment preview switches between isolated markup and escaped source", () => {
  assert.match(message, /\[showHtmlSource, setShowHtmlSource\] = useState\(false\)/);
  assert.match(message, /preview\.kind === "html"[\s\S]*?<div role="group" aria-label="HTML view"/);
  assert.match(message, /setShowHtmlSource\(false\)[\s\S]*?Web preview/);
  assert.match(message, /setShowHtmlSource\(true\)[\s\S]*?Source/);
  assert.match(message, /<code>\{preview\.source\}<\/code>/);
  assert.match(message, /<iframe title="HTML preview" sandbox="" referrerPolicy="no-referrer" srcDoc=\{preview\.text\}/);
  assert.match(message, /"\?download=true"\} download=\{name\}/);
});
