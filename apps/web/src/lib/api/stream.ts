import { isTheme, type Theme } from "../theme";
import { parseChatStatus, type ChatStatusEvent } from "./chat-status";
import { ApiError, apiFetch, type ChatBody, type Message } from "./client";

type Usage = {
  input_tokens: number;
  output_tokens: number;
  reasoning_tokens: number;
  cached_tokens: number;
};

export type ModelAttribution = Pick<Message, "model_id" | "model_name" | "reasoning_effort">;

type WebFetchFailedEvent = {
  type: "web_fetch_failed";
  url: string;
  status_code: number | null;
  error_type: string;
  reason: string;
  suggested_next_step: string;
};

function parseWebFetchFailed(data: string): WebFetchFailedEvent | undefined {
  let value: unknown;
  try {
    value = JSON.parse(data);
  } catch {
    return;
  }
  if (typeof value !== "object" || value === null) return;
  const event = value as Partial<WebFetchFailedEvent>;
  if (
    event.type !== "web_fetch_failed" ||
    typeof event.url !== "string" ||
    (event.status_code !== null && !Number.isInteger(event.status_code)) ||
    typeof event.error_type !== "string" ||
    typeof event.reason !== "string" ||
    typeof event.suggested_next_step !== "string"
  ) return;
  return event as WebFetchFailedEvent;
}

export type ChatEvent =
  | WebFetchFailedEvent
  | ChatStatusEvent
  | ({ type: "message_start"; user_message_id: string; assistant_message_id: string } & ModelAttribution)
  | { type: "text_delta" | "reasoning_summary_delta"; delta: string }
  | { type: "usage"; usage: Usage }
  | ({ type: "message_end" | "done"; finish_reason: string } & ModelAttribution & Pick<Message, "citations">)
  | { type: "error"; error: { code: string; message: string; retryable: boolean } };

export async function streamChat(
  id: string,
  body: ChatBody,
  signal: AbortSignal,
  onEvent: (event: ChatEvent) => void,
) {
  const response = await apiFetch("/api/v1/chat/stream", {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
    body: JSON.stringify({ ...body, conversation_id: id }),
    signal,
  });
  for await (const frame of readEvents(response)) {
    if (frame.name === "status_delta") {
      const event = parseChatStatus(frame.data);
      if (event) onEvent(event);
      continue;
    }
    if (!["message_start", "text_delta", "reasoning_summary_delta", "usage", "message_end", "done", "error", "web_fetch_failed"].includes(frame.name)) continue;
    if (frame.name === "web_fetch_failed") {
      const event = parseWebFetchFailed(frame.data);
      if (event) onEvent(event);
      continue;
    }
    const event = JSON.parse(frame.data) as ChatEvent;
    if (event.type !== frame.name) throw new Error("Invalid chat stream event.");
    onEvent(event);
    if (event.type === "done") return;
    if (event.type === "error") throw new ApiError(event.error.code, event.error.message, response.status);
  }
  throw new Error("The chat stream ended before a final event.");
}

async function* readEvents(response: Response) {
  if (!response.body || !response.headers.get("content-type")?.startsWith("text/event-stream")) {
    throw new Error("The server did not return an event stream.");
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let eventName = "";
  let data: string[] = [];

  try {
    while (true) {
      const { value, done } = await reader.read();
      buffer += decoder.decode(value, { stream: !done });
      const separator = done ? /\r\n|[\r\n]/ : /\r\n|\n|\r(?!$)/;
      let lineEnding: RegExpExecArray | null;
      while ((lineEnding = separator.exec(buffer))) {
        const line = buffer.slice(0, lineEnding.index);
        buffer = buffer.slice(lineEnding.index + lineEnding[0].length);
        if (!line) {
          if (data.length) yield { name: eventName, data: data.join("\n") };
          eventName = "";
          data = [];
          continue;
        }
        const colon = line.indexOf(":");
        const field = colon < 0 ? line : line.slice(0, colon);
        const fieldValue = colon < 0 ? "" : line.slice(colon + 1).replace(/^ /, "");
        if (field === "event") eventName = fieldValue;
        if (field === "data") data.push(fieldValue);
      }
      if (done) return;
    }
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}


export async function subscribeToSync(
  signal: AbortSignal,
  refresh: (conversationId?: string) => void,
  onThemeChange: (theme: Theme) => void,
  onProjectChange?: () => void,
) {
  let delay = 1000;
  while (!signal.aborted) {
    const startedAt = Date.now();
    try {
      const response = await apiFetch("/api/v1/sync/stream", {
        headers: { Accept: "text/event-stream" }, cache: "no-store", signal,
      });
      if (response.headers.get("content-type")?.startsWith("text/event-stream")) refresh();
      for await (const frame of readEvents(response)) {
        let event: { conversation_id?: unknown; type?: unknown; theme?: unknown } | null;
        try {
          event = JSON.parse(frame.data);
        } catch {
          continue;
        }
        if (event?.type === "theme_changed" && isTheme(event.theme)) {
          onThemeChange(event.theme);
        } else if (event?.type === "project_changed") {
          onProjectChange?.();
        } else if (typeof event?.conversation_id === "string") {
          refresh(event.conversation_id);
        }
      }
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) return;
    }
    if (signal.aborted) return;
    if (Date.now() - startedAt >= 30_000) delay = 1000;
    await new Promise<void>((resolve) => {
      function finish() {
        clearTimeout(timer);
        signal.removeEventListener("abort", finish);
        resolve();
      }
      const timer = setTimeout(finish, delay);
      signal.addEventListener("abort", finish, { once: true });
    });
    delay = Math.min(delay * 2, 30_000);
  }
}
