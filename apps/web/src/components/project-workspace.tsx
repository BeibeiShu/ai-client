"use client";

import { useEffect, useRef, useState } from "react";
import { Ellipsis, Pencil, Plus, Trash2, Upload, X } from "lucide-react";

import { conversationDragType, sourceProjectDragPrefix } from "@/components/projects-group";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { PickConversationDialog } from "@/components/pick-conversation-dialog";
import { Button } from "@/components/ui/button";
import {
  api,
  type Conversation,
  type ProjectDetail,
  type ProjectFile,
  type ProjectUpdate,
} from "@/lib/api/client";

function errorMessage(error: unknown) {
  return error instanceof Error ? error.message : "The request failed.";
}

export function ProjectWorkspace({
  projectId,
  refreshKey,
  updatingProject,
  onAddConversation,
  onMoveConversation,
  onRemoveConversation,
  moveError,
  busy,
  unread,
  streaming,
  onConversationSelect,
  onClose,
  onDeleted,
  activeConversationId,
}: {
  projectId: string;
  refreshKey: number;
  updatingProject: boolean;
  onAddConversation: (id: string) => Promise<boolean>;
  onMoveConversation: (id: string, projectId: string) => void;
  onRemoveConversation: (id: string) => void;
  moveError: string;
  busy: boolean;
  unread: ReadonlySet<string>;
  streaming: Pick<ReadonlySet<string>, "has">;
  onConversationSelect: (conversationId: string) => void;
  onClose: () => void;
  onDeleted: () => void;
  activeConversationId: string | null;
}) {
  const [project, setProject] = useState<ProjectDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const loadController = useRef<AbortController | null>(null);

  // Editing state
  const [editName, setEditName] = useState(false);
  const [nameDraft, setNameDraft] = useState("");
  const [editDesc, setEditDesc] = useState(false);
  const [descDraft, setDescDraft] = useState("");
  const [editInstructions, setEditInstructions] = useState(false);
  const [instructionsDraft, setInstructionsDraft] = useState("");
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState("");

  // Upload state
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState("");
  const [draggingFiles, setDraggingFiles] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);

  // New conversation
  const [showAddExisting, setShowAddExisting] = useState(false);
  const [creatingConv, setCreatingConv] = useState(false);

  function loadProject() {
    loadController.current?.abort();
    const controller = new AbortController();
    loadController.current = controller;
    setError("");
    api
      .project(projectId, controller.signal)
      .then((data) => {
        if (!controller.signal.aborted) {
          setProject(data);
          setLoading(false);
        }
      })
      .catch((err) => {
        if (!controller.signal.aborted) {
          setError(errorMessage(err));
          setLoading(false);
        }
      });

  }

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    loadProject();
    return () => loadController.current?.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectId, refreshKey]);

  async function saveField(field: keyof ProjectUpdate, value: string | null) {
    if (saving) return;
    setSaving(true);
    setSaveError("");
    try {
      const updated = await api.updateProject(projectId, bodyFor(field, value));
      setProject((prev) =>
        prev ? { ...prev, name: updated.name, description: updated.description, custom_instructions: updated.custom_instructions } : prev,
      );
    } catch (err) {
      setSaveError(errorMessage(err));
    } finally {
      setSaving(false);
    }
  }

  function bodyFor(field: keyof ProjectUpdate, value: string | null): ProjectUpdate {
    return { [field]: value };
  }

  function startEditName() {
    if (!project) return;
    setNameDraft(project.name);
    setEditName(true);
  }

  function doneEditName() {
    setEditName(false);
    if (project && nameDraft.trim() && nameDraft.trim() !== project.name) {
      void saveField("name", nameDraft.trim());
    }
  }

  function startEditDesc() {
    if (!project) return;
    setDescDraft(project.description ?? "");
    setEditDesc(true);
  }

  function doneEditDesc() {
    setEditDesc(false);
    if (project && descDraft.trim() !== (project.description ?? "")) {
      void saveField("description", descDraft.trim() || null);
    }
  }

  function startEditInstructions() {
    if (!project) return;
    setInstructionsDraft(project.custom_instructions ?? "");
    setEditInstructions(true);
  }

  function doneEditInstructions() {
    setEditInstructions(false);
    if (project && instructionsDraft.trim() !== (project.custom_instructions ?? "")) {
      void saveField("custom_instructions", instructionsDraft.trim() || null);
    }
  }

  async function uploadFiles(files: File[]) {
    if (!files.length || uploading || saving) return;
    setUploading(true);
    setUploadError("");
    const errors: string[] = [];
    const { signal } = new AbortController();
    try {
      for (const file of files) {
        try {
          await api.uploadProjectFile(projectId, file, signal);
        } catch (err) {
          const message = errorMessage(err);
          errors.push(files.length === 1 ? message : `${file.name}: ${message}`);
        }
      }
      if (errors.length < files.length) loadProject();
      setUploadError(errors.join("\n"));
    } finally {
      setUploading(false);
    }
  }

  async function handleDeleteFile(fileId: string) {
    if (saving || busy) return;
    if (!window.confirm("Delete this file?")) return;
    setSaving(true);
    try {
      await api.deleteProjectFile(projectId, fileId);
      loadProject();
    } catch (err) {
      setSaveError(errorMessage(err));
    } finally {
      setSaving(false);
    }
  }

  async function handleDeleteProject() {
    if (saving || busy) return;
    if (!window.confirm("Delete this project and all its files? Conversations will be preserved.")) return;
    setSaving(true);
    try {
      await api.deleteProject(projectId);
      onDeleted();
    } catch (err) {
      setSaveError(errorMessage(err));
      setSaving(false);
    }
  }

  async function handleCreateConversation() {
    if (creatingConv || busy) return;
    setSaveError("");
    setCreatingConv(true);
    try {
      const conv = await api.create(
        { project_id: projectId },
        new AbortController().signal,
      );
      onConversationSelect(conv.id);
    } catch (err) {
      setSaveError(errorMessage(err));
    } finally {
      setCreatingConv(false);
    }
  }

  if (loading) {
    return (
      <div className="flex h-full items-center justify-center p-4">
        <p className="text-sm text-muted-foreground">Loading project…</p>
      </div>
    );
  }

  if (error && !project) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-3 p-4">
        <p role="alert" className="text-sm text-destructive">{error}</p>
        <Button variant="outline" onClick={onClose}>Back</Button>
      </div>
    );
  }

  if (!project) return null;

  return (
    <div className="flex h-full flex-col overflow-y-auto">
      {/* Header */}
      <div className="flex items-center gap-2 border-b px-4 py-3">
        <button
          type="button"
          className="text-muted-foreground hover:text-foreground"
          onClick={onClose}
          aria-label="Close project"
        >
          <X className="size-4" />
        </button>
        {editName ? (
          <input
            autoFocus
            className="h-8 min-w-0 flex-1 rounded border bg-background px-2 text-sm font-semibold"
            value={nameDraft}
            onChange={(e) => setNameDraft(e.target.value)}
            onBlur={doneEditName}
            onKeyDown={(e) => {
              if (e.key === "Enter") doneEditName();
              if (e.key === "Escape") setEditName(false);
            }}
          />
        ) : (
          <h1
            className="min-w-0 flex-1 cursor-pointer truncate text-sm font-semibold hover:text-accent-foreground"
            onClick={startEditName}
            title="Click to rename"
          >
            {project.name}
          </h1>
        )}
        <Button variant="ghost" size="icon" aria-label="Rename project" className="size-7" disabled={saving} onClick={startEditName}>
          <Pencil className="size-3.5" />
        </Button>
      </div>

      <div className="flex-1 space-y-6 px-4 py-4">
        {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
        {saveError && <p role="alert" className="text-sm text-destructive">{saveError}</p>}

        {/* Description */}
        <section>
          <h3 className="mb-1.5 text-xs font-medium text-muted-foreground">Description</h3>
          {editDesc ? (
            <div className="flex flex-col gap-1">
              <textarea
                autoFocus
                rows={2}
                className="w-full resize-y rounded-lg border bg-background px-3 py-2 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring"
                value={descDraft}
                onChange={(e) => setDescDraft(e.target.value)}
                onBlur={doneEditDesc}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !e.shiftKey) {
                    e.preventDefault();
                    doneEditDesc();
                  }
                  if (e.key === "Escape") setEditDesc(false);
                }}
              />
            </div>
          ) : (
            <div
              className="cursor-pointer rounded-lg px-3 py-2 text-sm text-muted-foreground hover:bg-accent/50"
              onClick={startEditDesc}
            >
              {project.description?.trim() || "No description. Click to add one."}
            </div>
          )}
        </section>

        {/* Custom Instructions */}
        <section>
          <h3 className="mb-1.5 text-xs font-medium text-muted-foreground">Custom Instructions</h3>
          {editInstructions ? (
            <div className="flex flex-col gap-1">
              <textarea
                autoFocus
                rows={4}
                className="max-h-[30dvh] w-full resize-y rounded-lg border bg-background px-3 py-2 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring"
                value={instructionsDraft}
                onChange={(e) => setInstructionsDraft(e.target.value)}
                onBlur={doneEditInstructions}
                onKeyDown={(e) => {
                  if (e.key === "Escape") setEditInstructions(false);
                }}
              />
            </div>
          ) : (
            <div
              className="cursor-pointer rounded-lg px-3 py-2 text-sm text-muted-foreground hover:bg-accent/50 whitespace-pre-wrap"
              onClick={startEditInstructions}
            >
              {project.custom_instructions?.trim() || "No custom instructions. Click to add."}
            </div>
          )}
        </section>

        {/* Knowledge Files */}
        <section
          aria-labelledby="project-files-heading"
          className={`rounded-lg border border-dashed p-3 ${draggingFiles ? "border-primary bg-accent ring-1 ring-primary" : "border-border"}`}
          onDragOver={(event) => {
            if (!event.dataTransfer.types.includes("Files")) return;
            event.preventDefault();
            const canUpload = !uploading && !saving;
            event.dataTransfer.dropEffect = canUpload ? "copy" : "none";
            setDraggingFiles(canUpload);
          }}
          onDragLeave={(event) => {
            if (event.relatedTarget instanceof Node && event.currentTarget.contains(event.relatedTarget)) return;
            setDraggingFiles(false);
          }}
          onDrop={(event) => {
            if (!event.dataTransfer.types.includes("Files")) return;
            event.preventDefault();
            setDraggingFiles(false);
            void uploadFiles(Array.from(event.dataTransfer.files));
          }}
        >
          <div className="mb-1.5 flex items-center justify-between">
            <h3 id="project-files-heading" className="text-xs font-medium text-muted-foreground">Knowledge Files</h3>
            <Button
              variant="ghost"
              size="sm"
              className="h-6 gap-1 text-xs"
              disabled={uploading || saving}
              onClick={() => fileInputRef.current?.click()}
            >
              <Upload className="size-3" />
              Upload
            </Button>
            <input
              ref={fileInputRef}
              type="file"
              className="hidden"
              accept=".pdf,.docx,.xlsx,.pptx,.tsv,.mermaid,.mmd,.txt,.md,.csv,.json,.py,.ts,.tsx,.js,.jsx,.html,.css,.xml,.yaml,.yml,.toml,.sql,.sh,.java,.go,.rs,.c,.h,.cpp,.cs,.rb,.php,.png,.jpg,.jpeg,.webp,.gif"
              onChange={(event) => {
                const files = Array.from(event.currentTarget.files ?? []);
                event.currentTarget.value = "";
                void uploadFiles(files);
              }}
            />
          </div>
          {draggingFiles && <p role="status" className="text-sm text-accent-foreground">Drop files to upload.</p>}
          {uploadError && <p role="alert" className="whitespace-pre-line text-sm text-destructive">{uploadError}</p>}
          {uploading && <p className="text-sm text-muted-foreground">Uploading…</p>}
          {!project.files.length ? (
            <p className="text-sm text-muted-foreground">No files uploaded.</p>
          ) : (
            <ul className="space-y-1">
              {project.files.map((f: ProjectFile) => (
                <li key={f.id} className="flex items-center gap-2 rounded-lg px-3 py-1.5 text-sm hover:bg-accent/50">
                  <span className="min-w-0 flex-1 truncate">{f.filename}</span>
                  <span className="shrink-0 text-xs text-muted-foreground">
                    {f.rag_status === "ready" ? `${f.rag_chunk_count} chunks` : f.rag_status}
                  </span>
                  <Button
                    variant="ghost"
                    size="icon"
                    className="size-6 shrink-0"
                    aria-label={`Delete ${f.filename}`}
                    disabled={saving}
                    onClick={() => void handleDeleteFile(f.id)}
                  >
                    <Trash2 className="size-3" />
                  </Button>
                </li>
              ))}
            </ul>
          )}
        </section>

        {/* Conversations */}
        <section>
          <div className="mb-1.5 flex flex-wrap items-center justify-between gap-1">
            <h3 className="text-xs font-medium text-muted-foreground">Conversations</h3>
            <div className="flex flex-wrap gap-1">
              <Button type="button" variant="ghost" size="sm" disabled={busy || creatingConv || updatingProject}
                onClick={() => setShowAddExisting(true)}>
                Add existing
              </Button>
              <Button type="button" variant="outline" size="sm" disabled={busy || creatingConv}
                onClick={() => void handleCreateConversation()}>
                <Plus className="size-3.5" />
                {creatingConv ? "Creating…" : "New conversation"}
              </Button>
            </div>
          </div>
          {moveError && <p role="alert" className="mb-2 text-sm text-destructive">{moveError}</p>}
          {showAddExisting && (
            <PickConversationDialog
              disabled={busy || updatingProject}
              onSelect={onAddConversation}
              onClose={() => setShowAddExisting(false)}
            />
          )}
          {!project.conversations.length ? (
            <p className="text-sm text-muted-foreground">No conversations in this project yet.</p>
          ) : (
            <ul className="space-y-0.5">
              {project.conversations.map((c: Conversation) => (
                <li
                  key={c.id}
                  className={`flex items-center rounded-lg ${activeConversationId === c.id ? "bg-accent" : "hover:bg-accent/50"}`}
                  draggable={!busy && !streaming.has(c.id) && !updatingProject}
                  onDragStart={(event) => {
                    event.dataTransfer.effectAllowed = "move";
                    event.dataTransfer.setData(conversationDragType, c.id);
                    event.dataTransfer.setData(sourceProjectDragPrefix + project.id, project.id);
                  }}
                >
                  <button
                    type="button"
                    disabled={busy}
                    className={`min-w-0 flex-1 rounded-lg px-2 py-2 text-left text-sm ${activeConversationId === c.id ? "font-medium" : ""}`}
                    onClick={() => onConversationSelect(c.id)}
                  >
                    <span className="flex items-center gap-2">
                      <span className="min-w-0 truncate">{c.title}</span>
                      {unread.has(c.id) && <span className="size-2 shrink-0 rounded-full bg-primary"><span className="sr-only">Unread response</span></span>}
                    </span>
                    <time dateTime={c.updated_at} className="block text-xs text-muted-foreground">
                      {new Date(c.updated_at).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })}
                    </time>
                  </button>
                  <DropdownMenu>
                    <DropdownMenuTrigger render={<Button variant="ghost" size="icon" />} aria-label={`Actions for ${c.title}`} disabled={busy || streaming.has(c.id) || updatingProject}>
                      <Ellipsis />
                    </DropdownMenuTrigger>
                    <DropdownMenuContent align="end" className="w-max">
                      <DropdownMenuItem onClick={() => onMoveConversation(c.id, project.id)}>Move to another project</DropdownMenuItem>
                      <DropdownMenuItem onClick={() => onRemoveConversation(c.id)}>Remove from project</DropdownMenuItem>
                    </DropdownMenuContent>
                  </DropdownMenu>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>

      {/* Footer */}
      <div className="border-t px-4 py-3">
        <Button
          variant="outline"
          size="sm"
          className="w-full text-destructive hover:bg-destructive/10"
          disabled={saving || busy}
          onClick={() => void handleDeleteProject()}
        >
          <Trash2 className="size-3.5" />
          Delete Project
        </Button>
      </div>
    </div>
  );
}
