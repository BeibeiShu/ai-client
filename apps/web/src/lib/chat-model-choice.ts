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
  return models.find(({ id }) => id === chosenId)
    ?? models.find(({ id }) => id === defaultId)
    ?? models.find(({ deployment_name }) => deployment_name === "gpt-6.2-sol")
    ?? models[0];
}
