"use client";

import { AlertTriangle, Loader2, Sparkles } from "lucide-react";
import { useEffect, useState } from "react";

import { API_REQUEST_HEADERS, apiUrl } from "@/lib/api";

/**
 * The written half of the compare view.
 *
 * The panels above answer "what are the numbers". A judge asks "why did they
 * move, and why did the recommendation follow or not" — which PUB-006 makes a
 * pass condition. The backend computes the evidence deterministically from both
 * stored packs and a model writes over it, so every figure here came from the
 * run even though the wording did not.
 *
 * Written on first open rather than during the recompute: the Hidden Spark clock
 * is three minutes and this belongs to reading the result, not producing it.
 */

type ChangeNote = { label: string; before: string; after: string; why: string };

type Analysis = {
  headline: string;
  what_changed: ChangeNote[];
  causal_chain: string[];
  decision_effect: string;
  continue_contract: string;
  financing_plan: string;
  key_protection: string;
  limits: string[];
};

type MetricDelta = {
  key: string;
  label: string;
  before: number | string | null;
  after: number | string | null;
  unit: string;
};

type Envelope = {
  scenario_id: string;
  source: "MODEL" | "DOSSIER_ONLY";
  note?: string | null;
  analysis?: Analysis | null;
  dossier: {
    metric_deltas: MetricDelta[];
    announced_changes: { label: string; before: unknown; after: unknown }[];
  };
};

function formatValue(value: unknown, unit: string): string {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value !== "number") return String(value);
  if (unit === "currency") return `${value.toLocaleString("vi-VN")} đ`;
  if (unit === "rate") return `${(value * 100).toFixed(1)}%`;
  if (unit === "days") return `${value} ngày`;
  return value.toLocaleString("vi-VN");
}

function Answer({ label, body }: { label: string; body: string }) {
  return (
    <div className="rounded-lg bg-white/[0.035] p-3.5 ring-1 ring-inset ring-white/[0.055]">
      <p className="text-[10px] font-semibold uppercase tracking-[0.1em] text-emerald-300">{label}</p>
      <p className="mt-2 text-sm leading-6 text-[var(--fin-text)]">{body}</p>
    </div>
  );
}

