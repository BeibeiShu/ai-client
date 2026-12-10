"use client";

import { useEffect, useState } from "react";
import { ChevronDown, ChevronRight, Folder, Plus } from "lucide-react";

import { Button } from "@/components/ui/button";
import { api, type ProjectListItem } from "@/lib/api/client";

export const conversationDragType = "application/x-ai-client-conversation";
export const sourceProjectDragPrefix = "application/x-ai-client-source-project-";

function errorMessage(error: unknown) {
  return error instanceof Error ? error.message : "The request failed.";
}

export function ProjectsGroup({
  activeId,
  busy,
  acceptingDrops,
  onConversationDrop,
  onSelect,
  onNew,
  refreshKey,
}: {
  activeId: string | null;
  busy: boolean;
  acceptingDrops: boolean;
  onConversationDrop: (conversationId: string, projectId: string) => void;
  onSelect: (projectId: string) => void;
  onNew: () => void;
  refreshKey: number;
}) {
  const [dropTarget, setDropTarget] = useState<string | null>(null);
  const [collapsed, setCollapsed] = useState(false);
  const [items, setItems] = useState<ProjectListItem[]>([]);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const controller = new AbortController();
    let cancelled = false;
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setLoading(true);
    setError("");
    api.projects(controller.signal)
      .then((page) => {
        if (!controller.signal.aborted && !cancelled) {
          setItems(page.items);
          setLoading(false);
        }
      })
      .catch((err) => {
        if (!controller.signal.aborted && !cancelled) {
          setError(errorMessage(err));
          setLoading(false);
        }
      });
    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [refreshKey]);

  return (
    <div className="space-y-1">
      <div className="flex items-center gap-1 px-2">
        <button
          type="button"
          className="flex flex-1 items-center gap-1.5 py-1 text-xs font-medium text-muted-foreground hover:text-foreground"
          onClick={() => setCollapsed((v) => !v)}
          aria-expanded={!collapsed}
        >
          {collapsed ? <ChevronRight className="size-3.5" /> : <ChevronDown className="size-3.5" />}
          Projects
        </button>
        <Button variant="ghost" size="icon" className="size-6" aria-label="Create project" disabled={busy} onClick={onNew}>
          <Plus className="size-3.5" />
        </Button>
      </div>
      {!collapsed && (
        <>
          {error && <p role="alert" className="px-2 py-1 text-sm text-destructive">{error}</p>}
          {loading ? (
            <p className="px-2 text-sm text-muted-foreground">Loading…</p>
          ) : !items.length ? (
            <p className="px-2 text-sm text-muted-foreground">No projects yet.</p>
          ) : (
            <ul className="space-y-0.5">
              {items.map((item) => (
                <li
                  key={item.id}
                  onDragOver={(event) => {
                    const { types } = event.dataTransfer;
                    if (!acceptingDrops || !types.includes(conversationDragType)
                      || types.includes(sourceProjectDragPrefix + item.id)) return;
                    event.preventDefault();
                    event.dataTransfer.dropEffect = "move";
                    setDropTarget(item.id);
                  }}
                  onDragLeave={(event) => {
                    if (event.relatedTarget instanceof Node && event.currentTarget.contains(event.relatedTarget)) return;
                    setDropTarget((target) => target === item.id ? null : target);
                  }}
                  onDrop={(event) => {
                    setDropTarget(null);
                    if (!acceptingDrops || event.dataTransfer.types.includes(sourceProjectDragPrefix + item.id)) return;
                    const id = event.dataTransfer.getData(conversationDragType);
                    if (!id) return;
                    event.preventDefault();
                    onConversationDrop(id, item.id);
                  }}
                >
                  <button
                    type="button"
                    disabled={busy}
                    className={`flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-sm hover:bg-accent ${
                      activeId === item.id ? "bg-accent font-medium" : ""
                    } ${acceptingDrops && dropTarget === item.id ? "bg-accent ring-2 ring-inset ring-primary" : ""}`}
                    onClick={() => onSelect(item.id)}
                  >
                    <Folder className="size-3.5 shrink-0 text-muted-foreground" />
                    <span className="min-w-0 truncate">{item.name}</span>
                    <span className="ml-auto shrink-0 text-xs text-muted-foreground tabular-nums">
                      {item.conversation_count}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </div>
  );
}
