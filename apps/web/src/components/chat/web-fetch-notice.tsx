import { Info } from "lucide-react";
import type { ChatEvent } from "../../lib/api/stream";

export type WebFetchFailure = Extract<ChatEvent, { type: "web_fetch_failed" }>;

export function WebFetchNoticeList({ failures }: { failures: WebFetchFailure[] }) {
  return (
    <div role="status" className="print:hidden space-y-2">
      {failures.map(({ url, status_code, error_type, reason, suggested_next_step }) => {
        const blocked = status_code === 403 || error_type === "blocked";
        return (
          <details key={url} className="min-w-0 rounded-lg border border-sky-500/20 bg-sky-500/5 px-3 py-2 text-sm">
            <summary className="cursor-pointer font-medium" title={url}>
              <Info aria-hidden="true" className="mr-1.5 inline size-4 align-text-bottom text-sky-700 dark:text-sky-300" />
              {blocked
                ? "Direct page access is restricted by the site — using public search instead"
                : "Direct page access is unavailable"}
            </summary>
            <div className="mt-1 space-y-1 break-all text-muted-foreground">
              <p>{url}</p>
              <p className="break-normal">
                {blocked ? (
                  <>
                    This open-source deployment fetches public pages directly without a commercial scraping index or proxy and respects site access limits.
                    Public search results supplement the answer. For exact full-text details, paste the page text or upload a PDF or screenshot.
                  </>
                ) : `${reason} ${suggested_next_step}`}
              </p>
              {status_code !== null && <p className="text-xs">HTTP {status_code}</p>}
            </div>
          </details>
        );
      })}
    </div>
  );
}
