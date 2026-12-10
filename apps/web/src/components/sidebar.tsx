"use client";

import { useEffect, useRef, useState, type Ref } from "react";
import { Ellipsis, LogOut, Plus, Search, Settings, Users } from "lucide-react";

import { conversationDragType, ProjectsGroup, sourceProjectDragPrefix } from "@/components/projects-group";
import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { api, type Conversation, type ConversationSearchItem } from "@/lib/api/client";

function errorMessage(error: unknown) {
  return error instanceof Error ? error.message : "The request failed.";
}

export function Sidebar({ activeId, select, onChange, updated, busy, unread, streaming, username, openAccount, openUserManagement, openSettings, logout, loggingOut, searchInput, projectRefreshKey, activeProjectId, onProjectSelect, onNewProject, onMoveToProject, onDropConversation, updatingProject }: {
  onMoveToProject: (conversation: Conversation) => void;
  onDropConversation: (conversationId: string, projectId: string | null) => void;
  updatingProject: boolean;
  projectRefreshKey?: number;
  activeProjectId?: string | null;
  onProjectSelect?: (projectId: string) => void;
  onNewProject?: () => void;
  activeId: string | null;
  username: string;
  openAccount: () => void;
  openUserManagement?: () => void;
  openSettings: () => void;
  logout: () => void;
  loggingOut: boolean;
  updated: number;
  busy: boolean;
  unread: ReadonlySet<string>;
  streaming: Pick<ReadonlySet<string>, "has">;
  select: (id: string | null, messageId?: string | null) => void;
  searchInput: Ref<HTMLInputElement>;
  onChange: (id: string, conversation: Conversation | null) => void;
}) {
  const [query, setQuery] = useState("");
  const searchQuery = query.trim();
  const [overConversations, setOverConversations] = useState(false);
  const [search, setSearch] = useState<{ query: string; items?: ConversationSearchItem[]; error?: string }>();

  const [items, setItems] = useState<Conversation[]>([]);
  const unassignedItems = items.filter((item) => item.project_id === null);
  const [cursor, setCursor] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [revision, setRevision] = useState(0);
  const [edit, setEdit] = useState<{ id: string; title: string } | null>(null);
  const [saving, setSaving] = useState(false);
  const acceptingDrops = !busy && !saving && !updatingProject;
  const [loadingMore, setLoadingMore] = useState(false);
  const pageRequest = useRef<AbortController | null>(null);
  const hasLoaded = useRef(false);

  useEffect(() => {
    if (!searchQuery) return;
    const controller = new AbortController();
    const timer = setTimeout(async () => {
      try {
        const items = await api.searchConversations(searchQuery, controller.signal);
        if (!controller.signal.aborted) setSearch({ query: searchQuery, items });
      } catch (error) {
        if (!controller.signal.aborted) setSearch({ query: searchQuery, error: errorMessage(error) });
      }
    }, 300);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [searchQuery]);

  useEffect(() => () => pageRequest.current?.abort(), []);

  useEffect(() => {
    const controller = new AbortController();
    const timer = setTimeout(() => {
      api.conversations({}, controller.signal).then((page) => {
        if (controller.signal.aborted) return;
        pageRequest.current?.abort();
        pageRequest.current = null;
        setLoadingMore(false);
        hasLoaded.current = true;
        setItems(page.items);
        setCursor(page.next_cursor ?? null);
      }).catch((error) => {
        if (!controller.signal.aborted && !hasLoaded.current) setError(errorMessage(error));
      }).finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    }, 0);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [revision, updated]);

  function refresh() {
    pageRequest.current?.abort();
    pageRequest.current = null;
    setLoadingMore(false);
    hasLoaded.current = false;
    setLoading(true);
    setError("");
    setRevision((value) => value + 1);
  }

  async function loadMore() {
    if (!cursor || pageRequest.current) return;
    const controller = new AbortController();
    pageRequest.current = controller;
    setLoadingMore(true);
    setError("");
    try {
      const page = await api.conversations({ cursor }, controller.signal);
      if (controller.signal.aborted) return;
      setItems((previous) => [...previous, ...page.items.filter((item) => !previous.some(({ id }) => id === item.id))]);
      setCursor(page.next_cursor ?? null);
    } catch (error) {
      if (!controller.signal.aborted) setError(errorMessage(error));
    } finally {
      if (!controller.signal.aborted) {
        pageRequest.current = null;
        setLoadingMore(false);
      }
    }
  }

  async function rename() {
    if (!edit?.title.trim() || saving || busy) return;
    setSaving(true);
    setError("");
    try {
      const conversation = await api.updateConversation(edit.id, { title: edit.title.trim() });
      setEdit(null);
      onChange(edit.id, conversation);
      refresh();
    } catch (error) {
      setError(errorMessage(error));
    } finally {
      setSaving(false);
    }
  }

  async function remove(item: Conversation) {
    if (saving || busy || streaming.has(item.id) || !window.confirm(`Delete “${item.title}”?`)) return;
    setSaving(true);
    setError("");
    try {
      await api.remove(item.id);
      onChange(item.id, null);
      refresh();
    } catch (error) {
      setError(errorMessage(error));
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="flex h-full min-h-0 flex-col gap-5 p-4">
      <div data-slot="sidebar-header" className="flex min-w-0 items-center gap-2.5 px-1 text-sm font-semibold tracking-tight">
        <span aria-hidden="true" className="grid size-7 shrink-0 place-items-center rounded-lg bg-primary text-xs text-primary-foreground">AI</span>
        <span className="min-w-0 flex-1 truncate">AI Client</span>
        {openUserManagement && <Button size="icon" variant="ghost" title="User management"
          aria-label="User management" aria-haspopup="dialog" onClick={openUserManagement}><Users /></Button>}
      </div>
      <Button variant="outline" className="w-full justify-start" disabled={busy} onClick={() => select(null)}><Plus /> New Chat</Button>
      <div className="flex items-center gap-2 rounded-md border bg-background px-3 text-muted-foreground focus-within:ring-2 focus-within:ring-ring">
        <Search className="size-4 shrink-0" />
        <input ref={searchInput} aria-keyshortcuts="Control+K Meta+K" aria-label="Search conversations" placeholder="Search conversations" maxLength={1000} value={query}
          onChange={(event) => {
            if (event.target.value.trim() !== searchQuery) setSearch(undefined);
            setQuery(event.target.value);
          }}
          className="h-9 min-w-0 w-full bg-transparent text-sm text-foreground outline-none" />
        {query && (
          <button type="button" aria-label="Clear search" className="shrink-0 px-1 text-lg"
            onClick={(event) => {
              event.currentTarget.parentElement?.querySelector("input")?.focus();
              setQuery("");
              setSearch(undefined);
            }}>×</button>
        )}
      </div>
      <div className="border-b pb-3">
        <ProjectsGroup
          activeId={activeProjectId ?? null}
          busy={busy}
          acceptingDrops={acceptingDrops}
          onConversationDrop={onDropConversation}
          onSelect={(id) => onProjectSelect?.(id)}
          onNew={() => onNewProject?.()}
          refreshKey={projectRefreshKey ?? 0}
        />
      </div>
      <nav
        aria-label="Conversations"
        className={`min-h-0 flex-1 touch-pan-y overflow-y-auto overscroll-contain rounded-lg ${acceptingDrops && !searchQuery && overConversations ? "bg-accent ring-2 ring-inset ring-primary" : ""}`}
        onDragOver={(event) => {
          const { types } = event.dataTransfer;
          if (!acceptingDrops || searchQuery || !types.includes(conversationDragType)
            || !types.some((type) => type.startsWith(sourceProjectDragPrefix))) return;
          event.preventDefault();
          event.dataTransfer.dropEffect = "move";
          setOverConversations(true);
        }}
        onDragLeave={(event) => {
          if (event.relatedTarget instanceof Node && event.currentTarget.contains(event.relatedTarget)) return;
          setOverConversations(false);
        }}
        onDrop={(event) => {
          setOverConversations(false);
          if (!acceptingDrops || searchQuery
            || !event.dataTransfer.types.some((type) => type.startsWith(sourceProjectDragPrefix))) return;
          const id = event.dataTransfer.getData(conversationDragType);
          if (!id) return;
          event.preventDefault();
          onDropConversation(id, null);
        }}
      >
        {searchQuery ? (
          <>
            <h2 className="px-2 pb-2 text-xs font-medium text-muted-foreground">Search results</h2>
            {search?.query !== searchQuery ? <p role="status" className="px-2 text-sm text-muted-foreground">Searching…</p>
              : search.error ? <p role="alert" className="px-2 text-sm text-destructive">{search.error}</p>
              : !search.items?.length ? <p className="px-2 text-sm text-muted-foreground">No matches found.</p>
              : <ul className="space-y-1">
                {search.items.map((item) => (
                  <li key={item.conversation_id}>
                    <button type="button" disabled={busy} className="w-full rounded-lg px-2 py-2 text-left hover:bg-accent"
                      onClick={() => select(item.conversation_id, item.matched_message_id)}>
                      <span className="flex items-center gap-2">
                            <span className="min-w-0 truncate text-sm font-medium">{item.title}</span>
                            {unread.has(item.conversation_id) && <span className="size-2 shrink-0 rounded-full bg-primary"><span className="sr-only">Unread response</span></span>}
                          </span>
                      {item.snippet && <span className="line-clamp-2 text-xs text-muted-foreground">{item.snippet}</span>}
                    </button>
                  </li>
                ))}
              </ul>}
          </>
        ) : (
          <>
            <h2 className="px-2 pb-2 text-xs font-medium text-muted-foreground">Conversations</h2>
            {error && <p role="alert" className="px-2 py-1 text-sm text-destructive">{error}</p>}
            {loading ? <p className="px-2 text-sm text-muted-foreground">Loading…</p> : (
              <ul className="space-y-1">
                {unassignedItems.map((item) => (
                  <li key={item.id}
                    draggable={!busy && !streaming.has(item.id) && !saving && !updatingProject && edit?.id !== item.id}
                    onDragStart={(event) => {
                      event.dataTransfer.effectAllowed = "move";
                      event.dataTransfer.setData(conversationDragType, item.id);
                    }}
                    className={`flex items-center rounded-lg ${activeId === item.id ? "bg-sidebar-accent" : "bg-sidebar hover:bg-sidebar-accent"}`}>
                    {edit?.id === item.id ? (
                      <form className="w-full space-y-2 p-2" onSubmit={(event) => { event.preventDefault(); void rename(); }}>
                        <input autoFocus aria-label="Conversation title" className="w-full rounded border bg-background px-2 py-1 text-sm"
                          value={edit.title} onChange={(event) => setEdit({ ...edit, title: event.target.value })}
                          onKeyDown={(event) => { if (event.key === "Escape" && !saving) setEdit(null); }} />
                        <Button size="sm" type="submit" disabled={saving || busy || !edit.title.trim()}>Save</Button>{" "}
                        <Button size="sm" type="button" variant="ghost" disabled={saving || busy} onClick={() => setEdit(null)}>Cancel</Button>
                      </form>
                    ) : (
                      <>
                        <button className="min-w-0 flex-1 px-2 py-2 text-left" aria-current={activeId === item.id ? "true" : undefined} disabled={busy} onClick={() => select(item.id)}>
                          <span className="flex items-center gap-2">
                            <span className="min-w-0 truncate text-sm font-medium">{item.title}</span>
                            {unread.has(item.id) && <span className="size-2 shrink-0 rounded-full bg-primary"><span className="sr-only">Unread response</span></span>}
                          </span>
                          <time dateTime={item.updated_at} className="block text-xs text-muted-foreground">{new Date(item.updated_at).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })}</time>
                        </button>
                        <DropdownMenu>
                          <DropdownMenuTrigger render={<Button variant="ghost" size="icon" />} aria-label={`Actions for ${item.title}`} disabled={saving || busy || streaming.has(item.id) || updatingProject}>
                            <Ellipsis />
                          </DropdownMenuTrigger>
                          <DropdownMenuContent align="end" className="w-max">
                            <DropdownMenuItem onClick={() => setEdit({ id: item.id, title: item.title })}>Rename</DropdownMenuItem>
                            <DropdownMenuItem onClick={() => onMoveToProject(item)}>Move to project</DropdownMenuItem>
                            <DropdownMenuItem variant="destructive" onClick={() => void remove(item)}>Delete</DropdownMenuItem>
                          </DropdownMenuContent>
                        </DropdownMenu>
                      </>
                    )}
                  </li>
                ))}
              </ul>
            )}
            {!loading && !error && !unassignedItems.length && !cursor && <p className="px-2 text-sm text-muted-foreground">No conversations found.</p>}
            {!loading && cursor && <Button variant="ghost" className="mt-2 w-full" disabled={loadingMore} onClick={() => void loadMore()}>Load more</Button>}
          </>
        )}
      </nav>
      <footer className="flex shrink-0 items-center justify-between gap-2 overflow-hidden border-t pt-3">
        <Button variant="ghost" size="sm" className="min-w-0 flex-1 truncate justify-start px-2 text-muted-foreground"
          disabled={loggingOut} onClick={openAccount} title={username} aria-label={`Account: ${username}`} aria-haspopup="dialog">
          <span className="truncate">{username}</span>
        </Button>
        <Button variant="ghost" size="sm" className="shrink-0" disabled={loggingOut} onClick={openSettings} aria-haspopup="dialog">
          <Settings /> Settings
        </Button>
        <Button variant="ghost" size="sm" className="shrink-0" disabled={loggingOut} onClick={logout}>
          <LogOut /> {loggingOut ? "Signing out…" : "Sign out"}
        </Button>
      </footer>
    </div>
  );
}
