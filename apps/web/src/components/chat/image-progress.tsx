"use client";

import { useEffect, useState } from "react";

import { Button } from "@/components/ui/button";

export function ImageProgress({ startedAt, manual, onCancel }: {
  startedAt?: string;
  manual?: boolean;
  onCancel: () => Promise<boolean> | void;
}) {
  const [start] = useState(() => startedAt ? Date.parse(startedAt) : Date.now());
  const [elapsed, setElapsed] = useState(() => Math.max(0, Math.floor((Date.now() - start) / 1000)));
  const [status, setStatus] = useState<"generating" | "cancelling" | "cancelled">("generating");
  const [error, setError] = useState("");

  useEffect(() => {
    if (status === "cancelled") return;
    const timer = window.setInterval(() => setElapsed(Math.max(0, Math.floor((Date.now() - start) / 1000))), 1000);
    return () => window.clearInterval(timer);
  }, [start, status]);

  async function cancel() {
    setStatus("cancelling");
    setError("");
    try {
      const cancelled = await onCancel();
      if (cancelled !== undefined) setStatus(cancelled ? "cancelled" : "generating");
    } catch {
      setStatus("generating");
      setError("\u53d6\u6d88\u672a\u6210\u529f\uff0c\u8bf7\u91cd\u8bd5\u3002");
    }
  }

  if (status === "cancelled") return <ImageCancelled />;

  return (
    <div lang="zh" className="space-y-2 text-sm text-muted-foreground">
      <div aria-hidden="true" className="aspect-square w-64 max-w-full animate-pulse rounded-xl bg-muted motion-reduce:animate-none" />
      <p aria-live="off">{`\u6b63\u5728\u751f\u6210\u56fe\u7247\uff0c\u9884\u8ba1\u9700\u8981 10–20 \u79d2\uff08\u5df2\u7b49\u5f85 ${elapsed}s\uff09…`}</p>
      <Button type="button" variant="destructive" size="sm" disabled={status === "cancelling"} onClick={cancel}>
        {status === "cancelling" ? "\u6b63\u5728\u53d6\u6d88…" : manual ? "\u505c\u6b62\u751f\u6210" : "\u53d6\u6d88\u751f\u6210"}
      </Button>
      {error && <p role="alert" className="text-destructive">{error}</p>}
    </div>
  );
}

export function ImageCancelled() {
  return <p role="status" lang="zh" className="text-sm text-muted-foreground">{"\u5df2\u53d6\u6d88\u751f\u6210"}</p>;
}
