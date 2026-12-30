"use client";

import { type RefObject, useEffect, useEffectEvent, useRef, useState } from "react";
import { ArrowUp, FileArchive, FileText, LoaderCircle, Plus, Square, X } from "lucide-react";

import { ArchivePicker } from "./archive-picker";
import { RagBadge } from "./message";
import { Button } from "@/components/ui/button";
import { api, fileUrl, type ArchiveManifest, type FileMetadata } from "@/lib/api/client";

type Upload = {
  id: number; name: string; file?: FileMetadata; error?: string; progress?: number;
  archive?: ArchiveManifest; archiveLoading?: boolean; selectionSaving?: boolean; selectionError?: string;
  activePath?: string; preview?: { text: string; truncated: boolean }; previewLoading?: boolean; previewError?: string;
};

function isZipName(name: string) { return name.toLowerCase().endsWith(".zip"); }
function isZip(file: File) { return file.type === "application/zip" || isZipName(file.name); }
function errorMessage(error: unknown) { return error instanceof Error ? error.message : "The request failed."; }
type Props = {
  dropTarget: RefObject<HTMLElement | null>;
  textareaRef: RefObject<HTMLTextAreaElement | null>;
  model?: { display_name: string; capabilities: { vision: boolean } };
  ready: boolean;
  busy: boolean;
  stopping: boolean;
  onSend: (text: string, files: FileMetadata[]) => boolean;
  onStop: () => void;
};

