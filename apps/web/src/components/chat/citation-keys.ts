type CitationKeyInput =
  | { url: string }
  | { attachment_id: string; chunk_index: number; path?: string | null };

export function citationKeys(citations: readonly CitationKeyInput[]): string[] {
  const occurrences = new Map<string, number>();

  return citations.map((citation) => {
    const identity = "url" in citation
      ? JSON.stringify(["url", citation.url])
      : JSON.stringify(["file", citation.attachment_id, citation.path ?? null, citation.chunk_index]);
    const occurrence = occurrences.get(identity) ?? 0;
    occurrences.set(identity, occurrence + 1);
    return `${identity}:${occurrence}`;
  });
}
