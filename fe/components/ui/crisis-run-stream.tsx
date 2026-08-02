"use client";

import {
  ArrowUpRight,
  CheckCircle2,
  CircleAlert,
  LoaderCircle,
  Radio,
} from "lucide-react";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";

import { API_REQUEST_HEADERS, apiUrl } from "@/lib/api";
import { FinanceRecomputeLog } from "@/components/ui/finance-recompute-log";

export type CrisisEvent = {
  run_id?: string;
  seq?: number;
  ts?: string;
  type?: string;
  stage?: string;
  component?: string;
  status?: string;
  task?: string;
  message?: string;
  scenario_id?: string;
  baseline_session_id?: number | null;
  /** Relayed Risk/Decision/Validator agent event from the scenario run. */
  event?: Record<string, unknown>;
  details?: Record<string, unknown>;
};

type LiveStep = {
  key: string;
  stage: string;
  component: string;
  receivedAt: number;
};

export const CRISIS_STAGE_LABELS: Record<string, string> = {
  LOAD_CONTEXT: "Nạp context baseline",
  APPLY_FINANCE_CONDITIONS: "Áp điều kiện tài trợ",
  VERIFY_BASELINE: "Xác minh baseline snapshot",
  BUILD_GRAPH: "Dựng calculation graph",
  QUERY_GRAPH_IMPACT: "Truy vấn phạm vi ảnh hưởng",
  MERGE_GRAPH_IMPACTS: "Gộp phạm vi ảnh hưởng",
  RECALCULATE_FINANCE: "Tính lại Finance",
  VERIFY_CALCULATOR_COVERAGE: "Đối chiếu calculator đã chạy",
  BUILD_FINANCE_PACK: "Dựng Finance Pack cho scenario",
  PERSIST_SCENARIO: "Ghi scenario vào context",
};

/** The recompute stage after which the Finance side of the run is complete. */
export const CRISIS_FINANCE_LAST_STAGE = "PERSIST_SCENARIO";

/** Read one SSE body, invoking `onEvent` per `data:` block. */
async function readEventStream(
  body: ReadableStream<Uint8Array>,
  signal: AbortSignal,
  onEvent: (event: CrisisEvent) => void,
): Promise<void> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (!signal.aborted) {
    const { done, value } = await reader.read();
    if (done) break;

    buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, "\n");
    let boundary = buffer.indexOf("\n\n");
    while (boundary >= 0) {
      const block = buffer.slice(0, boundary);
      buffer = buffer.slice(boundary + 2);
      boundary = buffer.indexOf("\n\n");

      const data = block
        .split("\n")
        .filter((line) => line.startsWith("data:"))
        .map((line) => line.slice(5).trimStart())
        .join("\n");
      if (!data) continue;
      try {
        onEvent(JSON.parse(data) as CrisisEvent);
      } catch {
        // A malformed block must not tear down a run that is still going.
      }
    }
  }
}

