import assert from "node:assert/strict";
import test from "node:test";
import { parseChatStatus } from "../src/lib/api/chat-status.ts";

test("parses structured chat progress", () => {
  const event = { type: "status_delta", stage: "searching", label: "Searching the public web…" };
  assert.deepEqual(parseChatStatus(JSON.stringify(event)), event);
});

test("parses a retry event with its reason", () => {
  const event = { type: "status_delta", stage: "retrying_document", label: "The first attempt did not produce a document." };
  assert.deepEqual(parseChatStatus(JSON.stringify(event)), event);
});

test("ignores malformed and unknown progress events", () => {
  assert.equal(parseChatStatus("{"), undefined);
  assert.equal(parseChatStatus('{"type":"status_delta","stage":"unknown","label":"Unknown"}'), undefined);
  assert.equal(parseChatStatus('{"type":"status_delta","stage":"thinking","label":5}'), undefined);
});
