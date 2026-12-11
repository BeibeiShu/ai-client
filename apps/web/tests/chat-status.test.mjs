import assert from "node:assert/strict";
import test from "node:test";
import { parseChatStatus } from "../src/lib/api/chat-status.ts";

test("parses structured chat progress", () => {
  const event = { type: "status_delta", stage: "searching", label: "Searching the public web…" };
  assert.deepEqual(parseChatStatus(JSON.stringify(event)), event);
});

test("ignores malformed and unknown progress events", () => {
  assert.equal(parseChatStatus("{"), undefined);
  assert.equal(parseChatStatus('{"type":"status_delta","stage":"unknown","label":"Unknown"}'), undefined);
  assert.equal(parseChatStatus('{"type":"status_delta","stage":"thinking","label":5}'), undefined);
});
