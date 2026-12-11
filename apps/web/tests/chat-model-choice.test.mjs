import assert from "node:assert/strict";
import test from "node:test";
import { readModelChoice, resolveModel, saveModelChoice } from "../src/lib/chat-model-choice.ts";

test("restores a manual Luna selection and defaults a new chat to Sol", () => {
  const preferences = new Map();
  const storage = {
    getItem: (key) => preferences.get(key) ?? null,
    setItem: (key, value) => preferences.set(key, value),
    removeItem: (key) => preferences.delete(key),
  };
  const [astra, sol, luna] = ["astra", "sol", "luna"].map((id) => ({
    id, deployment_name: `gpt-6.2-${id}`,
  }));
  const models = [astra, sol, luna];

  saveModelChoice(null, luna.id, storage);
  assert.equal(resolveModel(models, readModelChoice(null, storage)), luna);
  saveModelChoice("conversation", luna.id, storage);
  saveModelChoice(null, null, storage);
  assert.equal(resolveModel(models, readModelChoice(null, storage)), sol);
  assert.equal(resolveModel(models, readModelChoice("conversation", storage), astra.id), luna);
  assert.equal(resolveModel(models, "unavailable", astra.id), astra);
});
