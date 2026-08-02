"use client";

import { useEffect, useState } from "react";

import { API_REQUEST_HEADERS, apiUrl } from "@/lib/api";

type BankProduct = {
  bank_product_id?: string;
  bank?: string;
  product_name?: string;
  annual_rate_or_fee?: number;
  collateral_ratio?: number;
  minimum_amount?: number;
};

/** Bank products available as funding, ranked by annual rate or fee. */
export function FundingSourcesChart({ selectedProductId }: { selectedProductId?: string | null }) {
  const [rows, setRows] = useState<BankProduct[]>([]);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const controller = new AbortController();
    fetch(apiUrl("/data-catalog/tables/bank_product"), {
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
        setError(caught instanceof Error ? caught.message : "Không tải được danh mục sản phẩm.");
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, []);

  const peak = Math.max(...rows.map((row) => row.annual_rate_or_fee ?? 0), 0.0001);

  return (
    <section className="rounded-xl border border-[var(--fin-soft-border)] bg-[var(--fin-surface)] p-4 sm:p-5">
      <div className="flex items-baseline justify-between gap-3">
        <h3 className="text-sm font-semibold text-[var(--fin-text)]">Nguồn vốn khả dụng</h3>
        <span className="font-mono text-[10px] text-[var(--fin-muted)]">public.bank_product</span>
      </div>
      <p className="mt-1 text-[11px] text-[var(--fin-muted)]">Lãi suất hoặc phí năm của từng sản phẩm ngân hàng.</p>

      {loading ? (
        <p className="mt-4 text-xs text-[var(--fin-muted)]">Đang tải...</p>
      ) : error ? (
        <p className="mt-4 text-xs text-rose-300">{error}</p>
      ) : (
        <ul className="mt-4 space-y-2.5">
          {rows.map((row) => {
            const rate = row.annual_rate_or_fee ?? 0;
            const chosen = selectedProductId && row.bank_product_id === selectedProductId;
            return (
              <li key={row.bank_product_id}>
                <div className="flex items-baseline justify-between gap-3 text-[11px]">
                  <span className={`min-w-0 truncate ${chosen ? "font-semibold text-emerald-300" : "text-[var(--fin-text)]"}`}>
                    {chosen ? "★ " : ""}{row.bank} · {row.product_name}
                  </span>
                  <span className="shrink-0 font-mono tabular-nums text-[var(--fin-muted)]">
                    {(rate * 100).toFixed(2)}%
                  </span>
                </div>
                <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-white/[0.06]">
                  <div className={`h-full rounded-full ${chosen ? "bg-emerald-400" : "bg-sky-400/70"}`} style={{ width: `${(rate / peak) * 100}%` }} />
                </div>
              </li>
            );
          })}
          {rows.length === 0 ? <li className="text-xs text-[var(--fin-muted)]">Không có sản phẩm nào.</li> : null}
        </ul>
      )}
    </section>
  );
}
