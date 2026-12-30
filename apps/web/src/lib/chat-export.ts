import type { Conversation, Message } from "@/lib/api/client";

export function activeBranch(messages: readonly Message[], leafId: string | null | undefined): Message[] {
  const byId = new Map(messages.map((message) => [message.id, message]));
  const branch: Message[] = [];
  while (leafId != null) {
    const message = byId.get(leafId);
    if (!message) return [...messages];
    branch.push(message);
    byId.delete(leafId);
    leafId = message.parent_id;
  }
  return branch.length ? branch.reverse() : [...messages];
}

function plainMarkdown(text: string) {
  return text.replace(/\s+/g, " ").trim().replace(/[\\`*_{}\[\]<>#!|~&]/g, "\\$&");
}

function excerpt(text: string, limit: number) {
  const characters = Array.from(text.replace(/\s+/g, " ").trim());
  return plainMarkdown(characters.length > limit ? characters.slice(0, limit).join("") + "…" : characters.join(""));
}

export function downloadMarkdown(
  conversation: Conversation,
  branch: readonly Message[],
  systemPrompt: string | null | undefined,
  uploadedFiles: Record<string, { filename?: string }>,
) {
  const now = new Date();
  const title = conversation.title?.trim() || "Conversation";
  const sections = [`# ${plainMarkdown(title)}`, `Exported at: ${now.toISOString()}`];
  if (systemPrompt?.trim()) sections.push(`System prompt summary: ${excerpt(systemPrompt, 300)}`);

  for (const message of branch) {
    if (message.role === "user") {
      sections.push("## User");
    } else if (message.role === "assistant") {
      const model = message.model_name?.trim();
      const effort = message.reasoning_effort;
      sections.push("## Assistant" + (model ? ` · ${plainMarkdown(model)}` : "")
        + (effort && effort !== "default" && effort !== "auto" ? ` (${plainMarkdown(effort)})` : ""));
    } else {
      continue;
    }

    const attachments = message.parts.flatMap(({ file_id, data }) => file_id
      ? [`- ${plainMarkdown((typeof data.filename === "string" && data.filename) || uploadedFiles[file_id]?.filename || "Attachment")}`]
      : []);
    if (attachments.length) sections.push("Attachments:\n\n" + attachments.join("\n"));

    const body = message.parts.filter(({ type }) => type === "text").map(({ text_content }) => text_content).join("\n\n");
    if (body.trim()) sections.push(body);
    if (message.role === "assistant" && message.citations?.length) {
      sections.push("#### Sources", message.citations.map((citation) => {
        if ("url" in citation) return `- ${plainMarkdown(citation.title)} — ${plainMarkdown(citation.url)}`;
        const { filename, page_number, path, snippet } = citation;
        return `- ${plainMarkdown(filename)}${path ? ` · ${plainMarkdown(path)}` : ""}${page_number == null ? "" : ` (p. ${page_number})`} — ${excerpt(snippet, 250)}`;
      }).join("\n"));
    }
  }

  const basename = (conversation.title ?? "").replace(/[<>:"/\\|?*\x00-\x1f\x7f]/g, "-")
    .trim().replace(/^[. -]+|[. -]+$/g, "") || "chat-export";
  const url = URL.createObjectURL(new Blob([sections.join("\n\n") + "\n"], { type: "text/markdown;charset=utf-8" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = `${basename}-${now.toISOString().slice(0, 10)}.md`;
  document.body.append(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 0);
}

export function printConversation(title: string | null | undefined) {
  const previousTitle = document.title;
  const sources = document.querySelectorAll<HTMLDetailsElement>(".chat-print-sources:not([open])");
  const restore = () => {
    window.removeEventListener("afterprint", restore);
    document.title = previousTitle;
    sources.forEach((details) => { details.open = false; });
  };
  window.addEventListener("afterprint", restore, { once: true });
  document.title = title?.trim() || "Conversation";
  sources.forEach((details) => { details.open = true; });
  try {
    window.print();
  } catch (error) {
    restore();
    throw error;
  }
}
