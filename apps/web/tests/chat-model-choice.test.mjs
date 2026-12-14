import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { registerHooks } from "node:module";
import test from "node:test";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import ts from "typescript";
import { modelDescription, readModelChoice, reasoningEffortLabel, resolveModel, saveModelChoice } from "../src/lib/chat-model-choice.ts";

const labelsUrl = new URL("../src/components/chat/model-label.tsx", import.meta.url);
const hooks = registerHooks({
  load(url, context, next) {
    if (url !== labelsUrl.href) return next(url, context);
    const { outputText } = ts.transpileModule(readFileSync(labelsUrl, "utf8"), {
      compilerOptions: { jsx: ts.JsxEmit.ReactJSX, target: ts.ScriptTarget.ESNext },
    });
    return { format: "module", source: outputText, shortCircuit: true };
  },
});
const { ModelOptionLabel, ModelTriggerLabel } = await import(labelsUrl.href);
hooks.deregister();

test("restores a manual Luna selection and defaults a new chat to Sol", () => {
  const preferences = new Map();
  const storage = {
    getItem: (key) => preferences.get(key) ?? null,
    setItem: (key, value) => preferences.set(key, value),
    removeItem: (key) => preferences.delete(key),
  };
  const astra = { id: "astra", deployment_name: "gpt-6.2-astra" };
  const sol = { id: "sol", deployment_name: "gpt-6.2-sol" };
  const terra = { id: "terra", deployment_name: "gpt-6.1-terra" };
  const luna = { id: "luna", deployment_name: "gpt-6-luna" };
  const models = [astra, terra, sol, luna];

  saveModelChoice(null, luna.id, storage);
  assert.equal(resolveModel(models, readModelChoice(null, storage)), luna);
  saveModelChoice("conversation", luna.id, storage);
  saveModelChoice(null, null, storage);
  assert.equal(resolveModel(models, readModelChoice(null, storage)), sol);
  assert.equal(resolveModel(models, readModelChoice("conversation", storage), astra.id), luna);
  assert.equal(resolveModel(models, "unavailable", astra.id), astra);
  assert.equal(resolveModel(models, "gpt-6.2-luna", astra.id), luna);
  assert.equal(resolveModel(models, null, "gpt-6.2-luna"), luna);
});

test("renders a distinct description below each model name", () => {
  for (const [deployment, name, description] of [
    ["gpt-6.2-sol", "GPT-6.2 Sol", "balanced for coding"],
    ["gpt-6.2-astra", "GPT-6.2 Astra", "complex analysis"],
    ["gpt-6.1-terra", "GPT-6.1 Terra", "images, text, and tool-driven tasks"],
    ["gpt-6-luna", "GPT-6 Luna", "high-throughput"],
  ]) {
    const markup = renderToStaticMarkup(createElement(ModelOptionLabel, {
      name,
      description: modelDescription(deployment),
    }));
    assert.ok(markup.includes(`>${name}</span><span`));
    assert.ok(markup.includes(description));
    assert.doesNotMatch(markup, />Vision<|>Reasoning</);
  }
  assert.equal(modelDescription("custom-model"), undefined);
});

test("labels automatic and explicit reasoning effort in the closed selector", () => {
  assert.equal(reasoningEffortLabel(null, ["low", "medium", "high"]), "Low");
  assert.equal(reasoningEffortLabel("medium", ["low", "medium", "high"]), "Medium");
  assert.equal(reasoningEffortLabel("high", ["high"]), "High");
  assert.equal(reasoningEffortLabel(null, ["high"]), "Auto");
  for (const choice of [null, "medium", "high"]) {
    const effort = reasoningEffortLabel(choice, ["low", "medium", "high"]);
    const markup = renderToStaticMarkup(createElement(ModelTriggerLabel, { name: "GPT-6.2 Sol", effort }));
    assert.ok(markup.includes(`· ${effort}</span>`));
  }
});
