"use client";

import { useCallback, useEffect, useEffectEvent, useLayoutEffect, useRef, useState } from "react";
import { ChevronDown, Ellipsis, Folder, PanelLeft } from "lucide-react";
import { useRouter } from "next/navigation";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuGroup, DropdownMenuItem, DropdownMenuLabel, DropdownMenuRadioGroup, DropdownMenuRadioItem, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { Sheet, SheetContent, SheetTitle, SheetTrigger } from "@/components/ui/sheet";
import { ACCOUNT_SESSION_CHANNEL, api, ApiError, notifyAccountSessionChange, setActiveAccountId, UNAUTHORIZED_EVENT, type ChatBody, type Conversation, type Message, type ProjectListItem, type SignedInAccount, type User } from "@/lib/api/client";
import { streamChat, subscribeToSync } from "@/lib/api/stream";
import { Sidebar } from "@/components/sidebar";
import { CreateProjectDialog } from "@/components/create-project-dialog";
import { PickProjectDialog } from "@/components/pick-project-dialog";
import { ProjectWorkspace } from "@/components/project-workspace";
import { ImageCancelled, ImageProgress } from "@/components/chat/image-progress";
import { createStreamingResponse, StreamingTurn, type TurnAttachment, type TurnOptions } from "@/components/chat/streaming-turn";
import { Composer } from "@/components/chat/composer";
import { ModelOptionLabel, ModelTriggerLabel } from "@/components/chat/model-label";
import { effortOptions, modelDescription, readModelChoice, reasoningEffortLabel, resolveModel, saveModelChoice } from "@/lib/chat-model-choice";
import { bindChatViewport, dismissComposerOnSwipe, type TouchPoint } from "@/lib/chat-viewport";
import { WebFetchNoticeList, type WebFetchFailure } from "@/components/chat/web-fetch-notice";
import { AssistantModelBadge, Attachment, FileAttachment, MessageUsage, RichText, Sources } from "@/components/chat/message";
import { AccountDialog, UserManagementDialog } from "@/components/account-dialog";

import { PromptDialog } from "@/components/chat/prompt-dialog";
import { currentTheme, rememberTheme, ThemePreference } from "@/components/theme";
import { isTheme, type Theme } from "@/lib/theme";

import { activeBranch, downloadMarkdown, printConversation } from "@/lib/chat-export";

type Model = Awaited<ReturnType<typeof api.models>>[number];

function errorMessage(error: unknown) {
  return error instanceof Error ? error.message : "The request failed.";
}

type Selection = { id: string | null };
type ThreadKey = string | Selection;
type Thread = { conversation?: Conversation; messages?: Message[]; error?: string; sendError?: string };
type Turn = {
  content: string;
  files: TurnAttachment[];
  options: TurnOptions;
  response: ReturnType<typeof createStreamingResponse>;
  stopping: boolean;
};
type ActiveRequest = { request: AbortController; sync: AbortController };

type WebFetchNotices = { assistantId: string; failures: WebFetchFailure[] };

function threadKey(selection: Selection): ThreadKey {
  return selection.id ?? selection;
}

export default function Home() {
  const router = useRouter();
  const [user, setUser] = useState<User | null>(null);
  const [authError, setAuthError] = useState("");
  const [authAttempt, setAuthAttempt] = useState(0);

  const signOutLocally = useCallback(() => {
    setUser(null);
    router.replace("/login");
  }, [router]);

  useEffect(() => {
    const controller = new AbortController();
    const channel = typeof BroadcastChannel === "undefined" ? null : new BroadcastChannel(ACCOUNT_SESSION_CHANNEL);
    if (channel) channel.onmessage = () => window.location.reload();
    function onStorage(event: StorageEvent) {
      if (event.key === ACCOUNT_SESSION_CHANNEL && event.newValue) window.location.reload();
    }
    function onPageShow(event: PageTransitionEvent) {
      if (event.persisted) window.location.reload();
    }
    function onUnauthorized() {
      controller.abort();
      signOutLocally();
    }
    window.addEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
    window.addEventListener("pageshow", onPageShow);
    window.addEventListener("storage", onStorage);
    void api.me(controller.signal).then((user) => {
      if (controller.signal.aborted) return;
      if (isTheme(user.theme)) rememberTheme(user.theme);
      setActiveAccountId(user.id);
      setUser(user);
    }).catch((error) => {
      if (!controller.signal.aborted) setAuthError(errorMessage(error));
    });
    return () => {
      window.removeEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
      window.removeEventListener("pageshow", onPageShow);
      window.removeEventListener("storage", onStorage);
      channel?.close();
      controller.abort();
    };
  }, [signOutLocally, authAttempt]);

  if (user) return <ChatShell user={user} onUserChange={setUser} />;
  return (
    <main className="grid min-h-dvh place-items-center px-4 text-center">
      {authError ? (
        <div className="space-y-3">
          <p role="alert" className="text-sm text-destructive">{authError}</p>
          <Button variant="outline" onClick={() => {
            setAuthError("");
            setAuthAttempt((attempt) => attempt + 1);
          }}>Retry</Button>
        </div>
      ) : <p role="status" className="text-sm text-muted-foreground">Checking session…</p>}
    </main>
  );
}

