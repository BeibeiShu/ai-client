const modelDescriptions: Readonly<Record<string, string | undefined>> = {
  "gpt-6.2-sol": "Fast, balanced for coding and everyday tool use.",
  "gpt-6.3-astra": "Astra model for complex analysis and long, multi-step tasks.",
  "gpt-6.2-astra": "Flagship reasoning for complex analysis and long, multi-step tasks.",
  "gpt-6.1-terra": "Fast, cost-efficient for images, text, and tool-driven tasks.",
  "gpt-6-luna": "Lightweight, low-cost, and high-throughput for quick answers and simple tasks.",
};

export const effortOptions = [
  { value: "low", label: "Low" },
  { value: "medium", label: "Medium" },
  { value: "high", label: "High" },
] as const;

export function modelDescription(deploymentName: string) {
  return Object.hasOwn(modelDescriptions, deploymentName) ? modelDescriptions[deploymentName] : undefined;
}

export function reasoningEffortLabel(
  effort: string | null,
  supportedEfforts?: readonly string[] | null,
) {
  // The chat API resolves Auto to Low when the model supports it.
  const effectiveEffort = effort ?? (supportedEfforts?.includes("low") ? "low" : null);
  return effortOptions.find(({ value }) => value === effectiveEffort)?.label ?? "Auto";
}

function modelChoiceKey(conversationId: string | null) {
  return `chat-model-choice:${conversationId ?? "draft"}`;
}

export function readModelChoice(conversationId: string | null, storage?: Pick<Storage, "getItem">): string | null {
  try {
    return (storage ?? globalThis.sessionStorage).getItem(modelChoiceKey(conversationId));
  } catch {
    return null;
  }
}

export function saveModelChoice(
  conversationId: string | null,
  modelId: string | null,
  storage?: Pick<Storage, "setItem" | "removeItem">,
) {
  try {
    const key = modelChoiceKey(conversationId);
    const target = storage ?? globalThis.sessionStorage;
    if (modelId === null) target.removeItem(key);
    else target.setItem(key, modelId);
  } catch {
    // Keep the in-memory selection when storage is unavailable.
  }
}

export function resolveModel<T extends { id: string; deployment_name: string }>(
  models: T[],
  chosenId: string | null,
  defaultId?: string | null,
): T | undefined {
  const findModel = (id?: string | null) => models.find((model) => model.id === id)
    ?? (id === "gpt-6.2-luna" ? models.find(({ deployment_name }) => deployment_name === "gpt-6-luna") : undefined);
  return findModel(chosenId)
    ?? findModel(defaultId)
    ?? models.find(({ deployment_name }) => deployment_name === "gpt-6.2-sol")
    ?? models[0];
}
