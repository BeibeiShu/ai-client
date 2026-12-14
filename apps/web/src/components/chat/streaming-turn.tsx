import { useLayoutEffect, useSyncExternalStore } from "react";

import { AssistantModelBadge, Attachment, MessageUsage, RichText, Sources, type RagMetadata } from "./message";
import { WebFetchNoticeList, type WebFetchFailure } from "./web-fetch-notice";
import type { ChatBody, Message } from "@/lib/api/client";
import type { ModelAttribution } from "@/lib/api/stream";

export type TurnAttachment = { id: string; kind: string; filename?: string } & RagMetadata;
export type TurnOptions = Pick<ChatBody, "parent_message_id" | "regenerate_from_user_message_id">;

type StreamingResponse = ModelAttribution & Pick<Message, "citations" | "total_tokens"> & { text: string; stageLabel: string; documentRetry?: string; finished: boolean };

export function createStreamingResponse(reasoningEffort: Message["reasoning_effort"]) {
  let snapshot: StreamingResponse = {
    text: "", stageLabel: "", finished: false, model_id: null, model_name: null, reasoning_effort: reasoningEffort, citations: null, total_tokens: null,
  };
  let text: string[] = [];
  let timer: ReturnType<typeof setTimeout> | undefined;
  const listeners = new Set<() => void>();

  function publish(patch?: Partial<StreamingResponse>) {
    clearTimeout(timer);
    timer = undefined;
    snapshot = { ...snapshot, ...patch, text: snapshot.text + text.join("") };
    text = [];
    listeners.forEach((listener) => listener());
  }

  return {
    subscribe(listener: () => void) {
      listeners.add(listener);
      return () => { listeners.delete(listener); };
    },
    getSnapshot: () => snapshot,
    append(delta: string) {
      text.push(delta);
      timer ??= setTimeout(publish, 60);
    },
    publish,
  };
}

export function StreamingTurn({ content, files, options, response, stopping, webFetchFailures, onUpdate }: {
  content: string;
  files: TurnAttachment[];
  options: TurnOptions;
  response: ReturnType<typeof createStreamingResponse>;
  stopping: boolean;
  webFetchFailures?: WebFetchFailure[];
  onUpdate: () => void;
}) {
  const snapshot = useSyncExternalStore(response.subscribe, response.getSnapshot, response.getSnapshot);
  useLayoutEffect(() => onUpdate(), [snapshot, webFetchFailures, onUpdate]);
  return (
    <>
      {!options.regenerate_from_user_message_id && <article className="ml-auto w-fit min-w-0 max-w-[90%] space-y-2 rounded-2xl bg-muted px-4 py-3">
        <h2 className="text-xs font-semibold text-muted-foreground">You</h2>
        {content && <p className="whitespace-pre-wrap [overflow-wrap:anywhere]">{content}</p>}
        {files.map((file) => <Attachment key={file.id} id={file.id} image={file.kind === "image"} name={file.filename} rag_status={file.rag_status} rag_chunk_count={file.rag_chunk_count} />)}
      </article>}
      <article className="min-w-0 max-w-full space-y-2">
        <AssistantModelBadge name={snapshot.model_name} effort={snapshot.reasoning_effort} />
        {!!webFetchFailures?.length && <WebFetchNoticeList failures={webFetchFailures} />}
        {snapshot.documentRetry && (
          <details className="rounded-lg border bg-muted/30 px-3 py-2 text-sm text-muted-foreground">
            <summary className="cursor-pointer font-medium">Document generation retried</summary>
            <p className="mt-1">{snapshot.documentRetry}</p>
          </details>
        )}
        {!snapshot.finished && (
          <p role="status" className={`text-sm text-muted-foreground ${!snapshot.text && !stopping ? "motion-safe:animate-pulse" : ""}`}>
            {stopping ? "Stopping…" : snapshot.text ? "Responding…" : snapshot.stageLabel || "Thinking…"}
          </p>
        )}
        {snapshot.text && <RichText text={snapshot.text} streaming={!snapshot.finished} cleanCitations />}
        <Sources citations={snapshot.citations} />
        {snapshot.total_tokens !== null && <MessageUsage tokens={snapshot.total_tokens} />}
      </article>
    </>
  );
}