function ChatShell({ user, onUserChange }: {
  user: User;
  onUserChange: (user: User) => void;
}) {
  const [desktopSidebarOpen, setDesktopSidebarOpen] = useState(true);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [promptEditor, setPromptEditor] = useState<"global" | "conversation">();
  const [accountOpen, setAccountOpen] = useState(false);
  const [userManagementOpen, setUserManagementOpen] = useState(false);
  const [accountTheme, setAccountTheme] = useState(() => isTheme(user.theme) ? user.theme : currentTheme());
  const [pendingTheme, setPendingTheme] = useState<Theme>();
  const [themeError, setThemeError] = useState("");
  const themeVersion = useRef(0);
  const theme = pendingTheme ?? accountTheme;

  useLayoutEffect(() => rememberTheme(theme), [theme]);

  async function saveTheme(value: Theme) {
    if (pendingTheme || value === theme) return;
    const version = themeVersion.current;
    setPendingTheme(value);
    setThemeError("");
    try {
      await api.savePreferences({ theme: value });
      if (version === themeVersion.current) {
        themeVersion.current++;
        setAccountTheme(value);
      }
    } catch {
      setThemeError("Could not save the theme. Try again.");
    } finally {
      setPendingTheme(undefined);
    }
  }
  const [selection, setSelection] = useState<Selection>({ id: null });
  const selected = useRef(selection);
  const [effortChoice, setEffortChoice] = useState<{ selection: typeof selection; value: ChatBody["reasoning_effort"] }>();
  const [jump, setJump] = useState<{ messageId: string }>();
  const [threads, setThreads] = useState(new Map<ThreadKey, Thread>());
  const [models, setModels] = useState<Model[]>([]);
  const [modelError, setModelError] = useState("");
  const [modelsLoading, setModelsLoading] = useState(true);
  const [modelsAttempt, setModelsAttempt] = useState(0);
  const [modelChoice, setModelChoice] = useState(() => ({
    conversationId: null as string | null,
    modelId: readModelChoice(null),
  }));
  const [composerVersion, setComposerVersion] = useState(0);
  const chatDropTarget = useRef<HTMLElement>(null);
  const [sidebarVersion, setSidebarVersion] = useState(0);
  const [projectRefreshKey, setProjectRefreshKey] = useState(0);
  const [projects, setProjects] = useState<ProjectListItem[]>([]);
  const [projectMoveError, setProjectMoveError] = useState("");
  const [updatingProject, setUpdatingProject] = useState(false);
  const [projectView, setProjectView] = useState<string | null>(null);
  const openProjectId = useRef<string | null>(null);
  const [showCreateProject, setShowCreateProject] = useState(false);
  const [editing, setEditing] = useState<{ id: string; content: string }>();
  const [moveTarget, setMoveTarget] = useState<{ conversationId: string; projectId: string | null }>();
  const [switchingBranch, setSwitchingBranch] = useState(false);
  const [uploadedFiles, setUploadedFiles] = useState<Record<string, TurnAttachment>>({});
  const branchRequest = useRef(false);
  const [turns, setTurns] = useState(new Map<ThreadKey, Turn>());
  const [webFetchNotices, setWebFetchNotices] = useState(new Map<ThreadKey, WebFetchNotices>());
  const [unread, setUnread] = useState(new Set<string>());
  const [loggingOut, setLoggingOut] = useState(false);
  const [switchingAccount, setSwitchingAccount] = useState(false);
  const [sessionError, setSessionError] = useState("");
  const [signedInAccounts, setSignedInAccounts] = useState<SignedInAccount[]>([]);

  useEffect(() => {
    const controller = new AbortController();
    void api.signedInAccounts(controller.signal).then(setSignedInAccounts).catch((error) => {
      if (!controller.signal.aborted) setSessionError(errorMessage(error));
    });
    return () => controller.abort();
  }, [user.id]);

  const active = useRef(new Map<ThreadKey, ActiveRequest>());
  const threadRequest = useRef<AbortController | null>(null);
  const desktopSearch = useRef<HTMLInputElement>(null);
  const mobileSearch = useRef<HTMLInputElement>(null);
  const mobileSidebarClose = useRef<HTMLButtonElement>(null);
  const focusMobileSearchOnOpen = useRef(false);
  const jumpTarget = useRef<HTMLElement>(null);
  const messageList = useRef<HTMLElement>(null);
  const chatViewport = useRef<HTMLDivElement>(null);
  const composerInput = useRef<HTMLTextAreaElement>(null);
  const messageTouchStart = useRef<TouchPoint | null>(null);

  useLayoutEffect(() => {
    const container = chatViewport.current;
    if (container) return bindChatViewport(container);
  }, []);
  const followMessages = useRef(true);
  const key = threadKey(selection);
  const current = threads.get(key);
  const turn = turns.get(key);
  const hasUnread = unread.size > 0;
  const conversation = current?.conversation;
  const conversationProject = projects.find(({ id }) => id === conversation?.project_id);
  const customPrompt = Boolean(conversation?.system_prompt?.trim());
  const model = resolveModel(
    models,
    modelChoice.conversationId === selection.id ? modelChoice.modelId : null,
    conversation?.default_model_id,
  );

  const supportsReasoning = model?.capabilities.reasoning === true;
  const availableEfforts = effortOptions.filter(({ value }) =>
    !model?.capabilities.reasoning_efforts?.length || model.capabilities.reasoning_efforts.includes(value),
  );
  const preferredEffort = effortChoice?.selection === selection ? effortChoice.value : conversation?.reasoning_effort;
  const effort = supportsReasoning ? availableEfforts.find(({ value }) => value === preferredEffort)?.value ?? null : null;
  const effortLabel = supportsReasoning ? reasoningEffortLabel(effort, model.capabilities.reasoning_efforts) : null;
  const messages = current?.messages;
  const actionsDisabled = !!turn || switchingBranch || messages?.at(-1)?.status === "streaming";
  const turnParent = turn?.options.regenerate_from_user_message_id ?? turn?.options.parent_message_id;
  const notices = webFetchNotices.get(key);
  const visibleMessages = turnParent === undefined ? messages : messages?.slice(
    0, turnParent === null ? 0 : messages.findIndex(({ id }) => id === turnParent) + 1,
  );
  const exportMessages = activeBranch(messages ?? [], conversation?.current_leaf_message_id);
  const exportIds = new Set(exportMessages.map(({ id }) => id));
  const exportDisabled = !messages?.length || actionsDisabled;
  const leafId = messages?.at(-1)?.id;

  function saveThread(key: ThreadKey, patch: Thread) {
    setThreads((previous) => new Map(previous).set(key, { ...previous.get(key), ...patch }));
  }

  function acknowledge(id: string | null) {
    if (!id) return;
    setUnread((previous) => {
      if (!previous.has(id)) return previous;
      const next = new Set(previous);
      next.delete(id);
      return next;
    });
  }

  function select(id: string | null, messageId?: string | null) {
    if (branchRequest.current) return;
    threadRequest.current?.abort();
    setPromptEditor(undefined);
    setEditing(undefined);
    if (id !== selection.id || id === null) {
      setComposerVersion((value) => value + 1);
      if (id === null) saveModelChoice(null, null);
      setModelChoice({ conversationId: id, modelId: readModelChoice(id) });
    }
    followMessages.current = true;
    const target = { id };
    setJump(undefined);
    selected.current = target;
    setSelection(target);
    acknowledge(id);
    setMobileOpen(false);
    if (id && messageId) void switchBranch(messageId, target, true);
  }

  function showProject(projectId: string | null) {
    openProjectId.current = projectId;
    setProjectView(projectId);
    if (projectId) {
      setPromptEditor(undefined);
      setMobileOpen(false);
    }
  }

  function openConversation(id: string | null, messageId?: string | null) {
    if (branchRequest.current) return;
    showProject(null);
    select(id, messageId);
  }

  function conversationChanged(id: string, conversation: Conversation | null) {
    if (conversation) {
      saveThread(id, { conversation });
    } else {
      setThreads((previous) => {
        const next = new Map(previous);
        next.delete(id);
        return next;
      });
      acknowledge(id);
      if (selected.current.id === id) select(null);
    }
  }

  useEffect(() => {
    const controller = new AbortController();
    let disposed = false;
    const timeout = window.setTimeout(() => controller.abort(), 10_000);

    async function loadModels() {
      try {
        const models = await api.models(controller.signal);
        if (!disposed) setModels(models);
      } catch (error) {
        if (disposed) return;
        setModelError(controller.signal.aborted || error instanceof TypeError
          ? "Could not reach the API. Check that port 8000 is reachable from this device."
          : `Could not load models. ${errorMessage(error)}`);
      } finally {
        window.clearTimeout(timeout);
        if (!disposed) setModelsLoading(false);
      }
    }

    void loadModels();
    return () => {
      disposed = true;
      window.clearTimeout(timeout);
      controller.abort();
    };
  }, [modelsAttempt]);

  const refreshThread = useEffectEvent((silent: boolean) => {
    const id = selection.id;
    if (!id || active.current.has(id) || branchRequest.current) return;
    threadRequest.current?.abort();
    const controller = new AbortController();
    threadRequest.current = controller;
    const { signal } = controller;

    async function load(conversationId: string) {
      try {
        const { messages, ...conversation } = await api.conversation(conversationId, signal);
        if (signal.aborted || active.current.has(conversationId) || branchRequest.current) return;
        saveThread(conversationId, { conversation, messages, error: undefined });
      } catch (error) {
        if (signal.aborted || active.current.has(conversationId) || branchRequest.current) return;
        if (silent && error instanceof ApiError && error.status === 404) {
          select(null);
        } else if (!silent || !current?.messages) {
          saveThread(conversationId, { error: errorMessage(error) });
        }
      }
    }
    void load(id);
  });

  const refreshSelection = useEffectEvent(() => refreshThread(!!current?.messages));

  const hasPendingImages = messages?.some((message) =>
    message.parts.some((part) => part.type === "image" && part.data?.status === "generating"),
  ) ?? false;

  useEffect(() => {
    if (!hasPendingImages) return;
    const timer = window.setInterval(() => refreshThread(true), 5000);
    return () => window.clearInterval(timer);
  }, [hasPendingImages]);

  useEffect(() => {
    refreshSelection();
    return () => threadRequest.current?.abort();
  }, [selection, switchingBranch]);

  useEffect(() => {
    const controller = new AbortController();
    void api.projects(controller.signal).then(({ items }) => {
      if (!controller.signal.aborted) setProjects(items);
    }).catch(() => {});
    return () => controller.abort();
  }, [projectRefreshKey]);

  const refreshFromSync = useEffectEvent((conversationId?: string) => {
    setSidebarVersion((value) => value + 1);
    if (!conversationId) setProjectRefreshKey((value) => value + 1);
    if (!conversationId || conversationId === selection.id) refreshThread(true);
  });

  useEffect(() => {
    const controller = new AbortController();
    function onVisibilityChange() {
      if (document.visibilityState === "visible") {
        acknowledge(selected.current.id);
        refreshFromSync();
      }
    }
    document.addEventListener("visibilitychange", onVisibilityChange);
    let themeRefresh: AbortController | undefined;
    void subscribeToSync(controller.signal, (id) => {
      if (controller.signal.aborted) return;
      refreshFromSync(id);
      if (id) return;

      // Recover theme changes missed while the stream was disconnected.
      themeRefresh?.abort();
      themeRefresh = new AbortController();
      const { signal } = themeRefresh;
      const version = themeVersion.current;
      void api.me(signal).then(({ theme }) => {
        if (!signal.aborted && version === themeVersion.current && isTheme(theme)) setAccountTheme(theme);
      }).catch(() => {});
    }, (theme) => {
      if (controller.signal.aborted) return;
      themeVersion.current++;
      setAccountTheme(theme);
    },
    () => {
      if (controller.signal.aborted) return;
      refreshFromSync();
    });
    return () => {
      controller.abort();
      themeRefresh?.abort();
      document.removeEventListener("visibilitychange", onVisibilityChange);
    };
  }, []);

  useEffect(() => {
    const requests = active.current;
    return () => {
      requests.forEach(({ request, sync }) => {
        request.abort();
        sync.abort();
      });
      requests.clear();
    };
  }, []);

  useEffect(() => {
    if (!hasUnread) return;
    const title = document.title;
    document.title = `• ${title}`;
    return () => { document.title = title; };
  }, [hasUnread]);

  useEffect(() => {
    function focusSearch(event: KeyboardEvent) {
      if (!(event.ctrlKey || event.metaKey) || event.key.toLowerCase() !== "k" || promptEditor || accountOpen || userManagementOpen) return;
      event.preventDefault();
      if (mobileOpen) {
        mobileSearch.current?.focus();
      } else if (window.matchMedia("(min-width: 768px)").matches) {
        setDesktopSidebarOpen(true);
        requestAnimationFrame(() => desktopSearch.current?.focus());
      } else {
        focusMobileSearchOnOpen.current = true;
        setMobileOpen(true);
      }
    }
    window.addEventListener("keydown", focusSearch);
    return () => window.removeEventListener("keydown", focusSearch);
  }, [mobileOpen, promptEditor, accountOpen, userManagementOpen]);

  useEffect(() => {
    const desktop = window.matchMedia("(min-width: 48rem)");
    function closeMobileSidebar(event: MediaQueryListEvent) {
      if (event.matches) setMobileOpen(false);
    }
    desktop.addEventListener("change", closeMobileSidebar);
    return () => desktop.removeEventListener("change", closeMobileSidebar);
  }, []);

  useEffect(() => {
    if (jump && jumpTarget.current) {
      jumpTarget.current.scrollIntoView({ block: "center" });
      jumpTarget.current.animate(
        [{ outline: "2px solid var(--ring)", outlineOffset: "4px" }, { outline: "2px solid transparent", outlineOffset: "4px" }],
        { duration: 2000 },
      );
    }
  }, [jump]);

  const scrollToLatest = useCallback(() => {
    const list = messageList.current;
    if (list && followMessages.current) list.scrollTop = list.scrollHeight;
  }, []);

  useLayoutEffect(() => {
    if (!projectView && !jump && (turn || leafId)) scrollToLatest();
  }, [turn, leafId, jump, selection, projectView, notices, scrollToLatest]);

  function clearWebFetchNotices(thread: ThreadKey) {
    setWebFetchNotices((previous) => {
      if (!previous.has(thread)) return previous;
      const next = new Map(previous);
      next.delete(thread);
      return next;
    });
  }

  async function switchBranch(messageId: string, target = selection, fromSearch = false) {
    if (!target.id || (!fromSearch && actionsDisabled) || active.current.has(target.id) || branchRequest.current) return;
    const id = target.id;
    branchRequest.current = true;
    threadRequest.current?.abort();
    setSwitchingBranch(true);
    clearWebFetchNotices(id);
    saveThread(id, { sendError: "" });
    try {
      const { messages, ...conversation } = await api.selectBranch(id, messageId);
      setEditing(undefined);
      followMessages.current = !fromSearch;
      setJump(fromSearch ? { messageId } : undefined);
      saveThread(id, { conversation, messages, error: undefined });
    } catch (error) {
      saveThread(id, { sendError: errorMessage(error) });
    } finally {
      branchRequest.current = false;
      setSwitchingBranch(false);
    }
  }

  function sendMessage(content: string, files: TurnAttachment[], options: TurnOptions = {}) {
    if (!model || active.current.has(key) || actionsDisabled || (selection.id && !current?.messages)) return false;
    threadRequest.current?.abort();
    const controllers = { request: new AbortController(), sync: new AbortController() };
    active.current.set(key, controllers);
    clearWebFetchNotices(key);
    followMessages.current = true;
    saveThread(key, { sendError: "" });
    setEditing(undefined);
    setJump(undefined);
    setUploadedFiles((previous) => ({
      ...previous,
      ...Object.fromEntries(files.filter(({ rag_status }) => rag_status !== undefined).map((file) => [file.id, file])),
    }));
    const response = createStreamingResponse(effort);
    setTurns((previous) => new Map(previous).set(key, { content, files, options, response, stopping: false }));
    void runTurn(
      { ...options, content, model_id: model.id, reasoning_effort: effort, file_ids: files.map(({ id }) => id) },
      controllers, response,
    );
    return true;
  }

  async function runTurn(body: ChatBody, controllers: ActiveRequest, response: Turn["response"]) {
    const { request, sync } = controllers;
    let targetId = selection.id;
    let targetKey = key;
    let assistantId: string | undefined;
    let requested = false;
    let failure = "";
    const previousLeaf = current?.conversation?.current_leaf_message_id ?? null;
    try {
      if (!targetId) {
        // Keep creation observable if Stop is pressed before the chat request starts.
        const conversation = await api.create({ default_model_id: body.model_id }, sync.signal);
        sync.signal.throwIfAborted();
        targetId = conversation.id;
        targetKey = conversation.id;
        const id = conversation.id;
        active.current.delete(key);
        active.current.set(id, controllers);
        setTurns((previous) => {
          const next = new Map(previous);
          const draft = next.get(key);
          next.delete(key);
          if (draft) next.set(id, draft);
          return next;
        });
        setThreads((previous) => {
          const next = new Map(previous);
          next.delete(key);
          next.set(id, { conversation, messages: [] });
          return next;
        });
        setSidebarVersion((value) => value + 1);
        if (selected.current === selection) {
          const target = { id };
          selected.current = target;
          setSelection(target);
          setEffortChoice({ selection: target, value: body.reasoning_effort ?? null });
          saveModelChoice(null, null);
          setModelChoice({ conversationId: id, modelId: body.model_id ?? null });
        }
      }
      request.signal.throwIfAborted();
      requested = true;
      const id = targetId;
      await streamChat(id, body, request.signal, (event) => {
        switch (event.type) {
          case "message_start":
            assistantId = event.assistant_message_id;
            response.publish({ model_id: event.model_id, model_name: event.model_name, reasoning_effort: event.reasoning_effort });
            break;
          case "web_fetch_failed": {
            const noticeAssistantId = assistantId;
            if (!noticeAssistantId || active.current.get(targetKey) !== controllers) break;
            const noticeKey = targetKey;
            setWebFetchNotices((previous) => {
              const currentNotices = previous.get(noticeKey);
              const failures = currentNotices?.assistantId === noticeAssistantId ? currentNotices.failures : [];
              if (failures.some(({ url }) => url === event.url)) return previous;
              return new Map(previous).set(noticeKey, {
                assistantId: noticeAssistantId, failures: [...failures, event],
              });
            });
            break;
          }
          case "message_end":
            response.publish({ citations: event.citations, model_id: event.model_id, model_name: event.model_name, reasoning_effort: event.reasoning_effort });
            break;
          case "done":
            if (selected.current.id !== id || document.visibilityState !== "visible") {
              setUnread((previous) => new Set(previous).add(id));
            }
            break;
          case "text_delta":
            response.append(event.delta);
            break;
          case "status_delta":
            response.publish(event.stage === "retrying_document"
              ? { stageLabel: "Retrying document generation…", documentRetry: event.label }
              : { stageLabel: event.label });
            break;
          case "usage": {
            const total = event.usage.input_tokens + event.usage.output_tokens;
            if (total > 0) response.publish({ total_tokens: total });
            break;
          }
        }
      });
    } catch (error) {
      if (!request.signal.aborted) failure = errorMessage(error);
    } finally {
      response.publish({ finished: true });
      if (targetId && requested && !sync.signal.aborted) {
        try {
          const attempts = request.signal.aborted ? 12 : 1;
          for (let attempt = 0; attempt < attempts; attempt++) {
            if (attempt) await new Promise((resolve) => setTimeout(resolve, 250));
            const { messages, ...conversation } = await api.conversation(targetId, sync.signal);
            if (sync.signal.aborted) break;
            const leaf = messages.at(-1);
            const settled = !request.signal.aborted || (leaf && leaf.id !== previousLeaf
              && (!assistantId || assistantId === leaf.id) && leaf.status !== "streaming");
            if (settled || attempt === attempts - 1) {
              saveThread(targetKey, { conversation, messages, error: undefined });
              if (!settled && (leaf?.status === "streaming" || assistantId)) {
                failure = "The server is still saving the stopped response. Reopen the conversation to refresh it.";
              }
              break;
            }
          }
        } catch (error) {
          if (!sync.signal.aborted) failure ||= errorMessage(error);
        }
      }
      active.current.delete(targetKey);
      if (!sync.signal.aborted) {
        saveThread(targetKey, { sendError: failure });
        setSidebarVersion((value) => value + 1);
        setTurns((previous) => {
          const next = new Map(previous);
          next.delete(targetKey);
          return next;
        });
      }
    }
  }

  function stop() {
    active.current.get(key)?.request.abort();
    setTurns((previous) => {
      const pending = previous.get(key);
      return pending ? new Map(previous).set(key, { ...pending, stopping: true }) : previous;
    });
  }

  async function logout() {
    if (loggingOut || switchingAccount) return;
    setLoggingOut(true);
    setSessionError("");
    try {
      await api.logout();
      notifyAccountSessionChange();
      window.location.reload();
    } catch (error) {
      setSessionError(errorMessage(error));
      setLoggingOut(false);
    }
  }

  async function switchAccount(accountId: string) {
    if (loggingOut || switchingAccount) return;
    setSwitchingAccount(true);
    setSessionError("");
    setMobileOpen(false);
    try {
      await api.switchAccount(accountId);
      notifyAccountSessionChange();
      window.location.reload();
    } catch (error) {
      if (error instanceof ApiError && error.code === "account_session_unavailable") {
        setSignedInAccounts((accounts) => accounts.filter(({ id }) => id !== accountId));
      }
      setSessionError(errorMessage(error));
      setSwitchingAccount(false);
    }
  }

  async function handleMoveToProject(conversationId: string, projectId: string | null) {
    if (updatingProject) return false;
    setMoveTarget(undefined);
    setUpdatingProject(true);
    setProjectMoveError("");
    try {
      const updated = await api.updateConversation(conversationId, { project_id: projectId });
      conversationChanged(conversationId, updated);
      setProjectRefreshKey((value) => value + 1);
      setSidebarVersion((value) => value + 1);
      return true;
    } catch (error) {
      setProjectMoveError(errorMessage(error));
      throw error;
    } finally {
      setUpdatingProject(false);
    }
  }

  function openProjectPicker(conversationId: string, projectId: string | null) {
    setMobileOpen(false);
    setProjectMoveError("");
    setMoveTarget({ conversationId, projectId });
  }

  function moveConversation(id: string, projectId: string | null) {
    void handleMoveToProject(id, projectId).catch(() => {});
  }

  const sidebarProps = {
    onMoveToProject: (item: Conversation) => openProjectPicker(item.id, item.project_id),
    onDropConversation: moveConversation,
    updatingProject,
    activeId: projectView ? null : selection.id, select: openConversation, onChange: conversationChanged, updated: sidebarVersion, busy: switchingBranch,
    unread, streaming: turns,
    username: user.username,
    openAccount: () => {
      setMobileOpen(false);
      setAccountOpen(true);
    },
    openUserManagement: user.role === "admin" ? () => {
      setMobileOpen(false);
      setUserManagementOpen(true);
    } : undefined,
    openSettings: () => {
      setMobileOpen(false);
      setPromptEditor("global");
    },
    logout: () => void logout(), loggingOut,
    signedInAccounts, switchingAccount, switchAccount: (id: string) => void switchAccount(id),
    projectRefreshKey,
    activeProjectId: projectView ?? conversation?.project_id,
    onProjectSelect: showProject,
    onNewProject: () => { setShowCreateProject(true); setMobileOpen(false); },
  };

  return (
    <div ref={chatViewport} className="chat-viewport chat-print-layout flex h-dvh flex-col overflow-hidden overscroll-none md:flex-row">
      <aside id="desktop-sidebar" className={`print:hidden relative isolate z-10 w-72 shrink-0 border-r border-sidebar-border bg-sidebar text-sidebar-foreground ${desktopSidebarOpen ? "hidden md:block" : "hidden"}`}>
        <Sidebar {...sidebarProps} searchInput={desktopSearch} />
      </aside>
      <main className="chat-print-layout flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
        <header className="print:hidden grid h-[calc(4rem+env(safe-area-inset-top))] shrink-0 grid-cols-[auto_minmax(0,1fr)_auto] items-center gap-2 border-b bg-background px-3 pt-[env(safe-area-inset-top)] dark:bg-card md:px-5">
          <Button
            variant="ghost"
            size="icon"
            className="hidden md:inline-flex"
            aria-label={desktopSidebarOpen ? "Collapse conversation sidebar" : "Expand conversation sidebar"}
            aria-controls="desktop-sidebar"
            aria-expanded={desktopSidebarOpen}
            onClick={() => setDesktopSidebarOpen((open) => !open)}
          >
            <PanelLeft />
          </Button>
          <Sheet modal open={mobileOpen} onOpenChange={(open) => {
            focusMobileSearchOnOpen.current = false;
            setMobileOpen(open);
          }}>
            <SheetTrigger render={<Button variant="ghost" size="icon" className="md:hidden" />} aria-label="Open conversation sidebar">
              <PanelLeft />
            </SheetTrigger>
            <SheetContent side="left" className="data-[side=left]:h-dvh w-72 max-w-[90vw] overflow-hidden overscroll-none border-sidebar-border bg-sidebar pt-[env(safe-area-inset-top)] pb-[env(safe-area-inset-bottom)] text-sidebar-foreground [&_[data-slot=sidebar-header]]:pr-10 [&_[data-slot=sheet-close]]:top-[calc(1.125rem+env(safe-area-inset-top))]"
              initialFocus={() => (focusMobileSearchOnOpen.current ? mobileSearch : mobileSidebarClose).current}
              closeButtonRef={mobileSidebarClose}>
              <SheetTitle className="sr-only">Conversation sidebar</SheetTitle>
              <Sidebar {...sidebarProps} searchInput={mobileSearch} />
            </SheetContent>
          </Sheet>
          {projectView ? <span /> : <h1 className="min-w-0 truncate text-center text-sm font-semibold" title={conversation?.title}>
            {conversation?.title ?? (selection.id ? "Conversation" : "New Chat")}
          </h1>}
          {!projectView && conversation ? (
            <DropdownMenu>
              <DropdownMenuTrigger render={<Button size="icon" variant="ghost" />} aria-label="Conversation actions">
                <Ellipsis />
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end" className="w-[min(17rem,calc(100vw-1.5rem))] print:hidden">
                <DropdownMenuItem disabled={actionsDisabled || updatingProject} onClick={() => openProjectPicker(conversation.id, conversation.project_id)}>
                  Move to project
                </DropdownMenuItem>
                {conversation.project_id && (
                  <DropdownMenuItem disabled={actionsDisabled || updatingProject} onClick={() => moveConversation(conversation.id, null)}>
                    Remove from project
                  </DropdownMenuItem>
                )}
                <DropdownMenuItem disabled={!!turn} aria-haspopup="dialog"
                  aria-label={customPrompt ? "Prompt (custom override active)" : "Prompt"} onClick={() => setPromptEditor("conversation")}>
                  Prompt
                  {customPrompt && <span className="size-2 rounded-full bg-primary/60" aria-hidden />}
                </DropdownMenuItem>
                <DropdownMenuItem disabled={exportDisabled} onClick={() => downloadMarkdown(
                  conversation, exportMessages, conversation.system_prompt?.trim() || user.default_system_prompt, uploadedFiles,
                )}>Export Markdown (.md)</DropdownMenuItem>
                <DropdownMenuItem disabled={exportDisabled} onClick={() => printConversation(conversation.title)}>Export PDF</DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          ) : <span aria-hidden="true" className="size-9" />}
        </header>
        {accountOpen && <AccountDialog user={user} onUserChange={onUserChange} onClose={() => setAccountOpen(false)} />}
        {userManagementOpen && user.role === "admin" && <UserManagementDialog onClose={() => setUserManagementOpen(false)} />}
        {promptEditor === "global" && (
          <PromptDialog title="Settings" prompt={user.default_system_prompt ?? null}
            themePreference={<ThemePreference theme={theme} saving={pendingTheme !== undefined} error={themeError}
              onChange={(value) => void saveTheme(value)} />}
            onClose={() => setPromptEditor(undefined)}
            onSave={async (prompt) => onUserChange(await api.savePreferences({ default_system_prompt: prompt }))} />
        )}
        {projectView && (
          <section className="mx-auto min-h-0 w-full max-w-3xl flex-1 print:hidden">
            <ProjectWorkspace
              key={projectView}
              projectId={projectView}
              refreshKey={projectRefreshKey}
              updatingProject={updatingProject}
              moveError={projectMoveError}
              onMoveConversation={openProjectPicker}
              onRemoveConversation={(id) => moveConversation(id, null)}
              onAddConversation={(id) => handleMoveToProject(id, projectView)}
              busy={switchingBranch}
              unread={unread}
              streaming={turns}
              activeConversationId={selection.id}
              onConversationSelect={(id) => {
                setSidebarVersion((value) => value + 1);
                setProjectRefreshKey((value) => value + 1);
                if (openProjectId.current === projectView) openConversation(id);
              }}
              onClose={() => showProject(null)}
              onDeleted={() => {
                setSidebarVersion((value) => value + 1);
                setProjectRefreshKey((value) => value + 1);
                if (openProjectId.current === projectView) showProject(null);
              }}
            />
          </section>
        )}
        <section ref={chatDropTarget} className={projectView ? "hidden" : "flex min-h-0 flex-1 flex-col print:block"}>
          {conversationProject && (
            <div className="print:hidden min-w-0 px-4 pt-2">
              <Badge variant="secondary" className="max-w-full" title={conversationProject.name}>
                <Folder aria-hidden="true" />
                <span className="truncate">{conversationProject.name}</span>
              </Badge>
            </div>
          )}
          <h1 className="hidden print:block print:text-xl print:font-semibold">{conversation?.title?.trim() || "Conversation"}</h1>
          {promptEditor === "conversation" && conversation && (
            <PromptDialog title="Conversation prompt" prompt={conversation.system_prompt}
              globalPrompt={user.default_system_prompt ?? null}
              onClose={() => setPromptEditor(undefined)}
              onSave={async (system_prompt) => {
                const updated = await api.updateConversation(conversation.id, { system_prompt });
                conversationChanged(conversation.id, updated);
                setSidebarVersion((value) => value + 1);
              }} />
          )}
          {projectMoveError && <p role="alert" className="print:hidden border-b px-5 py-2 text-sm text-destructive">{projectMoveError}</p>}
          {sessionError && <p role="alert" className="print:hidden border-b px-5 py-2 text-sm text-destructive">{sessionError}</p>}
          {modelError && (
            <div className="print:hidden flex items-center justify-between gap-2 border-b bg-destructive/10 px-5 py-2">
              <p role="alert" className="text-sm text-destructive">{modelError}</p>
              <Button variant="outline" size="sm" onClick={() => {
                setModelError("");
                setModelsLoading(true);
                setModelsAttempt((attempt) => attempt + 1);
              }}>Retry</Button>
            </div>
          )}
          <section ref={messageList} aria-label="Messages"
            className={`chat-print-layout min-h-0 min-w-0 max-w-full flex-1 overscroll-contain bg-background px-4 [overflow-anchor:none] print:px-0 ${mobileOpen ? "overflow-y-hidden" : "overflow-y-auto"}`}
            onTouchStart={(event) => {
              messageTouchStart.current = event.touches.length === 1 ? event.touches[0] : null;
            }}
            onTouchMove={(event) => {
              if (event.touches.length !== 1) {
                messageTouchStart.current = null;
                return;
              }
              dismissComposerOnSwipe(messageTouchStart.current, event.touches[0], composerInput.current);
            }}
            onTouchEnd={() => { messageTouchStart.current = null; }}
            onTouchCancel={() => { messageTouchStart.current = null; }}
            onScroll={(event) => {
              const { scrollHeight, scrollTop, clientHeight } = event.currentTarget;
              followMessages.current = scrollHeight - scrollTop - clientHeight <= 80;
            }}>
            {!selection.id && !turn ? (
              <div className="grid h-full place-content-center text-center">
                <h2 className="text-3xl font-semibold tracking-tight sm:text-4xl">How can I help?</h2>
              </div>
            ) : (
              <div className="mx-auto w-full min-w-0 max-w-3xl space-y-7 py-8 print:max-w-none print:py-4">
                {current?.error && <p role="alert" className="rounded-lg bg-destructive/10 p-3 text-sm text-destructive">{current.error}</p>}
                {!turn && !current?.error && !current?.messages && <p role="status" className="text-sm text-muted-foreground">Loading conversation…</p>}
                {!turn && current?.messages?.length === 0 && <p className="text-sm text-muted-foreground">This conversation has no messages yet.</p>}
                {visibleMessages?.map((message, index) => {
                  const draft = editing?.id === message.id ? editing.content : undefined;
                  const regeneratingFrom = message.role === "assistant"
                    ? message.parent_id ?? messages?.slice(0, index).findLast(({ role }) => role === "user")?.id
                    : undefined;
                  const previousSibling = message.sibling_ids[message.sibling_index - 2];
                  const nextSibling = message.sibling_ids[message.sibling_index];
                  return (
                    <article key={message.id} ref={jump?.messageId === message.id ? jumpTarget : undefined} className={`min-w-0 ${exportIds.has(message.id) ? "" : "print:hidden"} ${message.role === "user" ? "ml-auto w-fit max-w-[90%] rounded-2xl bg-muted px-4 py-3 print:ml-0 print:w-full print:max-w-none print:px-0" : "max-w-full"}`}>
                      {message.role === "assistant" ? <AssistantModelBadge name={message.model_name} effort={message.reasoning_effort} /> : (
                        <h2 className="mb-1 text-xs font-semibold capitalize text-muted-foreground">{message.role === "user" ? "You" : message.role}</h2>
                      )}
                      {!turn && message.role === "assistant" && notices?.assistantId === message.id && (
                        <div className="mb-2"><WebFetchNoticeList failures={notices.failures} /></div>
                      )}
                      {message.status === "error" && <p role="alert" className="my-2 rounded-lg border border-destructive/30 bg-destructive/10 px-3 py-2 text-sm text-destructive">This message failed to complete.</p>}
                      {message.status === "stopped" && <p className="mb-2 text-xs text-muted-foreground">Response stopped</p>}
                      {!turn && message.role === "assistant" && message.status === "streaming" && (
                        <p role="status" className="mb-2 text-sm text-muted-foreground">Thinking…</p>
                      )}
                      <div className="min-w-0 max-w-full space-y-2">
                        {message.parts.map((part) => part.type === "text" ? (
                          message.role === "assistant"
                            ? <RichText key={part.id} text={part.text_content ?? ""}
                                streaming={message.status === "streaming"} cleanCitations />
                            : part.text_content?.trim() && <p key={part.id} className={`whitespace-pre-wrap [overflow-wrap:anywhere] ${draft === undefined ? "" : "hidden print:block"}`}>{part.text_content}</p>
                        ) : part.file_id ? (
                          <Attachment key={part.id} id={part.file_id} image={part.type === "image"}
                            generated={part.data?.generated === true}
                            expires={typeof part.data?.expires_at === "string" ? part.data.expires_at : undefined}
                            size={typeof part.data?.size_bytes === "number" ? part.data.size_bytes : undefined}
                            name={typeof part.data?.filename === "string" ? part.data.filename : uploadedFiles[part.file_id]?.filename}
                            rag_status={typeof part.data?.rag_status === "string" ? part.data.rag_status : uploadedFiles[part.file_id]?.rag_status}
                            rag_chunk_count={typeof part.data?.rag_chunk_count === "number" ? part.data.rag_chunk_count : uploadedFiles[part.file_id]?.rag_chunk_count} />
                        ) : part.type === "file" && part.data?.generated === true ? (
                          <FileAttachment key={part.id}
                            name={typeof part.data.filename === "string" ? part.data.filename : undefined}
                            status={typeof part.data.status === "string" ? part.data.status : undefined}
                            error={typeof part.data.error === "string" ? part.data.error : undefined} />
                        ) : part.type === "image" && part.data?.status === "generating" ? (
                          <ImageProgress key={part.id}
                            startedAt={typeof part.data.started_at === "string" ? part.data.started_at : message.created_at}
                            onCancel={async () => {
                              const result = await api.cancelImage(part.id);
                              return result.status === "cancelled";
                            }} />
                        ) : part.type === "image" && part.data?.status === "cancelled" ? (
                          <ImageCancelled key={part.id} />
                        ) : part.type === "image" && part.data?.status === "failed" ? (
                          <p key={part.id} role="alert" lang="zh" className="text-sm text-destructive">
                            {part.data.error_code === "image_rate_limited"
                              ? "\u5f53\u524d\u6bcf\u5206\u949f\u6700\u591a\u751f\u6210 2 \u5f20\u56fe\u7247\uff0c\u8bf7\u7a0d\u5019\u91cd\u8bd5\u3002"
                              : part.data.error_code === "image_timed_out"
                                ? "\u56fe\u7247\u751f\u6210\u8d85\u65f6\uff0c\u8bf7\u7a0d\u5019\u91cd\u8bd5\u3002"
                                : "\u56fe\u7247\u751f\u6210\u5931\u8d25\uff0c\u8bf7\u7a0d\u5019\u91cd\u8bd5\u3002"}
                          </p>
                        ) : null)}
                      </div>
                      {message.role === "assistant" && <Sources citations={message.citations} />}
                      {message.role === "assistant" && message.status !== "streaming" &&
                        <MessageUsage tokens={message.total_tokens} estimatedNok={message.estimated_nok} />}
                      {message.role === "user" && message.input_tokens != null &&
                        <MessageUsage prompt tokens={message.input_tokens} cached={message.cached_input_tokens}
                          estimatedNok={message.estimated_input_nok} />}
                      {draft !== undefined && (
                        <form className="print:hidden mt-2 space-y-2" onSubmit={(event) => {
                          event.preventDefault();
                          const files = message.parts.flatMap((part) => part.file_id ? [{
                            id: part.file_id,
                            kind: part.type,
                            filename: typeof part.data?.filename === "string" ? part.data.filename : undefined,
                          }] : []);
                          if (!actionsDisabled && (draft.trim() || files.length)) {
                            sendMessage(draft, files, { parent_message_id: message.parent_id });
                          }
                        }}>
                          <textarea aria-label="Edit message" rows={1} value={draft}
                            className="field-sizing-content max-h-60 min-h-10 w-full min-w-0 resize-none rounded-md border bg-background px-2 py-1"
                            disabled={actionsDisabled}
                            onChange={(event) => setEditing({ id: message.id, content: event.target.value })} />
                          <div className="flex flex-wrap justify-end gap-1">
                            <Button type="button" size="sm" variant="outline" onClick={() => setEditing(undefined)}>Cancel</Button>
                            <Button type="submit" size="sm" disabled={actionsDisabled || !model || (!draft.trim() && !message.parts.some((part) => part.file_id))}>Save &amp; Send</Button>
                          </div>
                        </form>
                      )}
                      <footer className="print:hidden mt-2 flex flex-wrap items-center gap-1 text-muted-foreground">
                        {message.sibling_count > 1 && (
                          <div role="group" aria-label="Message branches" className="flex items-center gap-1 text-xs tabular-nums">
                            <Button variant="ghost" size="icon" className="size-11 sm:size-8" aria-label="Previous branch"
                              disabled={actionsDisabled || !previousSibling} onClick={() => void switchBranch(previousSibling)}>&lt;</Button>
                            <span aria-live="polite">{message.sibling_index} / {message.sibling_count}</span>
                            <Button variant="ghost" size="icon" className="size-11 sm:size-8" aria-label="Next branch"
                              disabled={actionsDisabled || !nextSibling} onClick={() => void switchBranch(nextSibling)}>&gt;</Button>
                          </div>
                        )}
                        {message.role === "user" && draft === undefined && (
                          <Button variant="ghost" size="xs" className="min-h-11 sm:min-h-8" disabled={actionsDisabled} onClick={() => setEditing({
                            id: message.id,
                            content: message.parts.filter((part) => part.type === "text").map((part) => part.text_content ?? "").join("\n"),
                          })}>Edit</Button>
                        )}
                        {message.role === "assistant" && !message.parts.some((part) => part.data?.generated === true) && (
                          <Button variant="ghost" size="xs" className="min-h-11 sm:min-h-8" disabled={actionsDisabled || !model || !regeneratingFrom}
                            onClick={() => regeneratingFrom && !actionsDisabled && sendMessage("", [], { regenerate_from_user_message_id: regeneratingFrom })}>Regenerate</Button>
                        )}
                      </footer>
                    </article>
                  );
                })}
                {turn && <StreamingTurn {...turn} webFetchFailures={notices?.failures} onUpdate={scrollToLatest} />}

              </div>
            )}
          </section>
          <footer className="print:hidden shrink-0 bg-background px-4 pb-[calc(1rem+var(--chat-safe-area-bottom,env(safe-area-inset-bottom)))] pt-2 sm:pb-[calc(1.5rem+var(--chat-safe-area-bottom,env(safe-area-inset-bottom)))]">
            {current?.sendError && <p role="alert" className="mx-auto mb-2 max-w-3xl rounded-lg bg-destructive/10 p-2 text-sm text-destructive">{current.sendError}</p>}
            <Composer key={composerVersion} dropTarget={chatDropTarget} textareaRef={composerInput} model={model} ready={!switchingBranch && (!selection.id || !!current?.messages)}
              busy={!!turn} stopping={!!turn?.stopping} onSend={sendMessage} onStop={stop} />
            <div className="mx-auto mt-1 flex max-w-3xl justify-end">
              <DropdownMenu key={composerVersion}>
                <DropdownMenuTrigger render={<Button type="button" size="xs" variant="ghost" />}
                  aria-label={model ? `AI model: ${model.display_name}${effortLabel ? `, reasoning effort: ${effortLabel}` : ""}` : "Select AI model"}
                  className="max-w-full min-w-0">
                  <ModelTriggerLabel name={model?.display_name ?? "Model"} effort={effortLabel} />
                  <ChevronDown className="size-3 shrink-0" />
                </DropdownMenuTrigger>
                <DropdownMenuContent side="top" align="end" className="w-[min(20rem,calc(100vw-1.5rem))]">
                  <DropdownMenuGroup>
                    <DropdownMenuLabel>AI model</DropdownMenuLabel>
                    {models.length ? (
                      <DropdownMenuRadioGroup value={model?.id ?? ""} onValueChange={(modelId) => {
                        saveModelChoice(selection.id, modelId);
                        setModelChoice({ conversationId: selection.id, modelId });
                      }}>
                        {models.map((item) => (
                          <DropdownMenuRadioItem key={item.id} value={item.id} closeOnClick disabled={!!turn}>
                            <ModelOptionLabel name={item.display_name} description={modelDescription(item.deployment_name)} />
                          </DropdownMenuRadioItem>
                        ))}
                      </DropdownMenuRadioGroup>
                    ) : (
                      <DropdownMenuItem disabled>{modelsLoading ? "Loading models…" : modelError ? "Models unavailable" : "No models available"}</DropdownMenuItem>
                    )}
                  </DropdownMenuGroup>
                  {supportsReasoning && (
                    <>
                      <DropdownMenuSeparator />
                      <DropdownMenuGroup>
                        <DropdownMenuLabel>Reasoning effort</DropdownMenuLabel>
                        <DropdownMenuRadioGroup value={effort ?? ""} onValueChange={(value) => setEffortChoice({
                          selection,
                          value: availableEfforts.find((option) => option.value === value)?.value ?? null,
                        })}>
                          <DropdownMenuRadioItem value="" closeOnClick disabled={!!turn || switchingBranch}>Auto</DropdownMenuRadioItem>
                          {availableEfforts.map(({ value, label }) => (
                            <DropdownMenuRadioItem key={value} value={value} closeOnClick disabled={!!turn || switchingBranch}>{label}</DropdownMenuRadioItem>
                          ))}
                        </DropdownMenuRadioGroup>
                      </DropdownMenuGroup>
                    </>
                  )}
                </DropdownMenuContent>
              </DropdownMenu>
            </div>
          </footer>
        </section>
      </main>
      {showCreateProject && (
        <CreateProjectDialog
          onCreated={(projectId) => {
            setShowCreateProject(false);
            showProject(projectId);
            setProjectRefreshKey((v) => v + 1);
          }}
          onClose={() => setShowCreateProject(false)}
        />
      )}
      {moveTarget && (
        <PickProjectDialog
          currentProjectId={moveTarget.projectId}
          onSelect={(id) => moveConversation(moveTarget.conversationId, id)}
          onClose={() => setMoveTarget(undefined)}
        />
      )}
    </div>
  );
}
