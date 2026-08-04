"use client";

import {
  Bot,
  Check,
  ChevronDown,
  CircleAlert,
  History,
  LoaderCircle,
  RotateCcw,
  ScrollText,
  Send,
  UserRound,
} from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { FormEvent, KeyboardEvent, useEffect, useMemo, useState } from "react";

import { GraphExplorer } from "@/app/graph/graph-explorer";
import { API_REQUEST_HEADERS, apiUrl } from "@/lib/api";
import { LAST_RUN_STORAGE_KEY } from "@/lib/run-session";
import {
  createPlannerSessionId,
  forgetPlannerSession,
  plannerSessionTitle,
  readPlannerSessions,
  setActivePlannerSession,
  upsertPlannerSession,
  type PlannerSessionRecord,
} from "@/lib/planner-session";
import {
  CATEGORY_LABELS,
  crisisGraphHighlights,
  formatChangeValue,
  getAffectedFields,
  SCOPE_LABELS,
  type CrisisChange,
} from "@/lib/crisis-changes";

type PlannerOutput = {
  draft_id: string;
  contract_id: string;
  status:
    | "COLLECTING"
    | "NEEDS_CLARIFICATION"
    | "READY_FOR_CONFIRMATION"
    | "CONFIRMED";
  assistant_message: string;
  changes: CrisisChange[];
  missing_fields: string[];
  requires_confirmation: boolean;
};

type PlannerChatResponse = {
  intent: "GENERAL" | "CONTRACT";
  assistant_message: string;
  draft: PlannerOutput | null;
};

type ChatMessage = {
  id: string;
  role: "user" | "assistant";
  content: string;
};

type ApiError = {
  detail?: string;
};

const SESSION_STATUS_LABELS: Record<string, string> = {
  COLLECTING: "Đang thu thập",
  NEEDS_CLARIFICATION: "Cần làm rõ",
  READY_FOR_CONFIRMATION: "Chờ xác nhận",
  CONFIRMED: "Đã xác nhận",
};

function sessionStatusLabel(status: string | null): string {
  if (!status) return "Chưa có mapping";
  return SESSION_STATUS_LABELS[status] ?? status;
}

function formatSessionTime(isoTime: string): string {
  const when = new Date(isoTime);
  if (Number.isNaN(when.getTime())) return "";
  return new Intl.DateTimeFormat("vi-VN", {
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  }).format(when);
}

async function readJson<T>(response: Response): Promise<T> {
  const payload = await response.json().catch(() => ({})) as T & ApiError;
  if (!response.ok) {
    throw new Error(
      typeof payload.detail === "string"
        ? payload.detail
        : `Yêu cầu thất bại (HTTP ${response.status}).`,
    );
  }
  return payload;
}

