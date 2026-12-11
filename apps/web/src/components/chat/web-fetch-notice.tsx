import type { ChatEvent } from "../../lib/api/stream";

export type WebFetchFailure = Extract<ChatEvent, { type: "web_fetch_failed" }>;

export function WebFetchNoticeList({ failures }: { failures: WebFetchFailure[] }) {
  return (
    <div role="status" className="print:hidden space-y-2">
      {failures.map(({ url, status_code, error_type, reason, suggested_next_step }) => {
        const blocked = status_code === 403 || error_type === "blocked";
        const status = [
          status_code !== null && `HTTP ${status_code}`,
          blocked && "site restricts automated access",
        ].filter(Boolean).join(", ");
        return (
          <details key={url} className="min-w-0 rounded-lg border border-border bg-muted/40 px-3 py-2 text-sm">
            <summary className="cursor-pointer truncate font-medium" title={url}>
              Could not read this page directly{status && ` (${status})`}
            </summary>
            <div className="mt-1 space-y-1 break-all text-muted-foreground">
              <p>{url}</p>
              <p className="break-normal">
                {blocked
                  ? "Public search can help fill in details. For the original content, paste the page text or upload a PDF or screenshot."
                  : `${reason} ${suggested_next_step}`}
              </p>
            </div>
          </details>
        );
      })}
    </div>
  );
}