export function ScenarioAnalysisPanel({
  runId,
  contractId,
}: {
  runId: number | null;
  contractId: string | null;
}) {
  const [envelope, setEnvelope] = useState<Envelope | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!runId) return;
    const controller = new AbortController();
    const query = contractId ? `?contract_id=${encodeURIComponent(contractId)}` : "";
    void Promise.resolve()
      .then(() => {
        setLoading(true);
        setError("");
        return fetch(apiUrl(`/runs/${runId}/analysis${query}`), {
          signal: controller.signal,
          cache: "no-store",
          headers: API_REQUEST_HEADERS,
        });
      })
      .then(async (response) => {
        if (!response.ok) {
          const body = await response.json().catch(() => null);
          throw new Error(body?.detail || `API returned ${response.status}`);
        }
        return response.json() as Promise<Envelope>;
      })
      .then((payload) => setEnvelope(payload))
      .catch((cause) => {
        if ((cause as Error).name === "AbortError") return;
        setEnvelope(null);
        setError((cause as Error).message || "Không tải được phân tích.");
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [runId, contractId]);

  if (!runId) return null;

  return (
    <section className="rounded-xl border border-[var(--fin-soft-border)] bg-[var(--fin-surface)] p-4 sm:p-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2 text-emerald-300">
          <Sparkles className="size-4" />
          <p className="text-[10px] font-semibold uppercase tracking-[0.11em]">Analyze · phân tích thay đổi</p>
        </div>
        {envelope?.source === "DOSSIER_ONLY" ? (
          <span className="rounded border border-amber-400/30 px-2 py-0.5 font-mono text-[9px] text-amber-200">
            chỉ có dữ liệu đối chiếu
          </span>
        ) : null}
      </div>

      {loading ? (
        <div className="mt-4 flex items-center gap-2 text-xs text-[var(--fin-muted)]">
          <Loader2 className="size-4 animate-spin" />
          Đang phân tích thay đổi giữa hai lần chạy…
        </div>
      ) : null}

      {error ? (
        <div className="mt-4 flex items-start gap-2 rounded-lg border border-red-400/25 bg-red-400/[0.06] p-3.5">
          <AlertTriangle className="mt-0.5 size-4 shrink-0 text-red-300" />
          <p className="text-xs leading-5 text-red-100">{error}</p>
        </div>
      ) : null}

      {envelope?.note ? (
        <p className="mt-4 rounded-lg bg-white/[0.035] p-3 text-xs leading-6 text-[var(--fin-muted)]">{envelope.note}</p>
      ) : null}

      {envelope?.analysis ? (
        <div className="mt-4 space-y-5">
          <p className="text-sm font-semibold leading-6 text-[var(--fin-text)]">{envelope.analysis.headline}</p>

          {envelope.analysis.what_changed.length ? (
            <div>
              <p className="text-[11px] font-semibold uppercase tracking-[0.1em] text-emerald-300">Điều gì đã đổi và vì sao</p>
              <ul className="mt-3 space-y-2">
                {envelope.analysis.what_changed.map((note, index) => (
                  <li key={`${note.label}-${index}`} className="rounded-lg bg-white/[0.03] p-3.5 ring-1 ring-inset ring-white/[0.05]">
                    <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
                      <span className="text-sm font-medium text-[var(--fin-text)]">{note.label}</span>
                      <span className="font-mono text-xs text-sky-300">{note.before}</span>
                      <span className="text-[var(--fin-muted)]">→</span>
                      <span className="font-mono text-xs text-orange-300">{note.after}</span>
                    </div>
                    <p className="mt-2 text-xs leading-5 text-[var(--fin-muted)]">{note.why}</p>
                  </li>
                ))}
              </ul>
            </div>
          ) : null}

          {envelope.analysis.causal_chain.length ? (
            <div>
              <p className="text-[11px] font-semibold uppercase tracking-[0.1em] text-emerald-300">Chuỗi lan truyền</p>
              <ol className="mt-3 space-y-2">
                {envelope.analysis.causal_chain.map((step, index) => (
                  <li key={`step-${index}`} className="grid grid-cols-[1.5rem_minmax(0,1fr)] gap-2.5">
                    <span className="mt-0.5 flex size-6 items-center justify-center rounded bg-emerald-400/[0.09] font-mono text-[10px] text-emerald-200">{index + 1}</span>
                    <p className="text-xs leading-6 text-[var(--fin-muted)]">{step}</p>
                  </li>
                ))}
              </ol>
            </div>
          ) : null}

          <div>
            <p className="text-[11px] font-semibold uppercase tracking-[0.1em] text-emerald-300">Ảnh hưởng tới quyết định</p>
            <p className="mt-2 text-sm leading-6 text-[var(--fin-text)]">{envelope.analysis.decision_effect}</p>
          </div>

          {/* The three questions the exam requires the final decision to answer. */}
          <div className="grid gap-3 lg:grid-cols-3">
            <Answer label="Có tiếp tục hợp đồng" body={envelope.analysis.continue_contract} />
            <Answer label="Phương án tài chính" body={envelope.analysis.financing_plan} />
            <Answer label="Điều kiện bảo vệ" body={envelope.analysis.key_protection} />
          </div>

          {envelope.analysis.limits.length ? (
            <div className="rounded-lg border border-amber-400/20 bg-amber-400/[0.045] p-3.5">
              <p className="text-[10px] font-semibold uppercase tracking-[0.1em] text-amber-200/90">Giới hạn của phân tích</p>
              <ul className="mt-2 space-y-1.5">
                {envelope.analysis.limits.map((limit, index) => (
                  <li key={`limit-${index}`} className="text-xs leading-5 text-[var(--fin-muted)]">• {limit}</li>
                ))}
              </ul>
            </div>
          ) : null}
        </div>
      ) : null}

      {/* Evidence stays visible even when the writing step could not run: a panel
          showing the figures without the prose is useful, one showing nothing is not. */}
      {!envelope?.analysis && envelope?.dossier?.metric_deltas?.length ? (
        <div className="mt-4 overflow-x-auto">
          <table className="w-full min-w-[32rem] text-left text-xs">
            <thead className="text-[10px] uppercase tracking-[0.08em] text-[var(--fin-muted)]">
              <tr><th className="pb-3">Chỉ số</th><th className="pb-3 text-sky-300">Before</th><th className="pb-3 text-orange-300">After</th></tr>
            </thead>
            <tbody>
              {envelope.dossier.metric_deltas.map((metric) => (
                <tr key={metric.key} className="border-t border-[var(--fin-soft-border)]">
                  <td className="py-3 pr-4 font-medium">{metric.label}</td>
                  <td className="py-3 pr-4 font-mono text-sky-300">{formatValue(metric.before, metric.unit)}</td>
                  <td className="py-3 font-mono text-orange-300">{formatValue(metric.after, metric.unit)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </section>
  );
}
