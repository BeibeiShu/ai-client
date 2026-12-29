"use client";

import { Dialog } from "@base-ui/react/dialog";
import { useId, useRef, useState, type ReactNode } from "react";

import { Button } from "@/components/ui/button";

export function PromptDialog({ title, prompt, globalPrompt, themePreference, onSave, onClose }: {
  title: string;
  prompt: string | null;
  globalPrompt?: string | null;
  themePreference?: ReactNode;
  onSave: (prompt: string | null) => Promise<void>;
  onClose: () => void;
}) {
  const fieldId = useId();
  const popupRef = useRef<HTMLDivElement>(null);
  const [draft, setDraft] = useState<string>();
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const conversation = globalPrompt !== undefined;
  const custom = Boolean(prompt?.trim());
  const value = draft ?? prompt ?? "";

  async function save(value: string | null) {
    if (saving) return;
    setSaving(true);
    setError("");
    try {
      await onSave(value);
      onClose();
    } catch (error) {
      setError(error instanceof Error ? error.message : "Could not save the system prompt.");
      setSaving(false);
    }
  }

  return (
    <Dialog.Root open onOpenChange={(open) => { if (!open && !saving) onClose(); }}>
      <Dialog.Portal>
        <Dialog.Backdrop className="fixed inset-0 z-50 bg-black/30 backdrop-blur-xs" />
        <Dialog.Popup ref={popupRef} initialFocus={popupRef}
          className="fixed top-1/2 left-1/2 z-50 max-h-[calc(100dvh-2rem)] w-[calc(100%-2rem)] max-w-lg -translate-x-1/2 -translate-y-1/2 overflow-y-auto rounded-xl border bg-popover p-5 text-popover-foreground shadow-xl">
          <Dialog.Title className="text-base font-semibold">{title}</Dialog.Title>
          <Dialog.Description className="mt-1 text-sm text-muted-foreground">
            {conversation
              ? custom ? "Using a custom override."
                : globalPrompt?.trim() ? "Using the global default." : "Using the global default. No prompt is set."
              : "Used in conversations without a custom system prompt."}
          </Dialog.Description>
          <form className="mt-4 space-y-4" onSubmit={(event) => {
            event.preventDefault();
            void save(value.trim() ? value : null);
          }}>
            {themePreference}
            <div className="space-y-1.5">
              <label htmlFor={fieldId} className="text-sm font-medium">System prompt</label>
              <textarea
                id={fieldId}
                rows={6}
                value={value}
                placeholder={conversation && !custom ? globalPrompt || undefined : undefined}
                disabled={saving}
                onChange={(event) => setDraft(event.target.value)}
                className="block max-h-[45dvh] w-full resize-y rounded-lg border bg-background px-3 py-2 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring any-pointer-coarse:text-base"
              />
            </div>
            {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
            <div className="flex flex-wrap justify-end gap-2">
              {conversation && <Button type="button" variant="outline" disabled={saving || !custom} onClick={() => void save(null)}>Reset to Global</Button>}
              <Dialog.Close render={<Button type="button" variant="ghost" disabled={saving} />}>Cancel</Dialog.Close>
              <Button type="submit" disabled={saving}>{saving ? "Saving…" : "Save"}</Button>
            </div>
          </form>
        </Dialog.Popup>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
