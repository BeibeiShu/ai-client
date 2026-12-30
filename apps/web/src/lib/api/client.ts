import type { components, paths } from "./schema";

export type Conversation = components["schemas"]["ConversationRead"];
export type Message = components["schemas"]["MessageRead"];
export type FileMetadata = components["schemas"]["FileMetadata"];
export type User = components["schemas"]["UserInfo"];
export type SignedInAccount = components["schemas"]["SignedInAccount"];
export type AccountUpdate = components["schemas"]["AccountUpdate"];
export type AccountCreate = components["schemas"]["AccountCreate"];
export type UsageSummary = components["schemas"]["UsageSummary"];
export type AdminUsage = components["schemas"]["AdminUsage"];
export type ImageGenerate = components["schemas"]["ImageGenerate"];
export type ChatBody = components["schemas"]["ChatBody"];

export type Project = {
  id: string;
  user_id: string;
  name: string;
  description: string | null;
  custom_instructions: string | null;
  created_at: string;
  updated_at: string;
};

export type ProjectListItem = Project & {
  conversation_count: number;
  file_count: number;
};

export type ProjectDetail = Project & {
  files: ProjectFile[];
  conversations: Conversation[];
};

export type ProjectFile = {
  id: string;
  filename: string;
  mime_type: string;
  size_bytes: number;
  rag_status: string;
  rag_chunk_count: number;
  created_at: string;
};

export type ProjectCreate = { name: string; description?: string | null; custom_instructions?: string | null };
export type ProjectUpdate = { name?: string | null; description?: string | null; custom_instructions?: string | null };

export type ConversationSearchItem = {
  conversation_id: string;
  title: string;
  matched_message_id: string | null;
  snippet: string;
};

type ConversationList = paths["/api/v1/conversations"]["get"];
type ConversationDetail = paths["/api/v1/conversations/{conversation_id}"];
type Response<Operation extends { responses: { 200: { content: { "application/json": unknown } } } }> =
  Operation["responses"][200]["content"]["application/json"];

function getApiBaseUrl() {
  const fallback = typeof window === "undefined"
    ? "http://localhost:8000"
    : `${window.location.protocol}//${window.location.hostname}:8000`;
  return (process.env.NEXT_PUBLIC_API_BASE_URL?.trim() || fallback).replace(/\/$/, "");
}

export class ApiError extends Error {
  constructor(public readonly code: string, message: string, public readonly status: number) {
    super(message);
    this.name = "ApiError";
  }
}

export const UNAUTHORIZED_EVENT = "api:unauthorized";
export const ACCOUNT_SESSION_CHANNEL = "ai-client-account-session";

let activeAccountId: string | undefined;

export function setActiveAccountId(accountId: string) {
  activeAccountId = accountId;
}

export function notifyAccountSessionChange() {
  if (typeof BroadcastChannel !== "undefined") {
    const channel = new BroadcastChannel(ACCOUNT_SESSION_CHANNEL);
    channel.postMessage(null);
    channel.close();
    return;
  }
  try {
    window.localStorage.setItem(ACCOUNT_SESSION_CHANNEL, "changed");
    window.localStorage.removeItem(ACCOUNT_SESSION_CHANNEL);
  } catch {
    // The API still rejects requests that carry the previous account ID.
  }
}

export async function apiFetch(path: string, init?: RequestInit): Promise<globalThis.Response> {
  const headers = new Headers(init?.headers);
  if (activeAccountId) headers.set("X-Account-ID", activeAccountId);
  const response = await fetch(`${getApiBaseUrl()}${path}`, { ...init, headers, credentials: "include" });
  if (!response.ok) {
    if (response.status === 401 && path !== "/api/v1/auth/login" && !init?.signal?.aborted && typeof window !== "undefined") {
      window.dispatchEvent(new Event(UNAUTHORIZED_EVENT));
    }
    const payload = await response.json().catch(() => null);
    const error = payload?.error;
    if (error?.code === "active_account_changed" && !init?.signal?.aborted && typeof window !== "undefined") {
      window.location.reload();
    }
    throw new ApiError(
      typeof error?.code === "string" ? error.code : "request_failed",
      typeof error?.message === "string" ? error.message : `Request failed (${response.status}).`,
      response.status,
    );
  }
  return response;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await apiFetch(path, init);
  if (response.status === 204) return undefined as T;
  return response.json();
}

