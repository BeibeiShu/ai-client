const stages = ["reading_links", "thinking", "searching", "search_completed", "retrying_document"] as const;

type ChatStage = typeof stages[number];

export type ChatStatusEvent = { type: "status_delta"; stage: ChatStage; label: string };

export function parseChatStatus(data: string): ChatStatusEvent | undefined {
  try {
    const event = JSON.parse(data);
    if (event?.type === "status_delta" && stages.includes(event.stage) && typeof event.label === "string") {
      return event;
    }
  } catch {
    // Progress events are optional.
  }
}
