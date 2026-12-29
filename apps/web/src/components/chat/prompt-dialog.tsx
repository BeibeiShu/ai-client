"use client";

import { Dialog } from "@base-ui/react/dialog";
import { useCallback, useId, useRef, useState, type ReactNode } from "react";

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
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const [draft, setDraft] = useState<string>();
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const conversation = globalPrompt !== undefined;
  const custom = Boolean(prompt?.trim());
  const value = draft ?? prompt ?? "";

  const attachPopup = useCallback((popup: HTMLDivElement | null) => {
    popupRef.current = popup;
    const textarea = textareaRef.current;
    const viewport = window.visualViewport;
    if (!popup || !textarea || !viewport) return;

    let frame = 0;
    let previousHeight: number | undefined;
    let focusChanged = false;

    const updateViewport = () => {
      frame = 0;
      const height = viewport.scale === 1 ? viewport.height : undefined;
      const keepEditorVisible = focusChanged || height !== previousHeight;
      previousHeight = height;
      focusChanged = false;

      if (height === undefined) {
        popup.style.removeProperty("--prompt-viewport-height");
        popup.style.removeProperty("--prompt-viewport-top");
        return;
      }

      popup.style.setProperty("--prompt-viewport-height", `${height}px`);
      popup.style.setProperty("--prompt-viewport-top", `${viewport.offsetTop}px`);

      // Offset-only changes must preserve the user's scroll position.
      if (!keepEditorVisible || document.activeElement !== textarea) return;
      const top = popup.getBoundingClientRect().top + popup.clientTop + 8;
      const bottom = top + popup.clientHeight - 16;
      const editor = textarea.getBoundingClientRect();
      if (editor.top < top) {
        popup.scrollTop += editor.top - top;
      } else if (editor.bottom > bottom) {
        popup.scrollTop += editor.bottom - bottom;
      }
    };

    function scheduleUpdate() {
      if (frame === 0) frame = window.requestAnimationFrame(updateViewport);
    }

    function handleFocus() {
      focusChanged = true;
      scheduleUpdate();
    }

    updateViewport();
    viewport.addEventListener("resize", scheduleUpdate);
    viewport.addEventListener("scroll", scheduleUpdate);
    textarea.addEventListener("focus", handleFocus);
    return () => {
      popupRef.current = null;
      window.cancelAnimationFrame(frame);
      viewport.removeEventListener("resize", scheduleUpdate);
      viewport.removeEventListener("scroll", scheduleUpdate);
      textarea.removeEventListener("focus", handleFocus);
    };
  }, []);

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
        <Dialog.Popup ref={attachPopup} initialFocus={popupRef}
          className="fixed top-[calc(var(--prompt-viewport-top,0px)+var(--prompt-viewport-height,100dvh)/2)] left-1/2 z-50 max-h-[calc(var(--prompt-viewport-height,100dvh)-2rem)] w-[calc(100%-2rem)] max-w-lg -translate-x-1/2 -translate-y-1/2 overflow-y-auto overscroll-y-contain rounded-xl border bg-popover p-5 text-popover-foreground shadow-xl">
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
                ref={textareaRef}
                id={fieldId}
                rows={6}
                value={value}
                placeholder={conversation && !custom ? globalPrompt || undefined : undefined}
                disabled={saving}
                onChange={(event) => setDraft(event.target.value)}
                className="block max-h-[calc(var(--prompt-viewport-height,100dvh)*0.45)] w-full resize-y rounded-lg border bg-background px-3 py-2 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring any-pointer-coarse:text-base"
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