const conversationPath = (id: string) => `/api/v1/conversations/${encodeURIComponent(id)}`;

export type ArchiveEntry = { path: string; size_bytes: number; selected: boolean };
export type ArchiveManifest = { kind: "archive"; entries: ArchiveEntry[]; ignored_count: number; selected_paths: string[] };
export type FilePreview =
  | { kind: "pdf"; pages: number; image: string }
  | { kind: "table"; rows: string[][]; truncated: boolean }
  | { kind: "html"; text: string; source: string; truncated: boolean }
  | { kind: "text" | "markdown" | "mermaid" | "svg"; text: string };

function uploadWithProgress(file: File, signal: AbortSignal, onProgress: (progress: number) => void) {
  return new Promise<FileMetadata>((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    const body = new FormData();
    body.append("file", file);
    xhr.open("POST", `${getApiBaseUrl()}/api/v1/files`);
    xhr.withCredentials = true;
    if (activeAccountId) xhr.setRequestHeader("X-Account-ID", activeAccountId);
    const abort = () => xhr.abort();
    const cleanup = () => signal.removeEventListener("abort", abort);
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable) onProgress(Math.min(99, Math.round(event.loaded / event.total * 100)));
    };
    xhr.onload = () => {
      cleanup();
      let payload: unknown;
      try { payload = JSON.parse(xhr.responseText); } catch { payload = null; }
      if (xhr.status >= 200 && xhr.status < 300) {
        onProgress(100);
        resolve(payload as FileMetadata);
        return;
      }
      const error = (payload as { error?: { code?: unknown; message?: unknown } } | null)?.error;
      if (xhr.status === 401 && typeof window !== "undefined") window.dispatchEvent(new Event(UNAUTHORIZED_EVENT));
      if (error?.code === "active_account_changed" && typeof window !== "undefined") window.location.reload();
      reject(new ApiError(
        typeof error?.code === "string" ? error.code : "request_failed",
        typeof error?.message === "string" ? error.message : `Request failed (${xhr.status}).`,
        xhr.status,
      ));
    };
    xhr.onerror = () => {
      cleanup();
      reject(new ApiError("network_error", "Upload failed. Check your connection and try again.", 0));
    };
    xhr.onabort = () => {
      cleanup();
      reject(new DOMException("The upload was aborted.", "AbortError"));
    };
    if (signal.aborted) {
      reject(new DOMException("The upload was aborted.", "AbortError"));
      return;
    }
    signal.addEventListener("abort", abort, { once: true });
    xhr.send(body);
  });
}

