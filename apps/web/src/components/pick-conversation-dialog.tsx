"use client";

import { Dialog } from "@base-ui/react/dialog";
import { useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { api, type Conversation } from "@/lib/api/client";

function errorMessage(error: unknown) {
  return error instanceof Error ? error.message : "The request failed.";
}

export function PickConversationDialog({ disabled, onSelect, onClose }: {
  disabled: boolean;
  onSelect: (id: string) => Promise<boolean>;
  onClose: () => void;
}) {
  const [items, setItems] = useState<Conversation[]>([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    async function loadConversations() {
      const unassigned = new Map<string, Conversation>();
      let cursor: string | undefined;
      try {
        do {
          const page = await api.conversations({ cursor }, signal);
          for (const item of page.items) {
            if (item.project_id === null) unassigned.set(item.id, item);
          }
          cursor = page.next_cursor ?? undefined;
        } while (cursor && !signal.aborted);
        if (!signal.aborted) setItems([...unassigned.values()]);
      } catch (error) {
        if (!signal.aborted) setError(errorMessage(error));
      } finally {
        if (!signal.aborted) setLoading(false);
      }
    }
    void loadConversations();
    return () => controller.abort();
  }, []);

  async function addConversation(id: string) {
    setSaving(true);
    setError("");
    try {
      if (await onSelect(id)) onClose();
    } catch (error) {
      setError(errorMessage(error));
    } finally {
      setSaving(false);
    }
  }

  return (
    <Dialog.Root open onOpenChange={(open) => { if (!open && !saving) onClose(); }}>
      <Dialog.Portal>
        <Dialog.Backdrop className="fixed inset-0 z-50 bg-black/30 backdrop-blur-xs" />
        <Dialog.Popup className="fixed top-1/2 left-1/2 z-50 max-h-[calc(100dvh-2rem)] w-[calc(100%-2rem)] max-w-sm -translate-x-1/2 -translate-y-1/2 overflow-y-auto rounded-xl border bg-popover p-4 text-popover-foreground shadow-xl">
          <Dialog.Title className="text-base font-semibold">Add existing conversation</Dialog.Title>
          {error && <p role="alert" className="mt-3 text-sm text-destructive">{error}</p>}
          {loading ? <p role="status" className="mt-3 text-sm text-muted-foreground">Loading conversations…</p>
            : items.length ? (
              <ul className="mt-3 space-y-1">
                {items.map((item) => (
                  <li key={item.id}>
                    <Button variant="ghost" className="w-full justify-start" disabled={disabled || saving}
                      onClick={() => void addConversation(item.id)}>
                      <span className="truncate">{item.title}</span>
                    </Button>
                  </li>
                ))}
              </ul>
            ) : !error && <p className="mt-3 text-sm text-muted-foreground">No unassigned conversations.</p>}
          <div className="mt-4 flex justify-end">
            <Dialog.Close render={<Button variant="ghost" disabled={saving} />}>Cancel</Dialog.Close>
          </div>
        </Dialog.Popup>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
