"use client";

import { useMemo, useState } from "react";
import { ChevronDown, ChevronRight, FileText, Folder } from "lucide-react";

import { Button } from "@/components/ui/button";
import type { ArchiveManifest } from "@/lib/api/client";
import { buildArchiveTree, type ArchiveTreeNode } from "@/lib/archive-tree";

function formatSize(bytes: number) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function ArchivePicker({ manifest, onSelection, onPreview, activePath, preview, previewLoading, previewError, disabled = false }: {
  manifest: ArchiveManifest;
  onSelection: (paths: string[]) => void;
  onPreview: (path: string) => void;
  activePath?: string;
  preview?: { text: string; truncated: boolean };
  previewLoading: boolean;
  previewError?: string;
  disabled?: boolean;
}) {
  const [expanded, setExpanded] = useState<Set<string>>(() => new Set());
  const tree = useMemo(() => buildArchiveTree(manifest.entries), [manifest.entries]);
  const selected = useMemo(() => new Set(manifest.selected_paths), [manifest.selected_paths]);

  function toggleEntry(path: string, checked: boolean) {
    const next = new Set(selected);
    if (checked) next.add(path);
    else next.delete(path);
    onSelection([...next]);
  }

  function toggleDirectory(node: ArchiveTreeNode, checked: boolean) {
    const next = new Set(selected);
    const descendants = manifest.entries.filter((entry) => entry.path.startsWith(`${node.path}/`)).map((entry) => entry.path);
    for (const path of descendants) {
      if (checked) next.add(path);
      else next.delete(path);
    }
    onSelection([...next]);
  }

  function renderNode(node: ArchiveTreeNode, depth = 0) {
    if (node.entry) return (
      <li key={node.path} className="flex min-w-0 items-center gap-2 rounded px-1 py-0.5 hover:bg-muted/70" style={{ paddingLeft: `${depth * 1.125 + 0.25}rem` }}>
        <input type="checkbox" aria-label={`Include ${node.path}`} checked={selected.has(node.path)} disabled={disabled}
          onChange={(event) => toggleEntry(node.path, event.currentTarget.checked)} className="size-4 shrink-0 accent-primary" />
        <FileText aria-hidden="true" className="size-3.5 shrink-0 text-muted-foreground" />
        <button type="button" className={`min-w-0 flex-1 truncate text-left text-xs hover:underline ${activePath === node.path ? "font-semibold text-foreground" : "text-muted-foreground"}`}
          title={node.path} onClick={() => onPreview(node.path)}>{node.name}</button>
        <span className="shrink-0 text-[10px] tabular-nums text-muted-foreground">{formatSize(node.entry.size_bytes)}</span>
      </li>
    );

    const children = node.children ?? [];
    const paths = manifest.entries.filter((entry) => entry.path.startsWith(`${node.path}/`)).map((entry) => entry.path);
    const count = paths.filter((path) => selected.has(path)).length;
    const isOpen = expanded.has(node.path);
    return (
      <li key={node.path}>
        <div className="flex min-w-0 items-center gap-1 rounded px-1 py-0.5 hover:bg-muted/70" style={{ paddingLeft: `${depth * 1.125 + 0.125}rem` }}>
          <button type="button" className="grid size-5 shrink-0 place-items-center rounded hover:bg-background" aria-label={`${isOpen ? "Collapse" : "Expand"} ${node.name}`} aria-expanded={isOpen}
            onClick={() => setExpanded((previous) => {
              const next = new Set(previous);
              if (isOpen) next.delete(node.path);
              else next.add(node.path);
              return next;
            })}>
            {isOpen ? <ChevronDown className="size-3.5" /> : <ChevronRight className="size-3.5" />}
          </button>
          <input type="checkbox" aria-label={`Include folder ${node.path}`} checked={paths.length > 0 && count === paths.length} disabled={disabled}
            title={`${count} of ${paths.length} files selected`} onChange={(event) => toggleDirectory(node, event.currentTarget.checked)} className="size-4 shrink-0 accent-primary" />
          <Folder aria-hidden="true" className="size-3.5 shrink-0 text-amber-600 dark:text-amber-400" />
          <span className="min-w-0 flex-1 truncate text-xs font-medium" title={node.path}>{node.name}</span>
          <span className="shrink-0 text-[10px] text-muted-foreground">{count}/{paths.length}</span>
        </div>
        {isOpen && <ul>{children.map((child) => renderNode(child, depth + 1))}</ul>}
      </li>
    );
  }

  const selectedCount = manifest.selected_paths.length;
  return (
    <section aria-label="ZIP contents" className="mt-2 w-full min-w-0 space-y-2 border-t pt-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-xs font-medium">{selectedCount} of {manifest.entries.length} files selected</p>
        <div className="flex gap-1">
          <Button type="button" size="xs" variant="ghost" disabled={disabled || selectedCount === manifest.entries.length}
            onClick={() => onSelection(manifest.entries.map(({ path }) => path))}>Select all</Button>
          <Button type="button" size="xs" variant="ghost" disabled={disabled || !selectedCount} onClick={() => onSelection([])}>Clear</Button>
        </div>
      </div>
      {manifest.ignored_count > 0 && <p className="text-xs text-muted-foreground">{manifest.ignored_count} unsupported or unsafe entries were skipped.</p>}
      <div className="max-h-52 overflow-auto rounded-lg border bg-background p-1">
        {manifest.entries.length ? <ul>{tree.map((node) => renderNode(node))}</ul> : <p className="p-3 text-xs text-muted-foreground">No supported files were found in this ZIP.</p>}
      </div>
      {activePath && <div className="min-w-0 rounded-lg border bg-background">
        <div className="border-b px-3 py-2 text-xs font-medium [overflow-wrap:anywhere]">{activePath}</div>
        {previewLoading ? <p role="status" className="p-3 text-xs text-muted-foreground">Loading preview…</p>
          : previewError ? <p role="alert" className="p-3 text-xs text-destructive">{previewError}</p>
            : preview && <>
              <pre className="max-h-56 overflow-auto whitespace-pre-wrap p-3 text-xs [overflow-wrap:anywhere]">{preview.text}</pre>
              {preview.truncated && <p className="border-t px-3 py-2 text-xs text-muted-foreground">Preview truncated.</p>}
            </>}
      </div>}
    </section>
  );
}