export const api = {
  previewFile: (id: string, page: number, signal: AbortSignal) =>
    request<FilePreview>(`/api/v1/files/${encodeURIComponent(id)}/preview?page=${page}`, { signal, cache: "no-store" }),
  previewArchive: (id: string, signal: AbortSignal) =>
    request<ArchiveManifest>(`/api/v1/files/${encodeURIComponent(id)}/preview`, { signal, cache: "no-store" }),
  previewArchivePath: (id: string, path: string, signal: AbortSignal) =>
    request<{ kind: "text"; path: string; text: string; truncated: boolean }>(
      `/api/v1/files/${encodeURIComponent(id)}/preview?${new URLSearchParams({ path })}`, { signal, cache: "no-store" },
    ),
  selectArchivePaths: (id: string, paths: string[]) =>
    request<ArchiveManifest>(`/api/v1/files/${encodeURIComponent(id)}/selection`, {
      method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ paths }),
    }),
  me: (signal: AbortSignal) => request<User>("/api/v1/auth/me", { signal, cache: "no-store" }),
  updateAccount: (body: AccountUpdate) => request<User>("/api/v1/auth/me", {
    method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  }),
  accountUsage: (signal: AbortSignal) =>
    request<UsageSummary>("/api/v1/auth/me/usage", { signal, cache: "no-store" }),
  adminUsage: (signal?: AbortSignal) =>
    request<AdminUsage>("/api/v1/admin/users", { signal, cache: "no-store" }),
  createAccount: (body: AccountCreate) => request<User>("/api/v1/admin/users", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  }),
  manageAccount: (id: string, body: components["schemas"]["AccountManagementUpdate"]) =>
    request<void>(`/api/v1/admin/users/${encodeURIComponent(id)}`, {
      method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    }),
  deleteAccount: (id: string) =>
    request<void>(`/api/v1/admin/users/${encodeURIComponent(id)}`, { method: "DELETE" }),
  savePreferences: (preferences: Partial<Pick<User, "default_system_prompt" | "theme">>) =>
    request<User>("/api/v1/auth/me/preferences", {
      method: "PATCH", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(preferences),
    }),
  login: (username: string, password: string) => request<User>("/api/v1/auth/login", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ username, password }),
  }),
  logout: () => request<void>("/api/v1/auth/logout", { method: "POST" }),
  signedInAccounts: (signal: AbortSignal) => request<SignedInAccount[]>("/api/v1/auth/accounts", { signal, cache: "no-store" }),
  switchAccount: (accountId: string) => request<void>("/api/v1/auth/switch", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ account_id: accountId }),
  }),
  create: (body: components["schemas"]["ConversationCreate"] & { project_id?: string }, signal: AbortSignal) =>
    request<Conversation>("/api/v1/conversations", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), signal,
    }),
  cancelImage: (id: string) =>
    request<Record<string, string>>(`/api/v1/images/tasks/${encodeURIComponent(id)}/cancel`, { method: "POST" }),
  generateImage: (body: ImageGenerate, signal: AbortSignal) =>
    request<components["schemas"]["ConversationDetail"]>("/api/v1/images/generate", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body), signal,
    }),
  upload: (file: File, signal: AbortSignal) => {
    const body = new FormData();
    body.append("file", file);
    return request<FileMetadata>("/api/v1/files", { method: "POST", body, signal });
  },
  uploadWithProgress,
  models: (signal: AbortSignal) =>
    request<Response<paths["/api/v1/models"]["get"]>>("/api/v1/models", { signal }),
  conversations: (query: NonNullable<ConversationList["parameters"]["query"]>, signal: AbortSignal) => {
    const params = new URLSearchParams();
    if (query.q) params.set("q", query.q);
    if (query.cursor) params.set("cursor", query.cursor);
    return request<Response<ConversationList>>(`/api/v1/conversations?${params}`, { signal, cache: "no-store" });
  },
  searchConversations: (query: string, signal: AbortSignal) =>
    request<ConversationSearchItem[]>(`/api/v1/conversations/search?${new URLSearchParams({ q: query })}`, {
      signal, cache: "no-store",
    }),
  conversation: (id: string, signal: AbortSignal) =>
    request<Response<ConversationDetail["get"]>>(conversationPath(id), { signal, cache: "no-store" }),
  selectBranch: (conversationId: string, messageId: string) =>
    request<Response<ConversationDetail["get"]>>(`${conversationPath(conversationId)}/select-branch`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message_id: messageId }),
    }),
  updateConversation: (id: string, body: ConversationDetail["patch"]["requestBody"]["content"]["application/json"]) =>
    request<Response<ConversationDetail["patch"]>>(conversationPath(id), {
      method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    }),
  remove: (id: string) => request<void>(conversationPath(id), { method: "DELETE" }),

  // Projects
  projects: (signal: AbortSignal) =>
    request<{ items: ProjectListItem[] }>("/api/v1/projects", { signal, cache: "no-store" }),
  createProject: (body: ProjectCreate) =>
    request<Project>("/api/v1/projects", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    }),
  project: (id: string, signal: AbortSignal) =>
    request<ProjectDetail>(`/api/v1/projects/${encodeURIComponent(id)}`, { signal, cache: "no-store" }),
  updateProject: (id: string, body: ProjectUpdate) =>
    request<Project>(`/api/v1/projects/${encodeURIComponent(id)}`, {
      method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    }),
  deleteProject: (id: string) =>
    request<void>(`/api/v1/projects/${encodeURIComponent(id)}`, { method: "DELETE" }),
  uploadProjectFile: (projectId: string, file: File, signal: AbortSignal) => {
    const body = new FormData();
    body.append("file", file);
    return request<ProjectFile>(`/api/v1/projects/${encodeURIComponent(projectId)}/files`, { method: "POST", body, signal });
  },
  deleteProjectFile: (projectId: string, fileId: string) =>
    request<void>(`/api/v1/projects/${encodeURIComponent(projectId)}/files/${encodeURIComponent(fileId)}`, { method: "DELETE" }),
};

export const fileUrl = (id: string) => `${getApiBaseUrl()}/api/v1/files/${encodeURIComponent(id)}/content`;
