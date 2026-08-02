"use client";

import { useEffect, useState } from "react";

import { API_REQUEST_HEADERS, apiUrl } from "@/lib/api";

type CreditCase = {
  credit_case_id?: string;
  request_type?: string;
  requested_amount?: number;
  tenor?: string;
  eligibility_score?: number;
  precheck_note?: string;
};

function money(value: number | undefined): string {
  if (typeof value !== "number") return "—";
  return value >= 1_000_000_000
    ? `${(value / 1_000_000_000).toLocaleString("vi-VN", { maximumFractionDigits: 2 })} tỷ ₫`
    : `${Math.round(value / 1_000_000).toLocaleString("vi-VN")} triệu ₫`;
}

/** Live credit_profile rows; 0.7 is the same threshold the bank gate applies. */
export function CreditCasesTable() {
  const [rows, setRows] = useState<CreditCase[]>([]);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const controller = new AbortController();
    fetch(apiUrl("/data-catalog/tables/credit_profile"), {
      signal: controller.signal,
      headers: { Accept: "application/json", ...API_REQUEST_HEADERS },
    })
      .then(async (response) => {
        const payload = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(payload?.detail || `HTTP ${response.status}`);
        setRows(Array.isArray(payload.rows) ? payload.rows : []);
      })
      .catch((caught) => {
        if (caught instanceof DOMException && caught.name === "AbortError") return;
        setError(caught instanceof Error ? caught.message : "Không tải được hồ sơ tín dụng.");
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, []);

  return (
    <section className="rounded-xl border border-[var(--fin-soft-border)] bg-[var(--fin-surface)] p-4 sm:p-5">
      <div className="flex items-baseline justify-between gap-3">
        <h3 className="text-sm font-semibold text-[var(--fin-text)]">Hồ sơ tín dụng</h3>
        <span className="font-mono text-[10px] text-[var(--fin-muted)]">public.credit_profile</span>
      </div>
      {loading ? (
        <p className="mt-4 text-xs text-[var(--fin-muted)]">Đang tải...</p>
      ) : error ? (
        <p className="mt-4 text-xs text-rose-300">{error}</p>
      ) : (
        <div className="mt-4 overflow-x-auto">
          <table className="w-full min-w-[38rem] text-left text-[11px]">
            <thead className="text-[10px] uppercase tracking-[0.08em] text-[var(--fin-muted)]">
              <tr>
                <th scope="col" className="pb-2">Mã hồ sơ</th>
                <th scope="col" className="pb-2">Loại đề nghị</th>
                <th scope="col" className="pb-2 text-right">Số tiền</th>
                <th scope="col" className="pb-2">Kỳ hạn</th>
                <th scope="col" className="pb-2 text-right">Điểm</th>
                <th scope="col" className="pb-2">Ghi chú</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => {
                const score = row.eligibility_score;
                return (
                  <tr key={row.credit_case_id} className="border-t border-[var(--fin-soft-border)]">
                    <td className="py-2 font-mono text-emerald-300">{row.credit_case_id}</td>
                    <td className="py-2 text-[var(--fin-text)]">{row.request_type ?? "—"}</td>
                    <td className="py-2 text-right font-mono tabular-nums text-[var(--fin-text)]">{money(row.requested_amount)}</td>
                    <td className="py-2 text-[var(--fin-muted)]">{row.tenor ?? "—"}</td>
                    <td className={`py-2 text-right font-mono font-semibold tabular-nums ${typeof score === "number" && score >= 0.7 ? "text-emerald-300" : "text-rose-300"}`}>
                      {typeof score === "number" ? score.toFixed(2) : "—"}
                    </td>
                    <td className="max-w-[16rem] truncate py-2 text-[var(--fin-muted)]" title={row.precheck_note}>{row.precheck_note ?? "—"}</td>
                  </tr>
                );
              })}
              {rows.length === 0 ? <tr><td colSpan={6} className="py-4 text-center text-[var(--fin-muted)]">Không có hồ sơ.</td></tr> : null}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