export function CrisisRunStream({
  draftId,
  /** Used to deep-link the finished run into the compare dashboard. */
  contractId,
  /** Receives the Risk/Decision/Validator events the scenario's agents emit. */
  onPipelineEvent,
  /** Receives the deterministic engine's own lifecycle events (start, stages, end). */
  onCrisisEvent,
  /** Receives the calculators the finished run reports, for the Finance tool count. */
  onCalculatorsRun,
}: {
  draftId: string;
  contractId?: string | null;
  onPipelineEvent?: (event: Record<string, unknown>) => void;
  onCrisisEvent?: (event: CrisisEvent) => void;
  onCalculatorsRun?: (calculators: string[]) => void;
}) {
  const [steps, setSteps] = useState<LiveStep[]>([]);
  const [scenarioId, setScenarioId] = useState<string | null>(null);
  const [baselineSessionId, setBaselineSessionId] = useState<number | null>(null);
  const [failure, setFailure] = useState("");
  const [connected, setConnected] = useState(false);
  const startedAtRef = useRef<number>(0);
  // Held in a ref so a new callback identity never reopens the stream.
  const onPipelineEventRef = useRef(onPipelineEvent);
  const onCrisisEventRef = useRef(onCrisisEvent);
  useEffect(() => {
    onPipelineEventRef.current = onPipelineEvent;
    onCrisisEventRef.current = onCrisisEvent;
  }, [onPipelineEvent, onCrisisEvent]);

  // Reset during render when pointed at a different run.
  const [watchedDraftId, setWatchedDraftId] = useState(draftId);
  if (watchedDraftId !== draftId) {
    setWatchedDraftId(draftId);
    setSteps([]);
    setScenarioId(null);
    setBaselineSessionId(null);
    setFailure("");
    setConnected(false);
  }

  useEffect(() => {
    const controller = new AbortController();
    startedAtRef.current = performance.now();

    const run = async () => {
      try {
        const response = await fetch(
          apiUrl(`/planner/drafts/${encodeURIComponent(draftId)}/events`),
          {
            signal: controller.signal,
            headers: { Accept: "text/event-stream", ...API_REQUEST_HEADERS },
          },
        );
        if (!response.ok || !response.body) {
          throw new Error(`Không mở được luồng sự kiện (HTTP ${response.status}).`);
        }
        setConnected(true);
        await readEventStream(response.body, controller.signal, (event) => {
          if (event.type === "pipeline_event" && event.event) {
            onPipelineEventRef.current?.(event.event);
            return;
          }
          // The Finance card upstream is driven off these: the deterministic
          // engine stands in for the Finance Agent on a crisis run.
          if (event.type !== "heartbeat") onCrisisEventRef.current?.(event);
          if (event.type === "crisis_step" && event.stage) {
            setSteps((current) => [
              ...current,
              {
                key: `${event.seq ?? current.length}-${event.stage}`,
                stage: String(event.stage),
                component: String(event.component || ""),
                receivedAt: performance.now() - startedAtRef.current,
              },
            ]);
            return;
          }
          if (event.type === "crisis_finished") {
            setScenarioId(event.scenario_id || null);
            if (typeof event.baseline_session_id === "number") {
              setBaselineSessionId(event.baseline_session_id);
            }
            setConnected(false);
            return;
          }
          if (event.type === "crisis_error") {
            setFailure(event.message || "Scenario dừng trước khi hoàn tất.");
            setConnected(false);
          }
        });
      } catch (error) {
        if (controller.signal.aborted) return;
        setFailure(
          error instanceof Error
            ? error.message
            : "Kết nối luồng sự kiện bị gián đoạn.",
        );
      } finally {
        if (!controller.signal.aborted) setConnected(false);
      }
    };

    void run();
    return () => controller.abort();
  }, [draftId]);

  if (failure) {
    return (
      <div className="flex items-start gap-2 rounded-2xl border border-rose-400/25 bg-rose-400/[0.07] px-5 py-4 text-sm text-rose-200">
        <CircleAlert className="mt-0.5 size-4 shrink-0" />
        <div>
          <p className="font-medium">Scenario không hoàn tất</p>
          <p className="mt-1 text-rose-300/80">{failure}</p>
        </div>
      </div>
    );
  }

  // Once the run ends, the stored envelope carries the savings the live
  // stream cannot know, so hand over to the full panel. It must not re-animate
  // what was just watched happening.
  if (scenarioId) {
    return (
      <div className="space-y-3">
        {baselineSessionId !== null && (
          <Link
            href={{
              pathname: "/dashboard",
              query: {
                run: baselineSessionId,
                scenario: scenarioId,
                view: "compare",
                ...(contractId ? { contract: contractId } : {}),
              },
            }}
            className="inline-flex min-h-10 w-full items-center justify-center gap-2 rounded-xl border border-emerald-400/25 bg-emerald-400/10 px-4 text-xs font-semibold text-emerald-300 transition hover:bg-emerald-400/15 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-300/60"
          >
            Mở dashboard so sánh
            <ArrowUpRight className="size-3.5" aria-hidden="true" />
          </Link>
        )}
        <FinanceRecomputeLog
          scenarioId={scenarioId}
          autoReplay={false}
          onCalculatorsRun={onCalculatorsRun}
        />
      </div>
    );
  }

  return (
    <section className="overflow-hidden rounded-2xl border border-[var(--fin-soft-border)] bg-[var(--fin-surface)]">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--fin-soft-border)] px-5 py-4">
        <h3 className="flex items-center gap-2 text-base font-semibold">
          <Radio
            className={`size-4 shrink-0 ${connected ? "animate-pulse text-emerald-500" : "text-[var(--fin-muted)]"}`}
          />
          Đang chạy scenario
        </h3>
        <span className="font-mono text-[11px] tabular-nums text-[var(--fin-muted)]">
          {steps.length} bước
        </span>
      </div>

      <ol className="space-y-1.5 p-5">
        {steps.map((step) => (
          <li
            key={step.key}
            className="flex items-start gap-3 rounded-lg border border-[var(--fin-soft-border)] bg-[var(--fin-surface-raised)] px-3 py-2.5"
          >
            <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-emerald-500" />
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-baseline justify-between gap-x-3">
                <p className="text-sm font-medium">
                  {CRISIS_STAGE_LABELS[step.stage] ?? step.stage}
                </p>
                <span className="shrink-0 font-mono text-[10px] tabular-nums text-[var(--fin-muted)]">
                  +{(step.receivedAt / 1000).toFixed(2)}s
                </span>
              </div>
              {step.component && (
                <code className="mt-1 block break-all font-mono text-[10px] leading-4 text-emerald-400/80">
                  {step.component}
                </code>
              )}
            </div>
          </li>
        ))}

        <li className="flex items-center gap-3 rounded-lg border border-dashed border-emerald-400/30 bg-emerald-400/[0.04] px-3 py-2.5">
          <LoaderCircle className="size-4 shrink-0 animate-spin text-emerald-500" />
          <span className="text-sm text-[var(--fin-muted)]">
            {steps.length === 0
              ? "Planner đang gọi tool tạo scenario..."
              : "Đang tiếp tục..."}
          </span>
        </li>
      </ol>
    </section>
  );
}