export function PlannerWorkspace() {
  const router = useRouter();
  const [draft, setDraft] = useState<PlannerOutput | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [redirecting, setRedirecting] = useState(false);
  const [error, setError] = useState("");

  // Restoring is asynchronous, so the first paint is the empty state either
  // way; this only keeps the composer from looking ready before it is.
  const [restoring, setRestoring] = useState(false);
  // Which stored session the page is showing. Created on the first turn, kept
  // across reloads, and swapped when an archived session is reopened.
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [pastSessions, setPastSessions] = useState<PlannerSessionRecord[]>([]);
  // The pipeline run the rest of the app is currently showing. /agent writes it
  // when a run finishes; reading it here is how this tab notices that the
  // baseline moved on while a transcript stayed open.
  const [liveRunId, setLiveRunId] = useState<string | null>(null);
  const [sessionBaselineRunId, setSessionBaselineRunId] = useState<string | null>(null);
  const [historyOpen, setHistoryOpen] = useState(false);

  /** Reload one archived session's draft; the transcript comes from storage. */
  const loadSessionDraft = async (
    record: PlannerSessionRecord,
    signal?: AbortSignal,
  ): Promise<{ draft: PlannerOutput | null; failure: string; gone: boolean }> => {
    if (!record.draftId) return { draft: null, failure: "", gone: false };
    try {
      const response = await fetch(
        apiUrl(`/planner/drafts/${encodeURIComponent(record.draftId)}`),
        {
          signal,
          headers: { Accept: "application/json", ...API_REQUEST_HEADERS },
        },
      );
      if (response.status === 404) return { draft: null, failure: "", gone: true };
      return { draft: await readJson<PlannerOutput>(response), failure: "", gone: false };
    } catch (loadError) {
      // The transcript is still worth showing; the stored draft id stays put so
      // a later attempt can pick the mapping back up.
      return {
        draft: null,
        gone: false,
        failure: loadError instanceof Error
          ? loadError.message
          : "Không khôi phục được mapping của phiên này.",
      };
    }
  };

  // The transcript is client state, the mapping is a server draft. Reload the
  // draft from the API rather than from storage: it is the authoritative copy
  // and may have moved on (confirmed by the run this page handed off to).
  useEffect(() => {
    const store = readPlannerSessions();
    if (store.sessions.length === 0) return;
    // An active id with no record is a session started but never used: keep the
    // page blank rather than pulling the previous conversation back in.
    const active = store.activeSessionId
      ? store.sessions.find((session) => session.sessionId === store.activeSessionId) ?? null
      : store.sessions[0] ?? null;
    const controller = new AbortController();

    const restore = async () => {
      setRestoring(true);
      try {
        if (!active) {
          // Keep the setState below off the effect's synchronous path.
          await Promise.resolve();
          if (controller.signal.aborted) return;
          setSessionId(store.activeSessionId);
          setPastSessions(store.sessions);
          return;
        }
        const { draft: restored, failure, gone } = await loadSessionDraft(
          active,
          controller.signal,
        );
        if (controller.signal.aborted) return;
        if (gone) {
          // The draft was reset or expired server-side; stop resurrecting it.
          const remaining = forgetPlannerSession(active.sessionId);
          setPastSessions(remaining.sessions);
          return;
        }
        setSessionId(active.sessionId);
        setPastSessions(
          store.sessions.filter((session) => session.sessionId !== active.sessionId),
        );
        if (restored) setDraft(restored);
        if (active.messages.length > 0) setMessages(active.messages);
        if (failure) setError(failure);
      } finally {
        if (!controller.signal.aborted) setRestoring(false);
      }
    };

    void restore();
    return () => controller.abort();
  }, []);

  // localStorage does not fire `storage` in the tab that wrote it, and /agent
  // may finish a run while this page is mounted, so poll rather than subscribe.
  useEffect(() => {
    const read = () => {
      setLiveRunId(window.localStorage.getItem(LAST_RUN_STORAGE_KEY));
      const store = readPlannerSessions();
      const current = store.sessions.find(
        (session) => session.sessionId === store.activeSessionId,
      );
      setSessionBaselineRunId(current?.baselineRunId ?? null);
    };
    read();
    const timer = window.setInterval(read, 4000);
    window.addEventListener("storage", read);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener("storage", read);
    };
  }, [sessionId, draft]);

  // Written on every change so a reload lands on the latest turn, not the one
  // that happened to precede a navigation.
  useEffect(() => {
    if (!sessionId) return;
    if (!draft && messages.length === 0) return;
    upsertPlannerSession({
      sessionId,
      draftId: draft?.draft_id ?? null,
      contractId: draft?.contract_id ?? null,
      status: draft?.status ?? null,
      title: plannerSessionTitle(messages, draft?.contract_id ?? null),
      updatedAt: new Date().toISOString(),
      messages,
      // Stamped on first write and never overwritten, so a transcript keeps
      // naming the baseline it was actually composed against.
      baselineRunId: liveRunId,
    });
  }, [sessionId, draft, messages, liveRunId]);

  const isConfirmed = draft?.status === "CONFIRMED";
  const canConfirm = Boolean(
    draft?.status === "READY_FOR_CONFIRMATION" && draft.requires_confirmation,
  );

  const graphContractId = draft?.contract_id || null;
  // The confirm hands off to /agent before the scenario exists, so this panel
  // only ever shows the baseline graph.
  const graphId: string | null = null;
  const graphHighlights = useMemo(
    () =>
      graphContractId
        ? crisisGraphHighlights(draft?.changes || [], graphContractId)
        : [],
    [draft?.changes, graphContractId],
  );

  const sendMessage = async (event?: FormEvent) => {
    event?.preventDefault();
    const content = input.trim();
    // Sending mid-restore would race the restored transcript over the new turn.
    if (!content || submitting || restoring || isConfirmed) return;

    setSubmitting(true);
    setError("");
    setInput("");
    // The first turn of a fresh page is what creates the stored session.
    if (!sessionId) setSessionId(createPlannerSessionId());
    const userMessage: ChatMessage = {
      id: crypto.randomUUID(),
      role: "user",
      content,
    };
    setMessages((current) => [
      ...current,
      userMessage,
    ]);
    const bootstrapMessage = messages.length
      ? [...messages, userMessage]
        .map((message) => `${message.role === "user" ? "Người dùng" : "Planner"}: ${message.content}`)
        .join("\n")
      : content;

    try {
      const response = await fetch(apiUrl("/planner/chat"), {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json",
          ...API_REQUEST_HEADERS,
        },
        body: JSON.stringify({
          message: draft ? content : bootstrapMessage,
          draft_id: draft?.draft_id ?? null,
        }),
      });
      const chatResponse = await readJson<PlannerChatResponse>(response);
      if (chatResponse.draft) {
        setDraft(chatResponse.draft);
      }
      setMessages((current) => [
        ...current,
        {
          id: crypto.randomUUID(),
          role: "assistant",
          content: chatResponse.assistant_message,
        },
      ]);
    } catch (sendError) {
      const detail = sendError instanceof Error
        ? sendError.message
        : "Planner chưa thể xử lý nội dung.";
      if (draft) {
        setInput(content);
        setMessages((current) => current.filter((message) => message.id !== userMessage.id));
        setError(detail);
      } else {
        setMessages((current) => [
          ...current,
          {
            id: crypto.randomUUID(),
            role: "assistant",
            content: detail,
          },
        ]);
      }
    } finally {
      setSubmitting(false);
    }
  };

  const confirmDraft = async () => {
    if (!draft || !canConfirm || submitting) return;
    setSubmitting(true);
    setError("");
    try {
      // Start the run in the background and hand over immediately: confirm is
      // dominated by a Planner LLM turn, so awaiting it here would mean the
      // whole trace is already over before the log page can subscribe.
      const response = await fetch(
        apiUrl(
          `/planner/drafts/${encodeURIComponent(draft.draft_id)}/confirm/start`,
        ),
        {
          method: "POST",
          headers: {
            Accept: "application/json",
            ...API_REQUEST_HEADERS,
          },
        },
      );
      await readJson<{ draft_id: string; status: string }>(response);
      setRedirecting(true);
      router.push(
        `/agent?draft=${encodeURIComponent(draft.draft_id)}`
          + `&contract=${encodeURIComponent(draft.contract_id)}`,
      );
      return;
    } catch (confirmError) {
      setError(
        confirmError instanceof Error
          ? confirmError.message
          : "Không thể xác nhận bản nháp.",
      );
    } finally {
      setSubmitting(false);
    }
  };

  /**
   * Start a fresh Crisis Card. The previous session is archived, not deleted:
   * its draft stays on the server and its transcript stays in storage, so it
   * can be reopened from the history list.
   */
  const startNewSession = () => {
    if (submitting || restoring) return;
    // Storage already holds the current session; read it back as the archive.
    const store = readPlannerSessions();
    const nextSessionId = createPlannerSessionId();
    setActivePlannerSession(nextSessionId);
    setPastSessions(
      store.sessions.filter((session) => session.sessionId !== nextSessionId),
    );
    setSessionId(nextSessionId);
    setHistoryOpen(false);
    setDraft(null);
    setMessages([]);
    setInput("");
    setError("");
  };

  /** Reopen an archived session with its transcript, mapping and graph. */
  const openSession = async (record: PlannerSessionRecord) => {
    if (submitting || restoring || record.sessionId === sessionId) {
      setHistoryOpen(false);
      return;
    }
    setHistoryOpen(false);
    setError("");
    setInput("");
    setDraft(null);
    setMessages(record.messages);
    setSessionId(record.sessionId);
    setActivePlannerSession(record.sessionId);
    setPastSessions(
      readPlannerSessions().sessions.filter(
        (session) => session.sessionId !== record.sessionId,
      ),
    );

    setRestoring(true);
    try {
      const { draft: restored, failure, gone } = await loadSessionDraft(record);
      if (gone) {
        setError(
          "Bản nháp của phiên này không còn trên server; chỉ xem lại được hội thoại.",
        );
        return;
      }
      if (restored) setDraft(restored);
      if (failure) setError(failure);
    } finally {
      setRestoring(false);
    }
  };

  const handleComposerKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      void sendMessage();
    }
  };

  return (
    <div className="mx-auto flex w-full max-w-7xl flex-col gap-5">
      <section className="grid gap-5 lg:grid-cols-[minmax(0,1.35fr)_minmax(340px,.65fr)]">
        <div className="overflow-hidden rounded-3xl border border-[var(--fin-border)] bg-[var(--fin-surface)] shadow-2xl shadow-black/20">
          <div className="border-b border-[var(--fin-soft-border)] px-5 py-5 sm:px-7">
            <div className="flex flex-wrap items-start justify-between gap-4">
              <div>
                <p className="text-xs font-semibold uppercase tracking-[0.2em] text-emerald-500">
                  Crisis Planner
                </p>
                <h1 className="mt-2 text-2xl font-semibold tracking-tight sm:text-3xl">
                  Mô tả khủng hoảng, kiểm tra rồi xác nhận
                </h1>
                <p className="mt-2 max-w-2xl text-sm leading-6 text-[var(--fin-muted)]">
                  Mô tả hợp đồng bằng mã, tên khách hàng hoặc nội dung nghiệp vụ. Planner sẽ
                  tự nhận diện và lập mapping; chưa cập nhật dữ liệu hoặc chạy pipeline.
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                {draft && isConfirmed && (
                  <Link
                    href={`/agent?draft=${encodeURIComponent(draft.draft_id)}`
                      + `&contract=${encodeURIComponent(draft.contract_id)}`}
                    className="inline-flex items-center gap-2 rounded-xl border border-emerald-500/30 bg-emerald-500/10 px-3 py-2 text-sm font-medium text-emerald-400 transition hover:bg-emerald-500/15"
                  >
                    <ScrollText className="size-4" />
                    Mở lại nhật ký scenario
                  </Link>
                )}

                {pastSessions.length > 0 && (
                  <button
                    type="button"
                    onClick={() => setHistoryOpen((open) => !open)}
                    aria-expanded={historyOpen}
                    aria-controls="planner-history"
                    className={`inline-flex items-center gap-2 rounded-xl border px-3 py-2 text-sm font-medium transition ${
                      historyOpen
                        ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-400"
                        : "border-[var(--fin-soft-border)] text-[var(--fin-muted)] hover:border-emerald-500/40 hover:text-emerald-500"
                    }`}
                  >
                    <History className="size-4" />
                    Phiên trước ({pastSessions.length})
                    <ChevronDown
                      className={`size-4 transition-transform ${historyOpen ? "rotate-180" : ""}`}
                    />
                  </button>
                )}

                {(draft || messages.length > 0) && (
                  <button
                    type="button"
                    onClick={startNewSession}
                    disabled={submitting || restoring}
                    title="Lưu phiên hiện tại vào lịch sử và bắt đầu Crisis Card mới"
                    className="inline-flex items-center gap-2 rounded-xl border border-[var(--fin-soft-border)] px-3 py-2 text-sm font-medium text-[var(--fin-muted)] transition hover:border-emerald-500/40 hover:text-emerald-500 disabled:opacity-50"
                  >
                    <RotateCcw className="size-4" />
                    Bản nháp mới
                  </button>
                )}
              </div>
            </div>

            {/* A Crisis Card is measured against one Finance baseline, and the
                server binds the draft to it on confirm. The transcript outlives
                tab switches and new runs, so say plainly which baseline this
                conversation belongs to — and warn, rather than silently wipe,
                when a newer one exists. Wiping mid-demo would destroy a card the
                operator was still typing. */}
            {sessionBaselineRunId && liveRunId && sessionBaselineRunId !== liveRunId ? (
              <div className="mt-4 flex flex-wrap items-center gap-x-3 gap-y-2 rounded-xl border border-amber-400/30 bg-amber-400/[0.07] px-4 py-3">
                <span className="text-sm text-amber-100">
                  Phiên này soạn trên baseline <span className="font-mono">#{sessionBaselineRunId}</span>,
                  nhưng baseline đang chạy là <span className="font-mono">#{liveRunId}</span>.
                </span>
                <button
                  type="button"
                  onClick={startNewSession}
                  disabled={submitting || restoring}
                  className="rounded-lg border border-amber-400/40 px-2.5 py-1 text-xs font-medium text-amber-100 transition hover:bg-amber-400/10 disabled:opacity-50"
                >
                  Mở bản nháp mới cho #{liveRunId}
                </button>
              </div>
            ) : sessionBaselineRunId ? (
              <p className="mt-3 font-mono text-[11px] text-[var(--fin-muted)]">
                Gắn với baseline #{sessionBaselineRunId}
              </p>
            ) : null}

            {/* In flow, not a dropdown: the card clips overflow, so an absolute
                panel would be cut off on the left. */}
            {historyOpen && pastSessions.length > 0 && (
              <div
                id="planner-history"
                className="mt-4 max-h-80 overflow-y-auto rounded-2xl border border-[var(--fin-soft-border)] bg-[var(--fin-surface-raised)] p-2"
              >
                <ul className="space-y-1">
                  {pastSessions.map((session) => (
                    <li key={session.sessionId}>
                      <button
                        type="button"
                        onClick={() => void openSession(session)}
                        className="w-full rounded-xl px-3 py-2.5 text-left transition hover:bg-white/5"
                      >
                        <p className="line-clamp-2 text-sm leading-5">
                          {session.title}
                        </p>
                        <p className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-[var(--fin-muted)]">
                          {session.contractId && (
                            <span className="font-mono">{session.contractId}</span>
                          )}
                          <span>{sessionStatusLabel(session.status)}</span>
                          <span aria-hidden="true">·</span>
                          <span>{formatSessionTime(session.updatedAt)}</span>
                        </p>
                      </button>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>

          <div className="flex min-h-[420px] flex-col">
            <div className="flex-1 space-y-4 overflow-y-auto px-5 py-6 sm:px-7">
              {messages.length === 0 && restoring ? (
                <div className="flex min-h-64 items-center justify-center gap-3 text-sm text-[var(--fin-muted)]">
                  <LoaderCircle className="size-4 animate-spin text-emerald-500" />
                  Đang khôi phục phiên Planner trước đó...
                </div>
              ) : messages.length === 0 ? (
                <div className="flex min-h-64 flex-col items-center justify-center text-center">
                  <div className="grid size-12 place-items-center rounded-2xl bg-emerald-500/10 text-emerald-500">
                    <Bot className="size-6" />
                  </div>
                  <p className="mt-4 font-medium">Planner đang chờ Crisis Card</p>
                  <p className="mt-2 max-w-md text-sm leading-6 text-[var(--fin-muted)]">
                    Ví dụ: “Hợp đồng CON-004 trễ 10 ngày và chi phí các đơn hàng còn
                    lại tăng 15%.”
                  </p>
                </div>
              ) : (
                messages.map((message) => (
                  <div
                    key={message.id}
                    className={`flex gap-3 ${message.role === "user" ? "justify-end" : "justify-start"}`}
                  >
                    {message.role === "assistant" && (
                      <span className="mt-1 grid size-8 shrink-0 place-items-center rounded-xl bg-emerald-500/10 text-emerald-500">
                        <Bot className="size-4" />
                      </span>
                    )}
                    <div
                      className={`max-w-[82%] rounded-2xl px-4 py-3 text-sm leading-6 ${
                        message.role === "user"
                          ? "bg-emerald-500 text-emerald-950"
                          : "border border-[var(--fin-soft-border)] bg-[var(--fin-surface-raised)]"
                      }`}
                    >
                      {message.content}
                    </div>
                    {message.role === "user" && (
                      <span className="mt-1 grid size-8 shrink-0 place-items-center rounded-xl bg-white/5 text-[var(--fin-muted)]">
                        <UserRound className="size-4" />
                      </span>
                    )}
                  </div>
                ))
              )}
              {submitting && (
                <div className="flex items-center gap-3 text-sm text-[var(--fin-muted)]">
                  <LoaderCircle className="size-4 animate-spin text-emerald-500" />
                  Planner đang phân tích...
                </div>
              )}
            </div>

            <form
              onSubmit={(event) => void sendMessage(event)}
              className="border-t border-[var(--fin-soft-border)] p-4 sm:p-5"
            >
              {error && (
                <div className="mb-3 flex items-start gap-2 rounded-xl border border-red-500/20 bg-red-500/10 px-3 py-2 text-sm text-red-400">
                  <CircleAlert className="mt-0.5 size-4 shrink-0" />
                  {error}
                </div>
              )}
              <div className="flex items-end gap-3">
                <textarea
                  value={input}
                  onChange={(event) => setInput(event.target.value)}
                  onKeyDown={handleComposerKeyDown}
                  disabled={submitting || restoring || isConfirmed}
                  rows={2}
                  maxLength={4000}
                  placeholder={
                    isConfirmed
                      ? "Mapping đã được xác nhận."
                      : draft
                        ? "Bổ sung hoặc sửa dữ kiện cho bản nháp..."
                        : "Nhập Crisis Card; có thể nêu mã, khách hàng hoặc mô tả hợp đồng..."
                  }
                  className="min-h-12 flex-1 resize-none rounded-2xl border border-[var(--fin-soft-border)] bg-[var(--fin-surface-raised)] px-4 py-3 text-sm leading-6 outline-none transition placeholder:text-[var(--fin-muted)] focus:border-emerald-500/60 disabled:cursor-not-allowed disabled:opacity-60"
                />
                <button
                  type="submit"
                  disabled={!input.trim() || submitting || restoring || isConfirmed}
                  aria-label="Gửi cho Planner"
                  className="grid size-12 shrink-0 place-items-center rounded-2xl bg-emerald-500 text-emerald-950 transition hover:bg-emerald-400 disabled:cursor-not-allowed disabled:opacity-40"
                >
                  <Send className="size-5" />
                </button>
              </div>
              <p className="mt-2 text-xs text-[var(--fin-muted)]">
                Enter để gửi · Shift + Enter để xuống dòng
              </p>
            </form>
          </div>
        </div>

        <aside className="self-start rounded-3xl border border-[var(--fin-border)] bg-[var(--fin-surface)] p-5 shadow-2xl shadow-black/20 sm:p-6 lg:sticky lg:top-28">
          <div className="flex items-center justify-between gap-3">
            <div>
              <p className="text-xs font-semibold uppercase tracking-[0.18em] text-emerald-500">
                Mapping đề xuất
              </p>
              <p className="mt-2 font-mono text-sm text-[var(--fin-muted)]">
                {draft?.contract_id ?? "Hợp đồng sẽ được nhận diện từ nội dung chat"}
              </p>
            </div>
            {draft && (
              <span
                className={`rounded-full px-3 py-1 text-xs font-semibold ${
                  isConfirmed
                    ? "bg-emerald-500/15 text-emerald-500"
                    : canConfirm
                      ? "bg-amber-500/15 text-amber-400"
                      : "bg-white/5 text-[var(--fin-muted)]"
                }`}
              >
                {isConfirmed ? "Đã xác nhận" : canConfirm ? "Chờ xác nhận" : "Đang thu thập"}
              </span>
            )}
          </div>

          <div className="mt-5 space-y-3">
            {draft?.changes.length ? (
              draft.changes.map((change) => {
                const affectedFields = getAffectedFields(change);
                return (
                  <article
                    key={change.change_id}
                    className="rounded-2xl border border-[var(--fin-soft-border)] bg-[var(--fin-surface-raised)] p-4"
                  >
                    <div className="flex items-center justify-between gap-3">
                      <div>
                        <p className="text-xs font-mono text-[var(--fin-muted)]">
                          {change.change_id}
                        </p>
                        <h2 className="mt-1 font-semibold">
                          {CATEGORY_LABELS[change.category]}
                        </h2>
                      </div>
                      <span className="text-xs font-medium text-emerald-500">
                        {Math.round(change.confidence * 100)}%
                      </span>
                    </div>
                    <p className="mt-4 text-lg font-semibold text-emerald-500">
                      {formatChangeValue(change)}
                    </p>
                    <dl className="mt-4 space-y-2 text-sm">
                      <div className="flex justify-between gap-4">
                        <dt className="text-[var(--fin-muted)]">Phạm vi</dt>
                        <dd className="text-right">
                          {SCOPE_LABELS[change.scope] ?? change.scope}
                        </dd>
                      </div>
                      {change.target_record_ids.length > 0 && (
                        <div className="flex justify-between gap-4">
                          <dt className="text-[var(--fin-muted)]">
                            Bản ghi mục tiêu
                          </dt>
                          <dd className="text-right font-mono text-xs">
                            {change.target_record_ids.join(", ")}
                          </dd>
                        </div>
                      )}
                      <div className="border-t border-[var(--fin-soft-border)] pt-2">
                        <dt className="text-[var(--fin-muted)]">
                          Trường sẽ thay đổi
                        </dt>
                        <dd className="mt-2 space-y-2">
                          {affectedFields.map((field) => (
                            <div key={field.path}>
                              <code className="inline-flex rounded-md bg-emerald-500/10 px-2 py-1 font-mono text-xs text-emerald-400">
                                {field.path}
                              </code>
                              <p className="mt-1 text-xs leading-5 text-[var(--fin-muted)]">
                                {field.label}
                              </p>
                            </div>
                          ))}
                        </dd>
                      </div>
                      <div className="border-t border-[var(--fin-soft-border)] pt-2">
                        <dt className="text-[var(--fin-muted)]">Nguồn trích xuất</dt>
                        <dd className="mt-1 leading-5">“{change.source_text}”</dd>
                      </div>
                    </dl>
                  </article>
                );
              })
            ) : (
              <div className="rounded-2xl border border-dashed border-[var(--fin-soft-border)] px-4 py-10 text-center text-sm leading-6 text-[var(--fin-muted)]">
                Mapping sẽ xuất hiện sau khi Planner phân tích tin nhắn đầu tiên.
              </div>
            )}
          </div>

          {draft?.missing_fields.length ? (
            <div className="mt-4 rounded-2xl border border-amber-500/20 bg-amber-500/10 p-4 text-sm text-amber-300">
              Cần làm rõ: {draft.missing_fields.join(", ")}
            </div>
          ) : null}

          <button
            type="button"
            onClick={() => void confirmDraft()}
            disabled={!canConfirm || submitting || redirecting}
            className="mt-5 inline-flex h-12 w-full items-center justify-center gap-2 rounded-2xl bg-emerald-500 font-semibold text-emerald-950 transition hover:bg-emerald-400 disabled:cursor-not-allowed disabled:bg-white/5 disabled:text-[var(--fin-muted)]"
          >
            {redirecting ? (
              <LoaderCircle className="size-5 animate-spin" />
            ) : (
              <Check className="size-5" />
            )}
            {redirecting
              ? "Đang mở nhật ký tính toán..."
              : submitting
                ? "Đang chạy Finance–Risk–Decision..."
                : isConfirmed
                  ? "Scenario pipeline đã hoàn tất"
                  : "Xác nhận và chạy scenario"}
          </button>
          <p className="mt-3 text-center text-xs leading-5 text-[var(--fin-muted)]">
            Dùng Finance baseline đã chọn, chạy Risk–Decision bằng state cục bộ
            và chỉ ghi ba package vào context khi toàn bộ luồng hoàn tất.
          </p>
        </aside>
      </section>

      <section className="space-y-3">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <p className="text-xs font-semibold uppercase tracking-[0.18em] text-emerald-500">
              Bản đồ tính toán
            </p>
            <h2 className="mt-2 text-xl font-semibold tracking-tight sm:text-2xl">
              Crisis Card chạm vào đâu trong graph
            </h2>
            <p className="mt-2 max-w-2xl text-sm leading-6 text-[var(--fin-muted)]">
              {graphContractId
                ? "Graph này thuộc đúng hợp đồng đang có trên Crisis Card và chỉ được dựng sau khi Finance, Risk, Decision đã hoàn tất vào database. Phần tô sáng cho biết change sẽ làm lệch node nào."
                : "Planner cần xác định mã hợp đồng trước khi tải graph. Hệ thống không tự lấy graph mới nhất của một hợp đồng khác."}
            </p>
          </div>
          <span className="shrink-0 rounded-full bg-white/5 px-3 py-1 font-mono text-xs font-semibold text-[var(--fin-muted)]">
            Graph theo hợp đồng
          </span>
        </div>

        {graphContractId ? (
          <GraphExplorer
            graphId={graphId}
            contractId={graphContractId}
            lockContract
            highlights={graphHighlights}
          />
        ) : (
          <div className="flex min-h-52 items-center justify-center rounded-2xl border border-dashed border-[var(--fin-soft-border)] bg-[var(--fin-surface)] px-6 text-center">
            <div>
              <CircleAlert className="mx-auto size-5 text-amber-300" aria-hidden="true" />
              <p className="mt-3 text-sm font-semibold">Chưa có hợp đồng để tải graph</p>
              <p className="mt-1 text-xs leading-5 text-[var(--fin-muted)]">
                Nhập Crisis Card có mã hợp đồng; graph tương ứng sẽ xuất hiện khi hợp đồng đã chạy đủ ba agent.
              </p>
            </div>
          </div>
        )}
      </section>
    </div>
  );
}
