"use client";

import { useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react";
import { Download, Eye, FileText, X } from "lucide-react";
import Markdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import rehypeKatex from "rehype-katex";
import rehypeHighlight from "rehype-highlight";
import type { ElementContent } from "hast";

import { remarkCleanEmptyCitations } from "@/components/chat/markdown-citations";
import { prepareMath, remarkLatexDelimiters } from "@/components/chat/markdown-math";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { api, fileUrl, type FileMetadata, type FilePreview, type Message } from "@/lib/api/client";

export function AssistantModelBadge({ name, effort }: { name?: string | null; effort?: string | null }) {
  const label = name || "Assistant";
  return (
    <h2 className="mb-2 flex min-w-0 items-center gap-1.5">
      <Badge variant="secondary" className="max-w-full text-muted-foreground" title={label}>
        <span className="min-w-0 truncate">{label}</span>
      </Badge>
      {effort && <span className="shrink-0 text-xs text-muted-foreground">· {effort}</span>}
    </h2>
  );
}

async function copyCode(text: string) {
  try {
    if (window.isSecureContext !== false && navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      return;
    }
  } catch {
    // Fall back when the browser rejects clipboard access.
  }

  const field = document.createElement("textarea");
  const focused = document.activeElement;
  field.value = text;
  field.readOnly = true;
  field.style.cssText = "position:fixed;top:0;left:0;opacity:0;pointer-events:none";
  document.body.append(field);
  try {
    field.select();
    if (!document.execCommand("copy")) throw new Error("Copy failed");
  } finally {
    field.remove();
    if (focused instanceof HTMLElement) focused.focus({ preventScroll: true });
  }
}

function CodeBlock({ children, language, text, streaming }: {
  children: ReactNode; language: string; text: string; streaming: boolean;
}) {
  const [status, setStatus] = useState("Copy");
  const [expanded, setExpanded] = useState(false);
  const reset = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  useEffect(() => () => clearTimeout(reset.current), []);

  const lineCount = text ? text.replace(/\n$/, "").split("\n").length : 0;
  const canCollapse = !streaming && lineCount > 30;
  const collapsed = canCollapse && !expanded;

  return (
    <div className="chat-code-block min-w-0 max-w-full overflow-hidden rounded-lg border bg-muted">
      <div className="flex items-center justify-between gap-2 border-b px-3 py-2 text-xs text-muted-foreground">
        <span className="min-w-0 truncate">{language}</span>
        <button type="button" className="shrink-0 rounded px-2 py-1 hover:bg-background print:hidden" onClick={async () => {
          try {
            await copyCode(text);
            setStatus("Copied");
          } catch {
            setStatus("Copy failed");
          }
          clearTimeout(reset.current);
          reset.current = setTimeout(() => setStatus("Copy"), 2000);
        }}>{status}</button>
      </div>
      <div className="relative">
        <pre className={`max-w-full overflow-x-auto p-3 ${collapsed ? "chat-code-collapsed" : ""}`}>{children}</pre>
        {collapsed && <div aria-hidden="true" className="chat-code-fade pointer-events-none absolute inset-x-0 bottom-0 h-8 print:hidden" />}
      </div>
      {canCollapse && (
        <button type="button" aria-expanded={expanded}
          className="w-full border-t px-3 py-2 text-xs text-muted-foreground hover:bg-background print:hidden"
          onClick={() => setExpanded(!expanded)}>
          {expanded ? "Collapse" : `Expand (${lineCount} lines)`}
        </button>
      )}
    </div>
  );
}

type PreviewImage = { url: string; alt: string };

function webUrl(value?: string) {
  if (!value || !/^https?:\/\//i.test(value)) return undefined;
  try {
    const url = new URL(value);
    return url.username || url.password ? undefined : url;
  } catch {
    return undefined;
  }
}

function MarkdownImage({ src, alt, title, onPreview }: {
  src?: string; alt?: string; title?: string; onPreview: (image: PreviewImage) => void;
}) {
  const [failed, setFailed] = useState(false);
  if (!src) return <span>{alt}</span>;
  const file = /^\/api\/v1\/files\/([a-f0-9-]{36})\/content$/i.exec(src);
  const external = webUrl(src.startsWith("//") ? "https:" + src : src);
  if (!external && /^(?:[^/?#]*:|[/\\]{2})/.test(src)) return <span>{alt}</span>;
  const url = file ? fileUrl(file[1]) : external?.href ?? src;
  const source = webUrl(title) ?? external;
  const name = alt || "Image";
  return (
    <span className="my-2 inline-flex max-w-full flex-col items-start gap-1 align-top">
      {failed ? <span className="text-muted-foreground">{alt ? name + " · Image unavailable" : "Image unavailable"}</span> : (
        <button type="button" className="max-w-full cursor-zoom-in rounded-lg"
          aria-label={alt ? "Enlarge image: " + alt : "Enlarge image"} title={webUrl(title) ? undefined : title}
          onClick={() => onPreview({ url, alt: name })}>
          {/* eslint-disable-next-line @next/next/no-img-element -- Markdown images use runtime URLs. */}
          <img src={url} alt={alt ?? ""} loading="lazy" decoding="async" referrerPolicy="no-referrer"
            onError={() => setFailed(true)} className="h-auto max-h-[32rem] max-w-full rounded-lg object-contain" />
        </button>
      )}
      <a href={source?.href ?? url} target="_blank" rel="noopener noreferrer"
        className="max-w-full break-all text-xs text-muted-foreground">Source · {source?.hostname ?? "This site"}</a>
    </span>
  );
}

function containsImage(node: ElementContent): boolean {
  return node.type === "element" && (node.tagName === "img" || node.children.some(containsImage));
}

export function RichText({ text, streaming = false, cleanCitations = false }: {
  text: string; streaming?: boolean; cleanCitations?: boolean;
}) {
  const preview = useRef<HTMLDialogElement>(null);
  const [previewImage, setPreviewImage] = useState<PreviewImage | null>(null);
  useEffect(() => {
    if (previewImage && !preview.current?.open) preview.current?.showModal();
  }, [previewImage]);

  const components = useMemo<Components>(() => ({
    a: ({ href, title, children, node }) => (
      node?.children.some(containsImage) ? (
        <span>{children}{" "}<a href={href} title={title} target="_blank" rel="noopener noreferrer">Open image link</a></span>
      ) : <a href={href} title={title} target="_blank" rel="noopener noreferrer">{children}</a>
    ),
    img: ({ src, alt, title }) => typeof src === "string" ? (
      <MarkdownImage key={src} src={src} alt={alt} title={title} onPreview={setPreviewImage} />
    ) : <span>{alt}</span>,
    table: ({ children }) => <div className="min-w-0 max-w-full overflow-x-auto"><table>{children}</table></div>,
    pre: ({ node, children }) => {
      const code = node?.children[0];
      const classes = code?.type === "element" ? code.properties.className : undefined;
      const language = Array.isArray(classes) ? classes.find((value) => typeof value === "string" && value.startsWith("language-")) : undefined;
      function source(child: NonNullable<typeof node>["children"][number]): string {
        if (child.type === "text") return child.value;
        return child.type === "element" ? child.children.map(source).join("") : "";
      }
      return <CodeBlock language={typeof language === "string" ? language.slice(9) : "text"}
        text={code ? source(code) : ""} streaming={streaming}>{children}</CodeBlock>;
    },
  }), [streaming]);

  return (
    <div className="chat-markdown min-w-0 max-w-full space-y-3 [overflow-wrap:anywhere]">
      <Markdown remarkPlugins={[
        remarkGfm, remarkMath, remarkLatexDelimiters, ...(cleanCitations ? [remarkCleanEmptyCitations] : []),
      ]}
        rehypePlugins={[[prepareMath, { streaming }], rehypeKatex, rehypeHighlight]}
        components={components}>{text}</Markdown>
      {previewImage && (
        <dialog ref={preview} aria-label="Image preview" onClose={() => setPreviewImage(null)}
          className="m-auto max-h-[95dvh] max-w-[95vw] overflow-auto rounded-xl bg-card p-3 text-card-foreground backdrop:bg-black/80 print:hidden">
          <form method="dialog" className="mb-2 flex justify-end">
            <button type="submit" aria-label="Close preview" className="rounded-md p-2 hover:bg-muted"><X className="size-5" /></button>
          </form>
          {/* eslint-disable-next-line @next/next/no-img-element -- Markdown images use runtime URLs. */}
          <img src={previewImage.url} alt={previewImage.alt} referrerPolicy="no-referrer"
            className="max-h-[80dvh] max-w-full rounded-lg object-contain" />
        </dialog>
      )}
    </div>
  );
}

export function MessageUsage({ tokens, estimatedNok, cached, prompt = false }: {
  tokens: number | null; estimatedNok?: number | null; cached?: number | null; prompt?: boolean;
}) {
  const currency = new Intl.NumberFormat("en-GB", {
    style: "currency", currency: "NOK", maximumFractionDigits: 4,
  });
  return (
    <p className="mt-2 text-xs text-muted-foreground">
      {tokens === null ? "Token usage unavailable" : `${tokens.toLocaleString()} ${prompt ? "input " : ""}tokens`}
      {prompt && tokens !== null && cached != null && ` · ${cached.toLocaleString()} cached`}
      {prompt && tokens !== null && " · Includes conversation context"}
      {tokens !== null && estimatedNok != null && ` · ${currency.format(estimatedNok)}`}
      {tokens !== null && " · Estimated, for reference only"}
    </p>
  );
}

export function ThoughtProcess({ text, streaming = false }: { text: string; streaming?: boolean }) {
  return (
    <details className="w-full rounded-lg border bg-muted/30 px-3 py-2 text-sm text-muted-foreground">
      <summary className="cursor-pointer select-none font-medium">
        Thought process{streaming && <span className="ml-2 animate-pulse">· Updating</span>}
      </summary>
      <div className="pt-2"><RichText text={text} streaming={streaming} /></div>
    </details>
  );
}

export function Sources({ citations }: Pick<Message, "citations">) {
  if (!citations?.length) return null;
  return (
    <details className="chat-print-sources mt-2 text-sm">
      <summary className="w-fit cursor-pointer rounded-md px-2 py-1 font-medium text-muted-foreground hover:bg-muted">
        Sources ({citations.length})
      </summary>
      <ul className="mt-2 space-y-2">
        {citations.map((citation) => (
          <li key={"url" in citation ? citation.url : `${citation.attachment_id}:${citation.chunk_index}`} className="rounded-lg border bg-muted/30 p-3">
            {"url" in citation ? (
              <a className="break-all font-medium underline" href={citation.url} target="_blank" rel="noopener noreferrer">
                {citation.title}
              </a>
            ) : (
              <>
                <div className="flex items-start gap-2">
                  <span className="min-w-0 break-all font-medium">{citation.filename}</span>
                  {citation.page_number != null && <Badge variant="secondary">p. {citation.page_number}</Badge>}
                </div>
                <p className="mt-1 whitespace-pre-wrap text-muted-foreground [overflow-wrap:anywhere]">{citation.snippet}</p>
              </>
            )}
          </li>
        ))}
      </ul>
    </details>
  );
}

export type RagMetadata = Partial<Pick<FileMetadata, "rag_status" | "rag_chunk_count">>;

export function RagBadge({ rag_status, rag_chunk_count }: RagMetadata) {
  if (rag_status === "failed") {
    return <Badge variant="secondary" className="text-muted-foreground">RAG failed</Badge>;
  }
  if (rag_status === "ready") {
    return <Badge variant="secondary" className="text-muted-foreground">RAG{rag_chunk_count != null && ` · ${rag_chunk_count}`}</Badge>;
  }
  return null;
}

export function Attachment({ id, image, name, generated, size, expires, ...rag }: {
  id: string; image: boolean; name?: string; generated?: boolean; size?: number; expires?: string;
} & RagMetadata) {
  const url = fileUrl(id);
  if (image && generated) return <GeneratedImage url={url} name={name || "Generated image"} />;
  if (image) {
    return (
      <a href={url} target="_blank" rel="noreferrer" className="block w-fit max-w-full">
        {/* eslint-disable-next-line @next/next/no-img-element -- API uploads use a runtime origin. */}
        <img src={url} alt={name || "Image attachment"} loading="lazy" className="max-h-72 max-w-full rounded-lg object-contain" />
      </a>
    );
  }
  return <FileAttachment id={id} name={name} size={size} expires={expires} {...rag} />;
}

export function FileAttachment({ id, name = "Attached document", size, expires, status, error, ...rag }: {
  id?: string; name?: string; size?: number; expires?: string; status?: string; error?: string;
} & RagMetadata) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [opened, setOpened] = useState(false);
  const [expired, setExpired] = useState(() => !!expires && Date.parse(expires) <= Date.now());
  const extension = name.includes(".") ? name.split(".").at(-1)?.toLowerCase() : undefined;

  useEffect(() => {
    if (!expires) return;
    const refresh = () => setExpired(Date.parse(expires) <= Date.now());
    refresh();
    const timer = setInterval(refresh, 60_000);
    return () => clearInterval(timer);
  }, [expires]);

  return (
    <div className="w-fit max-w-full rounded-lg border bg-card p-2.5 text-card-foreground">
      <div className="flex min-w-0 items-center gap-2">
        <FileText className="size-4 shrink-0" />
        <div className="min-w-0">
          <p className="truncate text-sm font-medium" title={name}>{name}</p>
          <p className="text-xs text-muted-foreground">
            {[extension?.toUpperCase(), size == null ? undefined : `${(size / 1024).toFixed(1)} KB`].filter(Boolean).join(" · ")}
          </p>
        </div>
        <RagBadge {...rag} />
      </div>
      {expired && <p className="mt-1 text-xs text-muted-foreground">Expired</p>}
      {!expired && status === "generating" && <p role="status" className="mt-1 text-xs">Generating file…</p>}
      {!expired && status === "failed" && <p role="alert" className="mt-1 text-xs text-destructive">{error || "File generation failed."}</p>}
      {!expired && id && <div className="mt-2 flex flex-wrap gap-1 print:hidden">
        <Button size="xs" variant="outline" nativeButton={false} render={<a href={fileUrl(id) + "?download=true"} download={name} />}>
          <Download /> Download
        </Button>
        {extension && <Button size="xs" variant="ghost" onClick={() => {
          setOpened(true);
          dialog.current?.showModal();
        }}><Eye /> Preview</Button>}
      </div>}
      <dialog ref={dialog} onClose={() => setOpened(false)} aria-label={`Preview ${name}`}
        className="m-auto max-h-[90dvh] w-[min(92vw,60rem)] max-w-none overflow-auto rounded-xl border bg-card p-4 text-card-foreground backdrop:bg-black/60">
        <header className="mb-3 flex min-w-0 items-center justify-between gap-3">
          <h3 className="truncate font-medium" title={name}>{name}</h3>
          <Button size="icon-sm" variant="ghost" onClick={() => dialog.current?.close()} aria-label="Close preview"><X /></Button>
        </header>
        {id && opened && !expired && (extension === "png" ? (
          // eslint-disable-next-line @next/next/no-img-element -- The authenticated API serves the chart directly.
          <img className="mx-auto max-w-full" src={fileUrl(id)} alt={name} />
        ) : <AttachmentPreview id={id} name={name} />)}
        {expired && <p>This file has expired.</p>}
      </dialog>
    </div>
  );
}

function AttachmentPreview({ id, name }: { id: string; name: string }) {
  const [page, setPage] = useState(1);
  const [showHtmlSource, setShowHtmlSource] = useState(false);
  const [loaded, setLoaded] = useState<{ page: number; preview: FilePreview }>();
  const [failure, setFailure] = useState<{ page: number; message: string }>();
  const [diagram, setDiagram] = useState("");
  const diagramId = `diagram-${useId().replace(/[^a-zA-Z0-9_-]/g, "-")}`;
  useEffect(() => {
    const controller = new AbortController();
    api.previewFile(id, page, controller.signal).then(async (result) => {
      if (controller.signal.aborted) return;
      if (result.kind === "mermaid") {
        if (/^\s*---|%%\s*\{/m.test(result.text)) throw Error("Diagram directives are unavailable in preview.");
        const { default: mermaid } = await import("mermaid");
        mermaid.initialize({ startOnLoad: false, securityLevel: "strict", suppressErrorRendering: true });
        const { svg } = await mermaid.render(diagramId, result.text);
        if (!controller.signal.aborted) setDiagram(svg);
      }
      if (!controller.signal.aborted) {
        setFailure(undefined);
        setLoaded({ page, preview: result });
      }
    }).catch((error) => {
      if (!controller.signal.aborted) {
        setFailure({ page, message: error instanceof Error ? error.message : "Preview unavailable." });
      }
    });
    return () => controller.abort();
  }, [diagramId, id, page]);
  const preview = loaded?.preview;
  if (failure?.page === page && preview?.kind !== "pdf") return (
    <div className="space-y-2">
      <p role="status" className="text-sm text-muted-foreground">{failure.message}</p>
      <Button size="xs" variant="outline" nativeButton={false} render={<a href={fileUrl(id) + "?download=true"} download={name} />}>
        <Download /> Download
      </Button>
    </div>
  );
  if (!preview) return <p role="status" className="text-sm">Loading preview…</p>;
  if (preview.kind === "pdf") return (
    <div className="space-y-2">
      <div className="flex items-center gap-2 text-sm">
        <Button size="sm" variant="outline" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</Button>
        <span>Page {page} of {preview.pages}</span>
        <Button size="sm" variant="outline" disabled={page >= preview.pages} onClick={() => setPage(page + 1)}>Next</Button>
      </div>
      {failure?.page === page ? <p role="alert" className="text-sm">{failure.message}</p> : loaded?.page !== page ? (
        <p role="status" className="text-sm">Loading page…</p>
      ) : (
        // eslint-disable-next-line @next/next/no-img-element -- The worker rasterizes the selected page.
        <img className="mx-auto max-w-full" src={`data:image/png;base64,${preview.image}`} alt={`Page ${page}`} />
      )}
    </div>
  );
  if (preview.kind === "table") return (
    <div className="space-y-2">
      {preview.rows.length ? <div className="overflow-x-auto rounded-md border">
        <table aria-label={name} className="w-full border-collapse text-sm">
          <tbody>{preview.rows.map((row, rowIndex) => (
            <tr key={rowIndex} className="border-b even:bg-muted/40 last:border-b-0">
              {row.map((cell, columnIndex) => <td key={columnIndex}
                className="min-w-24 max-w-72 whitespace-pre-wrap break-words border-r px-3 py-2 align-top last:border-r-0">{cell}</td>)}
            </tr>
          ))}</tbody>
        </table>
      </div> : <p className="text-sm text-muted-foreground">No rows to preview.</p>}
      {preview.truncated && <p className="text-xs text-muted-foreground">Download the file to see the full table.</p>}
    </div>
  );
  if (preview.kind === "html") return (
    <div className="space-y-3">
      <div role="group" aria-label="HTML view" className="flex flex-wrap gap-2">
        <Button size="sm" variant="outline" aria-pressed={!showHtmlSource} onClick={() => setShowHtmlSource(false)}>
          Web preview
        </Button>
        <Button size="sm" variant="outline" aria-pressed={showHtmlSource} onClick={() => setShowHtmlSource(true)}>
          Source
        </Button>
        <Button size="sm" variant="ghost" nativeButton={false}
          render={<a href={fileUrl(id) + "?download=true"} download={name} />}>
          <Download /> Download
        </Button>
      </div>
      {preview.truncated && <p className="text-xs text-muted-foreground">Download the file to see the full HTML.</p>}
      {showHtmlSource ? (
        <pre className="max-h-[55vh] overflow-auto rounded-lg border bg-muted p-3 text-sm"><code>{preview.source}</code></pre>
      ) : (
        <iframe title="HTML preview" sandbox="" referrerPolicy="no-referrer" srcDoc={preview.text}
          className="min-h-[55vh] w-full rounded-lg border bg-white" />
      )}
    </div>
  );
  if (preview.kind === "markdown") return <RichText text={preview.text} />;
  if (preview.kind === "mermaid" || preview.kind === "svg") {
    const source = encodeURIComponent(preview.kind === "mermaid" ? diagram : preview.text);
    // eslint-disable-next-line @next/next/no-img-element -- SVG is inert in image context.
    return <img className="max-w-full" src={`data:image/svg+xml,${source}`} alt="Diagram preview" />;
  }
  return <pre className="overflow-x-auto whitespace-pre-wrap break-words text-sm">{preview.text}</pre>;
}

function GeneratedImage({ url, name }: { url: string; name: string }) {
  const preview = useRef<HTMLDialogElement>(null);

  return (
    <figure className="w-fit max-w-full space-y-2">
      <button type="button" className="block max-w-full cursor-zoom-in rounded-xl"
        aria-label="Enlarge generated image" onClick={() => preview.current?.showModal()}>
        {/* eslint-disable-next-line @next/next/no-img-element -- API uploads use a runtime origin. */}
        <img src={url} alt={name} loading="lazy" className="max-h-[32rem] max-w-full rounded-xl object-contain" />
      </button>
      <a href={url + "?download=true"} download={name}
        className="inline-flex items-center gap-1.5 rounded-md px-2 py-1 text-sm hover:bg-muted print:hidden">
        <Download className="size-4" /> Download PNG
      </a>
      <dialog ref={preview} aria-label="Generated image preview"
        className="m-auto max-h-[95dvh] max-w-[95vw] overflow-auto rounded-xl bg-card p-3 text-card-foreground backdrop:bg-black/80 print:hidden">
        <div className="mb-2 flex items-center justify-between gap-3">
          <a href={url + "?download=true"} download={name} className="inline-flex items-center gap-1.5 rounded-md px-2 py-1 text-sm hover:bg-muted">
            <Download className="size-4" /> Download PNG
          </a>
          <form method="dialog">
            <button type="submit" aria-label="Close preview" className="rounded-md p-2 hover:bg-muted"><X className="size-5" /></button>
          </form>
        </div>
        {/* eslint-disable-next-line @next/next/no-img-element -- API uploads use a runtime origin. */}
        <img src={url} alt={name} loading="lazy" className="max-h-[80dvh] max-w-full rounded-lg object-contain" />
      </dialog>
    </figure>
  );
}
