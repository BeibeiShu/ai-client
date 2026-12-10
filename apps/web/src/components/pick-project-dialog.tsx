"use client";

import { Dialog } from "@base-ui/react/dialog";
import { useEffect, useState } from "react";
import { Folder } from "lucide-react";

import { Button } from "@/components/ui/button";
import { api, type ProjectListItem } from "@/lib/api/client";

function errorMessage(error: unknown) {
  return error instanceof Error ? error.message : "The request failed.";
}

export function PickProjectDialog({
  currentProjectId,
  onSelect,
  onClose,
}: {
  currentProjectId: string | null | undefined;
  onSelect: (projectId: string | null) => void;
  onClose: () => void;
}) {
  const [projects, setProjects] = useState<ProjectListItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    api.projects(controller.signal)
      .then((page) => {
        if (!controller.signal.aborted) {
          setProjects(page.items);
          setLoading(false);
        }
      })
      .catch((err) => {
        if (!controller.signal.aborted) {
          setError(errorMessage(err));
          setLoading(false);
        }
      });
    return () => controller.abort();
  }, []);

  return (
    <Dialog.Root open onOpenChange={(open) => { if (!open) onClose(); }}>
      <Dialog.Portal>
        <Dialog.Backdrop className="fixed inset-0 z-50 bg-black/30 backdrop-blur-xs" />
        <Dialog.Popup className="fixed top-1/2 left-1/2 z-50 max-h-[calc(100dvh-2rem)] w-[calc(100%-2rem)] max-w-sm -translate-x-1/2 -translate-y-1/2 overflow-y-auto rounded-xl border bg-popover p-4 text-popover-foreground shadow-xl">
          <Dialog.Title className="text-base font-semibold">Move to project</Dialog.Title>
          <div className="mt-3 space-y-1">
            {loading && <p className="text-sm text-muted-foreground">Loading projects…</p>}
            {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
            {!loading && !error && projects.filter((p) => p.id !== currentProjectId).length === 0 && (
              <p className="text-sm text-muted-foreground">No other projects available.</p>
            )}
            {!loading && !error && projects.filter((p) => p.id !== currentProjectId).map((project) => (
              <button
                key={project.id}
                type="button"
                className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-sm hover:bg-accent"
                onClick={() => onSelect(project.id)}
              >
                <Folder className="size-4 shrink-0 text-muted-foreground" />
                <span className="min-w-0 flex-1 truncate">{project.name}</span>
                <span className="shrink-0 text-xs text-muted-foreground tabular-nums">{project.conversation_count}</span>
              </button>
            ))}
          </div>
          <div className="mt-4 flex justify-end">
            <Dialog.Close render={<Button variant="ghost" />}>Cancel</Dialog.Close>
          </div>
        </Dialog.Popup>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