export function Composer({ dropTarget, textareaRef, model, ready, busy, stopping, onSend, onStop }: Props) {
  const [draft, setDraft] = useState("");
  const [uploads, setUploads] = useState<Upload[]>([]);
  const [warning, setWarning] = useState("");
  const [draggingFiles, setDraggingFiles] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const requests = useRef(new Map<number, AbortController>());
  const previews = useRef(new Map<number, AbortController>());
  const selectionVersions = useRef(new Map<number, number>());
  const sequence = useRef(0);
  const canAttach = !!model && !busy;
  const imagesUnsupported = !model?.capabilities.vision && uploads.some(({ file }) => file?.kind === "image");
  const canSend = ready && !busy && !!model && (draft.trim().length > 0 || uploads.length > 0)
    && !imagesUnsupported && uploads.every(({ file, archive, archiveLoading, selectionSaving, selectionError, error }) =>
      !!file && !error && (file.kind !== "archive" || (!!archive && !archiveLoading && !selectionSaving && !selectionError)));

  useEffect(() => {
    const activeRequests = requests.current;
    const activePreviews = previews.current;
    return () => {
      activeRequests.forEach((controller) => controller.abort());
      activeRequests.clear();
      activePreviews.forEach((controller) => controller.abort());
      activePreviews.clear();
    };
  }, []);

  function addFiles(files: File[]) {
    if (!model || busy) return;
    const allowed = files.filter((file) => model.capabilities.vision || !file.type.startsWith("image/"));
    setWarning(allowed.length < files.length ? "The selected model does not support images." : "");
    for (const file of allowed) {
      const id = sequence.current++;
      const controller = new AbortController();
      requests.current.set(id, controller);
      const isArchive = isZip(file);
      setUploads((previous) => [...previous, { id, name: file.name, progress: 0, archiveLoading: isArchive }]);
      void api.uploadWithProgress(file, controller.signal, (progress) => {
        setUploads((previous) => previous.map((item) => item.id === id ? { ...item, progress } : item));
      }).then(async (uploaded) => {
        if (controller.signal.aborted) return;
        setUploads((previous) => previous.map((item) => item.id === id ? { ...item, file: uploaded } : item));
        if (!isArchive) return;
        try {
          const manifest = await api.previewArchive(uploaded.id, controller.signal);
          if (!controller.signal.aborted) setUploads((previous) => previous.map((item) => item.id === id
            ? { ...item, archive: manifest, archiveLoading: false }
            : item));
        } catch (error: unknown) {
          if (!controller.signal.aborted) setUploads((previous) => previous.map((item) => item.id === id
            ? { ...item, archiveLoading: false, error: errorMessage(error) }
            : item));
        }
      }).catch((error: unknown) => {
        if (controller.signal.aborted) return;
        setUploads((previous) => previous.map((item) => item.id === id
          ? { ...item, archiveLoading: false, error: errorMessage(error) }
          : item));
      }).finally(() => requests.current.delete(id));
    }
  }

  function changeArchiveSelection(id: number, paths: string[]) {
    const item = uploads.find((upload) => upload.id === id);
    if (!item?.file || !item.archive) return;
    const previousPaths = item.archive.selected_paths;
    const version = (selectionVersions.current.get(id) ?? 0) + 1;
    selectionVersions.current.set(id, version);
    setUploads((previous) => previous.map((upload) => upload.id === id && upload.archive
      ? { ...upload, archive: { ...upload.archive, selected_paths: paths }, selectionSaving: true, selectionError: "" }
      : upload));
    void api.selectArchivePaths(item.file.id, paths).then((manifest) => {
      if (selectionVersions.current.get(id) !== version) return;
      setUploads((previous) => previous.map((upload) => upload.id === id
        ? { ...upload, archive: manifest, selectionSaving: false, selectionError: "" }
        : upload));
    }).catch((error: unknown) => {
      if (selectionVersions.current.get(id) !== version) return;
      setUploads((previous) => previous.map((upload) => upload.id === id
        ? { ...upload, archive: upload.archive ? { ...upload.archive, selected_paths: previousPaths } : upload.archive,
          selectionSaving: false, selectionError: errorMessage(error) }
        : upload));
    });
  }

  function previewArchivePath(id: number, fileId: string, path: string) {
    previews.current.get(id)?.abort();
    const controller = new AbortController();
    previews.current.set(id, controller);
    setUploads((previous) => previous.map((item) => item.id === id
      ? { ...item, activePath: path, preview: undefined, previewLoading: true, previewError: "" }
      : item));
    void api.previewArchivePath(fileId, path, controller.signal).then((preview) => {
      if (controller.signal.aborted) return;
      setUploads((previous) => previous.map((item) => item.id === id
        ? { ...item, preview: { text: preview.text, truncated: preview.truncated }, previewLoading: false }
        : item));
    }).catch((error: unknown) => {
      if (controller.signal.aborted) return;
      setUploads((previous) => previous.map((item) => item.id === id
        ? { ...item, previewLoading: false, previewError: errorMessage(error) }
        : item));
    });
  }

  const addDroppedFiles = useEffectEvent((files: FileList) => addFiles(Array.from(files)));

  useEffect(() => {
    const target = dropTarget.current;
    if (!target) return;

    function dragOver(event: DragEvent) {
      if (!event.dataTransfer?.types.includes("Files")) return;
      event.preventDefault();
      event.dataTransfer.dropEffect = canAttach ? "copy" : "none";
      setDraggingFiles(canAttach);
    }

    function dragLeave(event: DragEvent) {
      if (event.relatedTarget instanceof Node && target?.contains(event.relatedTarget)) return;
      setDraggingFiles(false);
    }

    function drop(event: DragEvent) {
      if (!event.dataTransfer?.types.includes("Files")) return;
      event.preventDefault();
      setDraggingFiles(false);
      if (canAttach) addDroppedFiles(event.dataTransfer.files);
    }

    target.addEventListener("dragover", dragOver);
    target.addEventListener("dragleave", dragLeave);
    target.addEventListener("drop", drop);
    return () => {
      target.removeEventListener("dragover", dragOver);
      target.removeEventListener("dragleave", dragLeave);
      target.removeEventListener("drop", drop);
    };
  }, [canAttach, dropTarget]);

  return (
    <form className={`mx-auto max-w-3xl rounded-2xl border bg-card p-2 text-card-foreground shadow-sm focus-within:ring-2 focus-within:ring-ring ${draggingFiles && canAttach ? "ring-2 ring-ring" : ""}`}
      onSubmit={(event) => {
        event.preventDefault();
        if (!canSend) return;
        const files = uploads.flatMap(({ file }) => file ? [file] : []);
        if (onSend(draft.trim(), files)) {
          setDraft("");
          setUploads([]);
          setWarning("");
        }
      }}>
      {!!uploads.length && <ul className={`flex flex-wrap gap-2 overflow-auto px-1 pb-2 ${uploads.some(({ name, file }) => isZipName(name) || file?.kind === "archive") ? "max-h-[55vh]" : "max-h-32"}`}>
        {uploads.map(({ id, name, file, error, progress, archive, archiveLoading, selectionSaving, selectionError, activePath, preview, previewLoading, previewError }) => (
          <li key={id} className={`${isZipName(name) || file?.kind === "archive" ? "w-full" : "max-w-full"} rounded-lg border bg-muted/40 px-2 py-1 text-sm`}>
            <div className="flex max-w-full items-center gap-2">
              {(!file || archiveLoading) && !error && <LoaderCircle aria-label={file ? "Parsing archive" : "Uploading"} className="size-4 shrink-0 animate-spin" />}
              {file?.kind === "image" && (
                // eslint-disable-next-line @next/next/no-img-element -- API uploads use a runtime origin.
                <img src={fileUrl(file.id)} alt="" className="size-8 shrink-0 rounded object-cover" />
              )}
              {file?.kind === "document" && <FileText className="size-4 shrink-0" />}
              {(isZipName(name) || file?.kind === "archive") && <FileArchive className="size-4 shrink-0 text-amber-700 dark:text-amber-400" />}
              <span className="min-w-0 max-w-48 truncate" title={name}>{name}</span>
              {file && <RagBadge {...file} />}
              {!file && !error && <span role="status" className="shrink-0 text-xs text-muted-foreground">Uploading {progress ?? 0}%</span>}
              {file && archiveLoading && <span role="status" className="shrink-0 text-xs text-muted-foreground">Reading ZIP contents…</span>}
              {archive && <span className="shrink-0 text-xs text-muted-foreground">{archive.entries.length} files</span>}
              {selectionSaving && <span role="status" className="shrink-0 text-xs text-muted-foreground">Saving selection…</span>}
              <Button type="button" size="icon" variant="ghost" aria-label={`Remove ${name}`} onClick={() => {
                requests.current.get(id)?.abort();
                previews.current.get(id)?.abort();
                selectionVersions.current.set(id, (selectionVersions.current.get(id) ?? 0) + 1);
                setUploads((previous) => previous.filter((item) => item.id !== id));
              }}><X /></Button>
            </div>
            {!file && !error && <div role="progressbar" aria-label={`Uploading ${name}`} aria-valuemin={0} aria-valuemax={100} aria-valuenow={progress ?? 0}
              className="mt-1 h-1 overflow-hidden rounded bg-muted"><div className="h-full bg-primary transition-[width]" style={{ width: `${progress ?? 0}%` }} /></div>}
            {error && <p role="alert" className="max-w-64 pb-2 text-xs text-destructive">{error}</p>}
            {selectionError && <p role="alert" className="pb-1 text-xs text-destructive">Selection could not be saved: {selectionError}</p>}
            {archive && file && <ArchivePicker manifest={archive} onSelection={(paths) => changeArchiveSelection(id, paths)}
              onPreview={(path) => previewArchivePath(id, file.id, path)} activePath={activePath} preview={preview}
              previewLoading={!!previewLoading} previewError={previewError} disabled={busy || !!selectionSaving} />}
          </li>
        ))}
      </ul>}
      {(imagesUnsupported || warning) && <p role="alert" className="px-2 text-sm text-destructive">
        {imagesUnsupported ? "Remove image attachments or select a model with vision." : warning}
      </p>}
      <div className="flex items-end gap-1">
        <input ref={input} type="file" hidden multiple
          accept={model?.capabilities.vision
            ? "text/*,.json,.yaml,.yml,.toml,.pdf,.docx,.xlsx,.pptx,.tsv,.mermaid,.mmd,.zip,image/png,image/jpeg,image/webp,image/gif"
            : "text/*,.json,.yaml,.yml,.toml,.pdf,.docx,.xlsx,.pptx,.tsv,.mermaid,.mmd,.zip"}
          onChange={(event) => {
            addFiles(Array.from(event.target.files ?? []));
            event.target.value = "";
          }} />
        <Button type="button" size="icon" variant="ghost" aria-label="Attach files" disabled={!canAttach}
          onClick={() => input.current?.click()}><Plus /></Button>
        <textarea ref={textareaRef} aria-label="Message" rows={1} value={draft} disabled={busy}
          placeholder={model ? `Message ${model.display_name}` : "Select a model to start chatting"}
          className="field-sizing-content block max-h-36 min-w-0 flex-1 resize-none overflow-y-auto bg-transparent px-1 py-1.5 text-base outline-none"
          onChange={(event) => setDraft(event.target.value)}
          onPaste={(event) => {
            const clipboard = event.clipboardData;
            const itemImages = Array.from(clipboard?.items ?? []).flatMap((item) => {
              if (item.kind !== "file" || !item.type.startsWith("image/")) return [];
              const file = item.getAsFile();
              return file ? [file] : [];
            });
            const images = itemImages.length ? itemImages : Array.from(clipboard?.files ?? [])
              .filter((file) => file.type.startsWith("image/"));
            if (!images.length) return;

            if (!clipboard?.getData("text/plain")) event.preventDefault();
            const timestamp = Date.now();
            addFiles(images.map((file, index) => {
              if (file.name && !/^image\.[a-z0-9]+$/i.test(file.name)) return file;
              const extension = file.type.slice("image/".length);
              const name = `pasted-image-${timestamp}-${sequence.current + index}.${extension}`;
              return new File([file], name, { type: file.type, lastModified: file.lastModified });
            }));
          }}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
              event.preventDefault();
              event.currentTarget.form?.requestSubmit();
            }
          }} />
        <div className="flex shrink-0 items-center gap-1">
          {busy ? <Button type="button" size="icon" className="rounded-xl" aria-label={stopping ? "Stopping" : "Stop response"}
            disabled={stopping} onClick={onStop}>{stopping ? <LoaderCircle className="animate-spin" /> : <Square />}</Button>
            : <Button type="submit" size="icon" className="rounded-xl" aria-label="Send message" disabled={!canSend}><ArrowUp /></Button>}
        </div>
      </div>
    </form>
  );
}
