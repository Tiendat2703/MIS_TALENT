"use client";

import {
  ArrowUpRight,
  Bot,
  Check,
  CircleAlert,
  LoaderCircle,
  RotateCcw,
  Send,
  UserRound,
} from "lucide-react";
import Link from "next/link";
import { FormEvent, KeyboardEvent, useMemo, useState } from "react";

import { GraphExplorer } from "@/app/graph/graph-explorer";
import { API_REQUEST_HEADERS, apiUrl } from "@/lib/api";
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

type PlannerScenarioExecutionResult = {
  draft_id: string;
  scenario_id: string;
  baseline_session_id: number;
  scenario_session_id: number | null;
  graph_id: string;
  calculators_run: string[];
  status: "RUNNING" | "COMPLETE" | "FAILED";
  tool_called: "create_crisis_scenario";
};

type ChatMessage = {
  id: string;
  role: "user" | "assistant";
  content: string;
};

type ApiError = {
  detail?: string;
};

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
  const [draft, setDraft] = useState<PlannerOutput | null>(null);
  const [execution, setExecution] =
    useState<PlannerScenarioExecutionResult | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");

  const isConfirmed = draft?.status === "CONFIRMED";
  const canConfirm = Boolean(
    draft?.status === "READY_FOR_CONFIRMATION" && draft.requires_confirmation,
  );

  const graphContractId = draft?.contract_id || null;
  // Before confirmation there is no scenario graph yet, so the panel reads the
  // most recent graph in Neo4j; after it, the run pins its own graph_id.
  const graphId = execution?.graph_id || null;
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
    if (!content || submitting || isConfirmed) return;

    setSubmitting(true);
    setError("");
    setInput("");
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
      const response = await fetch(
        apiUrl(`/planner/drafts/${encodeURIComponent(draft.draft_id)}/confirm`),
        {
          method: "POST",
          headers: {
            Accept: "application/json",
            ...API_REQUEST_HEADERS,
          },
        },
      );
      const confirmed =
        await readJson<PlannerScenarioExecutionResult>(response);
      setExecution(confirmed);
      setDraft({
        ...draft,
        status: "CONFIRMED",
        assistant_message:
          "Đã xác nhận mapping và hoàn tất Finance–Risk–Decision scenario.",
        missing_fields: [],
        requires_confirmation: false,
      });
      setMessages((current) => [
        ...current,
        {
          id: crypto.randomUUID(),
          role: "assistant",
          content: (
            `Đã hoàn tất ${confirmed.scenario_id} trên session ` +
            `${confirmed.baseline_session_id}: FinanceChange, RiskChange và ` +
            "DecisionChange đã được cập nhật."
          ),
        },
      ]);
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

  const resetDraft = async () => {
    if (submitting) return;
    setSubmitting(true);
    setError("");
    try {
      if (draft) {
        const response = await fetch(
          apiUrl(`/planner/drafts/${encodeURIComponent(draft.draft_id)}/reset`),
          {
            method: "POST",
            headers: { Accept: "application/json", ...API_REQUEST_HEADERS },
          },
        );
        await readJson<{ reset: true }>(response);
      }
      setDraft(null);
      setExecution(null);
      setMessages([]);
      setInput("");
    } catch (resetError) {
      setError(
        resetError instanceof Error
          ? resetError.message
          : "Không thể tạo lại bản nháp.",
      );
    } finally {
      setSubmitting(false);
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
              {draft && (
                <button
                  type="button"
                  onClick={() => void resetDraft()}
                  disabled={submitting}
                  className="inline-flex items-center gap-2 rounded-xl border border-[var(--fin-soft-border)] px-3 py-2 text-sm font-medium text-[var(--fin-muted)] transition hover:border-emerald-500/40 hover:text-emerald-500 disabled:opacity-50"
                >
                  <RotateCcw className="size-4" />
                  Bản nháp mới
                </button>
              )}
            </div>
          </div>

          <div className="flex min-h-[420px] flex-col">
            <div className="flex-1 space-y-4 overflow-y-auto px-5 py-6 sm:px-7">
              {messages.length === 0 ? (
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
                  disabled={submitting || isConfirmed}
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
                  disabled={!input.trim() || submitting || isConfirmed}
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

          {execution ? (
            <div className="mt-4 rounded-2xl border border-emerald-500/20 bg-emerald-500/10 p-4 text-sm">
              <p className="font-semibold text-emerald-400">
                Finance–Risk–Decision đã hoàn tất
              </p>
              <dl className="mt-3 space-y-2 text-xs">
                <div className="flex justify-between gap-4">
                  <dt className="text-[var(--fin-muted)]">Scenario</dt>
                  <dd className="text-right font-mono">
                    {execution.scenario_id}
                  </dd>
                </div>
                <div className="flex justify-between gap-4">
                  <dt className="text-[var(--fin-muted)]">Session</dt>
                  <dd className="font-mono">
                    {execution.baseline_session_id}
                  </dd>
                </div>
                <div className="flex justify-between gap-4">
                  <dt className="text-[var(--fin-muted)]">Đã ghi</dt>
                  <dd className="text-right">
                    FinanceChange, RiskChange, DecisionChange
                  </dd>
                </div>
                <div className="flex justify-between gap-4">
                  <dt className="text-[var(--fin-muted)]">Graph</dt>
                  <dd className="text-right font-mono">
                    {execution.graph_id}
                  </dd>
                </div>
                <div className="flex justify-between gap-4">
                  <dt className="text-[var(--fin-muted)]">Calculators</dt>
                  <dd className="text-right">
                    {execution.calculators_run.join(", ")}
                  </dd>
                </div>
              </dl>
              <Link
                href={{
                  pathname: "/dashboard",
                  query: {
                    run: execution.baseline_session_id,
                    scenario: execution.scenario_id,
                    view: "compare",
                    ...(draft?.contract_id ? { contract: draft.contract_id } : {}),
                  },
                }}
                className="mt-4 inline-flex min-h-10 w-full items-center justify-center gap-2 rounded-xl border border-emerald-400/25 bg-emerald-400/10 px-4 text-xs font-semibold text-emerald-300 transition hover:bg-emerald-400/15 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-300/60"
              >
                Mở dashboard so sánh
                <ArrowUpRight className="size-3.5" aria-hidden="true" />
              </Link>
            </div>
          ) : null}

          <button
            type="button"
            onClick={() => void confirmDraft()}
            disabled={!canConfirm || submitting}
            className="mt-5 inline-flex h-12 w-full items-center justify-center gap-2 rounded-2xl bg-emerald-500 font-semibold text-emerald-950 transition hover:bg-emerald-400 disabled:cursor-not-allowed disabled:bg-white/5 disabled:text-[var(--fin-muted)]"
          >
            <Check className="size-5" />
            {submitting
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
                ? "Scenario chạy trên state cục bộ nên graph vẫn giữ giá trị baseline; phần tô sáng cho biết change sẽ làm lệch node nào."
                : "Đang xem graph baseline. Khi Planner khóa được mã hợp đồng, graph sẽ chuyển sang hợp đồng đó và tô sáng node bị Crisis Card tác động."}
            </p>
          </div>
          <span className="shrink-0 rounded-full bg-white/5 px-3 py-1 font-mono text-xs font-semibold text-[var(--fin-muted)]">
            {execution ? execution.graph_id : "Graph baseline gần nhất"}
          </span>
        </div>

        {/* Rendered even without a draft: the baseline graph is worth reading on
            its own, and the contract picker stays live until Planner pins one. */}
        <GraphExplorer
          graphId={graphId}
          contractId={graphContractId}
          lockContract={Boolean(graphContractId)}
          highlights={graphHighlights}
        />
      </section>
    </div>
  );
}
