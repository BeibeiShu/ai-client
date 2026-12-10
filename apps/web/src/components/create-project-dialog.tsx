"use client";

import { Dialog } from "@base-ui/react/dialog";
import { useId, useState } from "react";

import { Button } from "@/components/ui/button";
import { api, type ProjectCreate } from "@/lib/api/client";

export function CreateProjectDialog({
  onCreated,
  onClose,
}: {
  onCreated: (projectId: string) => void;
  onClose: () => void;
}) {
  const nameId = useId();
  const descId = useId();
  const instructionsId = useId();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [instructions, setInstructions] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  async function create() {
    const trimmed = name.trim();
    if (!trimmed || saving) return;
    setSaving(true);
    setError("");
    try {
      const body: ProjectCreate = { name: trimmed };
      if (description.trim()) body.description = description.trim();
      if (instructions.trim()) body.custom_instructions = instructions.trim();
      const project = await api.createProject(body);
      onCreated(project.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not create the project.");
      setSaving(false);
    }
  }

  return (
    <Dialog.Root open onOpenChange={(open) => { if (!open && !saving) onClose(); }}>
      <Dialog.Portal>
        <Dialog.Backdrop className="fixed inset-0 z-50 bg-black/30 backdrop-blur-xs" />
        <Dialog.Popup className="fixed top-1/2 left-1/2 z-50 max-h-[calc(100dvh-2rem)] w-[calc(100%-2rem)] max-w-lg -translate-x-1/2 -translate-y-1/2 overflow-y-auto rounded-xl border bg-popover p-5 text-popover-foreground shadow-xl">
          <Dialog.Title className="text-base font-semibold">Create Project</Dialog.Title>
          <Dialog.Description className="mt-1 text-sm text-muted-foreground">
            Create a project to group conversations and manage knowledge files.
          </Dialog.Description>
          <form
            className="mt-4 space-y-4"
            onSubmit={(event) => {
              event.preventDefault();
              void create();
            }}
          >
            <div className="space-y-1.5">
              <label htmlFor={nameId} className="text-sm font-medium">
                Name
              </label>
              <input
                id={nameId}
                autoFocus
                className="h-10 w-full min-w-0 rounded-lg border border-input bg-background px-3 text-base outline-none focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring/50 disabled:opacity-50"
                value={name}
                placeholder="Project name"
                disabled={saving}
                onChange={(event) => setName(event.target.value)}
              />
            </div>
            <div className="space-y-1.5">
              <label htmlFor={descId} className="text-sm font-medium">
                Description
              </label>
              <textarea
                id={descId}
                rows={2}
                className="block w-full resize-y rounded-lg border bg-background px-3 py-2 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring"
                value={description}
                placeholder="Optional"
                disabled={saving}
                onChange={(event) => setDescription(event.target.value)}
              />
            </div>
            <div className="space-y-1.5">
              <label htmlFor={instructionsId} className="text-sm font-medium">
                Custom Instructions
              </label>
              <textarea
                id={instructionsId}
                rows={3}
                className="block max-h-[30dvh] w-full resize-y rounded-lg border bg-background px-3 py-2 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring"
                value={instructions}
                placeholder="Optional instructions for the AI"
                disabled={saving}
                onChange={(event) => setInstructions(event.target.value)}
              />
            </div>
            {error && (
              <p role="alert" className="text-sm text-destructive">
                {error}
              </p>
            )}
            <div className="flex flex-wrap justify-end gap-2">
              <Dialog.Close render={<Button type="button" variant="ghost" disabled={saving} />}>
                Cancel
              </Dialog.Close>
              <Button type="submit" disabled={saving || !name.trim()}>
                {saving ? "Creating…" : "Create"}
              </Button>
            </div>
          </form>
        </Dialog.Popup>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
