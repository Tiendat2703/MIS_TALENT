"use client";

import dynamic from "next/dynamic";
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";
import {
  AlertTriangle,
  ChevronDown,
  Crosshair,
  Focus,
  RefreshCw,
  Search,
  Sigma,
  X,
  Zap,
} from "lucide-react";

import {
  impactDepthLabel,
  impactDepths as computeImpactDepths,
  impactFlowLinkIds as computeImpactFlowLinkIds,
  impactRingColor,
} from "@/lib/graph-impact";
import type { GraphCanvasHandle } from "./graph-canvas";
import {
  formulaDefinition,
  graphNodeCaption,
  HIGHLIGHT_COLOR,
  highlightsByNodeId,
  RISK_STATUS_META,
  riskRuleStatus,
  structuredNodeValue,
} from "@/lib/graph-presentation";
import type {
  CalculationGraphLink,
  CalculationGraphNode,
  CalculationGraphResponse,
  CalculationNodeType,
  CalculationRelationType,
  GraphHighlight,
  GraphViewPreset,
} from "@/lib/graph-types";

const GraphCanvas = dynamic(() => import("./graph-canvas"), {
  ssr: false,
  loading: () => (
    <div className="absolute inset-0 animate-pulse bg-[linear-gradient(115deg,transparent_25%,rgba(52,211,153,.05)_45%,transparent_65%)] bg-[length:220%_100%]" />
  ),
});

const GRAPH_FIT_PADDING = 150;

type Theme = "light" | "dark";
type Selection =
  | { kind: "node"; item: CalculationGraphNode }
  | { kind: "link"; item: CalculationGraphLink }
  | null;

const NODE_META: Record<
  CalculationNodeType,
  { label: string; color: string; shapeClass: string }
> = {
  CONTRACT: {
    label: "Hợp đồng",
    color: "#f59e0b",
    shapeClass: "rounded-[4px]",
  },
  INPUT: {
    label: "Thông tin TeamPack",
    color: "#34d399",
    shapeClass: "rounded-[3px]",
  },
  METRIC: {
    label: "Đầu vào / TeamPack",
    color: "#34d399",
    shapeClass: "rounded-full",
  },
  EVIDENCE: {
    label: "Lý do áp dụng",
    color: "#94a3b8",
    shapeClass: "rounded-[3px]",
  },
  RISK_RULE: {
    label: "Quy tắc rủi ro",
    color: "#fb7185",
    shapeClass: "rotate-45 rounded-[2px]",
  },
  BANK_PRODUCT: {
    label: "Sản phẩm được chọn",
    color: "#f472b6",
    shapeClass: "rounded-[3px]",
  },
  DECISION: {
    label: "Quyết định",
    color: "#34d399",
    shapeClass: "rounded-[6px]",
  },
  PORTFOLIO: {
    label: "Danh mục",
    color: "#a78bfa",
    shapeClass: "rounded-full ring-2 ring-inset ring-white/55",
  },
};

const RELATION_META: Record<
  CalculationRelationType,
  { label: string; color: string }
> = {
  BELONGS_TO: { label: "Thuộc danh mục", color: "#a78bfa" },
  HAS_INPUT: { label: "Có input", color: "#34d399" },
  HAS_METRIC: { label: "Có chỉ số", color: "#64748b" },
  INPUT_TO: { label: "Đầu vào tính", color: "#f472b6" },
  EVALUATED_BY: { label: "Được đánh giá bởi", color: "#f59e0b" },
  EXPLAINS: { label: "Giải thích", color: "#94a3b8" },
  MATCHES_PRODUCT: { label: "Khớp sản phẩm", color: "#f472b6" },
  INFORMS: { label: "Cung cấp cho", color: "#34d399" },
  HAS_DECISION: { label: "Có quyết định", color: "#22c55e" },
};

const PRESET_RELATIONS: Record<
  GraphViewPreset,
  Set<CalculationRelationType>
> = {
  all: new Set([
    "BELONGS_TO",
    "HAS_INPUT",
    "HAS_METRIC",
    "INPUT_TO",
    "EVALUATED_BY",
    "EXPLAINS",
    "MATCHES_PRODUCT",
    "INFORMS",
    "HAS_DECISION",
  ]),
  decision: new Set([
    "EVALUATED_BY",
    "EXPLAINS",
    "HAS_INPUT",
    "MATCHES_PRODUCT",
    "INFORMS",
    "HAS_DECISION",
  ]),
  formula: new Set(["INPUT_TO"]),
};

const PRESET_LABELS: Record<GraphViewPreset, string> = {
  all: "Toàn bộ",
  decision: "Ra quyết định",
  formula: "Công thức",
};

const ALL_NODE_TYPES: CalculationNodeType[] = [
  "CONTRACT",
  "INPUT",
  "METRIC",
  "EVIDENCE",
  "RISK_RULE",
  "BANK_PRODUCT",
  "DECISION",
];

const PROPERTY_LABELS: Record<string, string> = {
  status: "Trạng thái",
  severity: "Mức độ",
  observed_value: "Giá trị quan sát",
  observed_metrics: "Chỉ số quan sát",
  comparison_operator: "Phép so sánh",
  comparison_value: "Ngưỡng",
  message: "Kết luận từ log",
  reason: "Lý do",
  required_action: "Hành động yêu cầu",
  missing_fields: "Trường còn thiếu",
  evidence_sources: "Nguồn bằng chứng",
  evidence_paths: "Đường dẫn bằng chứng",
  evidence_scope: "Phạm vi bằng chứng",
  evidence_record_ids: "Bản ghi bằng chứng",
  invoice_count: "Số invoice",
  issued_invoice_count: "Invoice đã phát hành",
  not_issued_invoice_count: "Invoice chưa phát hành",
  paid_invoice_total: "Invoice đã thu",
  overdue_invoice_total: "Invoice quá hạn",
  open_current_invoice_total: "Invoice còn mở",
  not_issued_invoice_total: "Giá trị chưa phát hành",
  invoice_ids: "Invoice thuộc hợp đồng",
  order_ids: "Order dùng để xác định phạm vi",
  scope_derivation: "Cách xác định phạm vi",
  requested_amount_status: "Trạng thái nhu cầu vốn",
  requested_amount_source: "Nguồn nhu cầu vốn",
  requested_amount_formula: "Công thức nhu cầu vốn",
  requested_amount: "Nhu cầu vốn từ hợp đồng",
  contract_status: "Trạng thái hợp đồng",
  contract_lifecycle: "Vòng đời hợp đồng",
  assessment_type: "Loại đánh giá",
  product_id: "Mã sản phẩm",
  product_name: "Tên sản phẩm",
  funding_need_type: "Loại nhu cầu vốn",
  bank_precheck_status: "Trạng thái pre-check",
  type: "Loại funding",
  source: "Nguồn xác định",
};

const MONEY_PROPERTY_KEYS = new Set([
  "paid_invoice_total",
  "overdue_invoice_total",
  "open_current_invoice_total",
  "not_issued_invoice_total",
  "requested_amount",
]);

function propertyUnit(key: string): string | null {
  if (MONEY_PROPERTY_KEYS.has(key)) return "VND";
  if (key.endsWith("_percentage")) return "RATIO";
  return null;
}

function subscribeToTheme(onStoreChange: () => void) {
  const observer = new MutationObserver(onStoreChange);
  observer.observe(document.documentElement, {
    attributes: true,
    attributeFilter: ["class"],
  });
  return () => observer.disconnect();
}

function getThemeSnapshot(): Theme {
  return document.documentElement.classList.contains("light")
    ? "light"
    : "dark";
}

function endpointId(
  endpoint: string | CalculationGraphNode | undefined,
): string {
  if (typeof endpoint === "string") return endpoint;
  return endpoint?.id || "";
}

function formatValue(value: unknown, unit?: string | null): string {
  if (value === null || value === undefined || value === "") return "Không có";
  const numeric =
    typeof value === "number"
      ? value
      : typeof value === "string" && value.trim() !== ""
        ? Number(value)
        : Number.NaN;
  if (Number.isFinite(numeric)) {
    if (unit === "RATIO") {
      return new Intl.NumberFormat("vi-VN", {
        style: "percent",
        maximumFractionDigits: 2,
      }).format(numeric);
    }
    if (unit === "VND") {
      return new Intl.NumberFormat("vi-VN", {
        style: "currency",
        currency: "VND",
        maximumFractionDigits: 0,
      }).format(numeric);
    }
    const formatted = new Intl.NumberFormat("vi-VN", {
      maximumFractionDigits: 3,
    }).format(numeric);
    if (unit === "DAYS") return `${formatted} ngày`;
    return unit ? `${formatted} ${unit}` : formatted;
  }
  if (typeof value === "boolean") return value ? "Có" : "Không";
  if (typeof value === "string") return unit ? `${value} ${unit}` : value;
  return JSON.stringify(value, null, 2);
}

async function fetchGraphData(
  contractId?: string | null,
  signal?: AbortSignal,
  graphId?: string | null,
): Promise<CalculationGraphResponse> {
  const params = new URLSearchParams();
  if (contractId) params.set("contractId", contractId);
  if (graphId) params.set("graphId", graphId);
  const response = await fetch(
    `/api/graph${params.size ? `?${params.toString()}` : ""}`,
    {
    cache: "no-store",
    signal,
    },
  );
  const payload = (await response.json()) as
    | CalculationGraphResponse
    | { error?: string };
  if (!response.ok || !("graph" in payload)) {
    throw new Error(
      "error" in payload && payload.error
        ? payload.error
        : "Không thể tải graph.",
    );
  }
  return payload;
}

function graphErrorMessage(caught: unknown): string {
  return caught instanceof Error ? caught.message : "Không thể tải graph.";
}

function useContainerSize() {
  const ref = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({ width: 900, height: 650 });

  const measure = useCallback((rect: { width: number; height: number }) => {
    const width = Math.max(320, Math.floor(rect.width));
    const height = Math.max(500, Math.floor(rect.height));
    setSize((current) =>
      current.width === width && current.height === height
        ? current
        : { width, height },
    );
  }, []);

  useEffect(() => {
    const element = ref.current;
    if (!element) return;
    const observer = new ResizeObserver(([entry]) => measure(entry.contentRect));
    observer.observe(element);
    return () => observer.disconnect();
  }, [measure]);

  /**
   * Read the box now instead of waiting to be told.
   *
   * Opening or closing the detail sidebar changes the grid from two columns to
   * one. The canvas is already painted at the old width by the time the observer
   * reports, so the drawing stays boxed into the left half with dead space and
   * clipped labels beside it. Callers hand us the reason the box moved.
   */
  const remeasure = useCallback(() => {
    const element = ref.current;
    if (element) measure(element.getBoundingClientRect());
  }, [measure]);

  return { ref, size, remeasure };
}

function LoadingState() {
  return (
    <div className="grid min-h-[650px] animate-pulse">
      <div className="relative overflow-hidden bg-[var(--fin-surface)]">
        <div className="absolute inset-0 bg-[linear-gradient(115deg,transparent_25%,rgba(52,211,153,.055)_45%,transparent_65%)] bg-[length:220%_100%]" />
        <div className="absolute left-8 top-8 h-9 w-56 rounded-lg bg-white/[0.06]" />
        <div className="absolute inset-x-12 bottom-10 h-10 rounded-lg bg-white/[0.04]" />
      </div>
      <div className="border-l border-[var(--fin-soft-border)] p-6">
        <div className="h-4 w-24 rounded bg-white/[0.07]" />
        <div className="mt-6 h-8 w-56 rounded bg-white/[0.07]" />
        <div className="mt-8 space-y-3">
          <div className="h-14 rounded-lg bg-white/[0.05]" />
          <div className="h-14 rounded-lg bg-white/[0.05]" />
          <div className="h-24 rounded-lg bg-white/[0.05]" />
        </div>
      </div>
    </div>
  );
}

function ErrorState({
  message,
  onRetry,
}: {
  message: string;
  onRetry: () => void;
}) {
  return (
    <div className="flex min-h-[560px] items-center justify-center px-6 py-16">
      <div className="max-w-md text-center">
        <span className="mx-auto flex size-12 items-center justify-center rounded-xl border border-rose-400/25 bg-rose-400/10 text-rose-300">
          <AlertTriangle className="size-5" aria-hidden="true" />
        </span>
        <h2 className="mt-5 text-xl font-semibold tracking-tight text-[var(--fin-text)]">
          Chưa tải được calculation graph
        </h2>
        <p className="mt-2 text-sm leading-6 text-[var(--fin-muted)]">
          {message}
        </p>
        <button
          type="button"
          onClick={onRetry}
          className="mt-6 inline-flex items-center gap-2 rounded-lg bg-emerald-400 px-4 py-2.5 text-sm font-semibold text-emerald-950 transition hover:bg-emerald-300 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-300"
        >
          <RefreshCw className="size-4" aria-hidden="true" />
          Thử lại
        </button>
      </div>
    </div>
  );
}

function PropertyRow({
  label,
  value,
  mono = false,
}: {
  label: string;
  value: string;
  mono?: boolean;
}) {
  return (
    <div className="grid gap-1 py-2.5">
      <dt className="text-xs font-medium text-[var(--fin-muted)]">{label}</dt>
      <dd
        className={`break-words text-sm text-[var(--fin-text)] ${
          mono ? "font-mono text-xs leading-5" : ""
        }`}
      >
        {value}
      </dd>
    </div>
  );
}

function HighlightCallout({ highlights }: { highlights: GraphHighlight[] }) {
  return (
    <section className="mt-5 overflow-hidden rounded-xl border border-amber-400/25 bg-amber-400/[0.07]">
      <div className="flex items-center gap-2 border-b border-amber-400/15 px-4 py-3 text-xs font-semibold text-amber-300">
        <Zap className="size-4" aria-hidden="true" />
        Crisis Card sẽ chạm vào node này
      </div>
      <div className="space-y-3 p-4">
        {highlights.map((highlight) => (
          <div key={highlight.id}>
            <div className="flex items-baseline justify-between gap-3">
              <p className="font-mono text-[11px] font-semibold text-amber-200">
                {highlight.title}
              </p>
              {highlight.precision === "scope" && (
                <span className="shrink-0 rounded border border-amber-300/25 px-1.5 py-0.5 text-[10px] font-semibold text-amber-200/80">
                  suy ra từ phạm vi
                </span>
              )}
            </div>
            <p className="mt-1 text-sm font-semibold text-[var(--fin-text)]">
              {highlight.detail}
            </p>
            <p className="mt-1 text-xs leading-5 text-[var(--fin-muted)]">
              {highlight.note}
            </p>
          </div>
        ))}
      </div>
    </section>
  );
}

function NodeDetails({
  node,
  links,
  nodesById,
  highlights,
  onClose,
}: {
  node: CalculationGraphNode;
  links: CalculationGraphLink[];
  nodesById: Map<string, CalculationGraphNode>;
  highlights: GraphHighlight[];
  onClose: () => void;
}) {
  const meta = NODE_META[node.type];
  const value = node.value;
  const structuredValue = structuredNodeValue(node);
  const status = riskRuleStatus(node);
  const statusMeta = status ? RISK_STATUS_META[status] : null;
  const formula = formulaDefinition(node.formulaId);
  const isAggregate = formula?.kind === "aggregate";
  const nodeColor =
    statusMeta?.color ||
    (formula?.kind === "calculation" ? "#f472b6" : meta.color);
  const nodeTypeLabel =
    node.type === "METRIC"
      ? formula?.kind === "calculation"
        ? "Chỉ số tính ra"
        : "Đầu vào / TeamPack"
      : meta.label;
  const formulaInputs = formula
    ? links
        .filter(
          (link) =>
            link.type === "INPUT_TO" &&
            endpointId(link.target) === node.id,
        )
        .map((link) => nodesById.get(endpointId(link.source)))
        .filter((input): input is CalculationGraphNode => Boolean(input))
    : [];

  return (
    <div>
      <div className="flex items-start justify-between gap-4">
        <div>
          <div className="flex items-center gap-2 text-xs font-semibold text-[var(--fin-muted)]">
            <span
              className={`size-3 shrink-0 ${meta.shapeClass}`}
              style={{ backgroundColor: nodeColor }}
              aria-hidden="true"
            />
            {nodeTypeLabel}
          </div>
          <h2 className="mt-3 text-xl font-semibold leading-tight tracking-[-0.025em] text-[var(--fin-text)]">
            {graphNodeCaption(node)}
          </h2>
          {statusMeta && (
            <span
              className="mt-3 inline-flex rounded-md border px-2 py-1 text-[11px] font-semibold"
              style={{
                borderColor: `${statusMeta.color}55`,
                backgroundColor: `${statusMeta.color}18`,
                color: statusMeta.color,
              }}
            >
              {statusMeta.label}
            </span>
          )}
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label="Đóng chi tiết"
          className="flex size-8 shrink-0 items-center justify-center rounded-lg text-[var(--fin-muted)] transition hover:bg-white/[0.06] hover:text-[var(--fin-text)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
        >
          <X className="size-4" aria-hidden="true" />
        </button>
      </div>

      {highlights.length > 0 && <HighlightCallout highlights={highlights} />}

      <dl className="mt-6 divide-y divide-white/[0.07]">
        <PropertyRow label="Phạm vi" value={node.scopeId || "Không có"} />
        {node.contractId && (
          <PropertyRow label="Mã hợp đồng" value={node.contractId} mono />
        )}
        <PropertyRow label="Khóa chỉ số" value={node.canonicalKey} mono />
        <PropertyRow
          label="Nguồn agent"
          value={node.sourceStage || "Không xác định"}
        />
      </dl>

      <div className="mt-6 rounded-xl border border-[var(--fin-soft-border)] bg-white/[0.035] p-4">
        <h3 className="text-xs font-semibold text-[var(--fin-muted)]">
          Giá trị trong baseline
        </h3>
        {structuredValue ? (
          <dl className="mt-2 divide-y divide-white/[0.07]">
            {Object.entries(structuredValue).map(([key, item]) => (
              <PropertyRow
                key={key}
                label={PROPERTY_LABELS[key] || key.replaceAll("_", " ")}
                value={formatValue(item, propertyUnit(key))}
              />
            ))}
          </dl>
        ) : (
          <p className="mt-2 break-words text-sm font-medium leading-6 text-[var(--fin-text)]">
            {formatValue(value, node.unit)}
          </p>
        )}
      </div>

      {formula && (
        <section
          className={`mt-5 overflow-hidden rounded-xl border ${
            isAggregate
              ? "border-emerald-400/20 bg-emerald-400/[0.055]"
              : "border-pink-400/20 bg-pink-400/[0.055]"
          }`}
        >
          <div
            className={`flex items-center gap-2 border-b px-4 py-3 text-xs font-semibold ${
              isAggregate
                ? "border-emerald-400/15 text-emerald-300"
                : "border-pink-400/15 text-pink-300"
            }`}
          >
            <Sigma className="size-4" aria-hidden="true" />
            {isAggregate ? "Đầu vào tổng hợp từ TeamPack" : "Công thức suy ra"}
          </div>
          <div className="p-4">
            <p className="text-sm font-semibold leading-6 text-[var(--fin-text)]">
              {formula.label}
            </p>
            <code
              className={`mt-2 block rounded-lg bg-black/20 px-3 py-2.5 font-mono text-xs leading-5 ${
                isAggregate ? "text-emerald-200" : "text-pink-200"
              }`}
            >
              {formula.expression}
            </code>

            {formulaInputs.length === 0 && (
              <div
                className={`mt-4 rounded-lg border px-3 py-3 ${
                  isAggregate
                    ? "border-amber-300/20 bg-amber-300/[0.06]"
                    : "border-rose-300/20 bg-rose-300/[0.06]"
                }`}
              >
                <p
                  className={`text-xs font-semibold ${
                    isAggregate ? "text-amber-200" : "text-rose-200"
                  }`}
                >
                  Không đủ dữ liệu để tái tính trong graph
                </p>
                <p className="mt-1 text-xs leading-5 text-[var(--fin-muted)]">
                  {isAggregate
                    ? "TeamPack chỉ lưu số tổng do Finance Agent tạo ra, không lưu doanh thu hoặc chi phí của từng Order."
                    : "Công thức này chưa có quan hệ INPUT_TO tới các chỉ số đầu vào."}
                </p>
              </div>
            )}

            <div className="mt-4 space-y-2">
              {formulaInputs.map((input) => (
                <div
                  key={input.id}
                  className="flex items-start justify-between gap-3 rounded-lg bg-white/[0.035] px-3 py-2.5"
                >
                  <span className="text-xs leading-5 text-[var(--fin-muted)]">
                    {input.displayLabel}
                  </span>
                  <span className="shrink-0 font-mono text-xs font-semibold tabular-nums text-[var(--fin-text)]">
                    {formatValue(input.value, input.unit)}
                  </span>
                </div>
              ))}
              <div
                className={`flex items-start justify-between gap-3 border-t px-3 pt-3 ${
                  isAggregate
                    ? "border-emerald-400/20"
                    : "border-pink-400/20"
                }`}
              >
                <span
                  className={`text-xs font-semibold ${
                    isAggregate ? "text-emerald-300" : "text-pink-300"
                  }`}
                >
                  {isAggregate ? "Giá trị trong log" : "Kết quả"}
                </span>
                <span
                  className={`shrink-0 font-mono text-xs font-bold tabular-nums ${
                    isAggregate ? "text-emerald-200" : "text-pink-200"
                  }`}
                >
                  {formatValue(node.value, node.unit)}
                </span>
              </div>
            </div>
          </div>
        </section>
      )}

      {node.sourcePath && (
        <div className="mt-6">
          <p className="text-xs font-semibold text-[var(--fin-muted)]">
            Đường dẫn trong log
          </p>
          <code className="mt-2 block break-all rounded-lg bg-black/20 p-3 font-mono text-[11px] leading-5 text-emerald-300">
            {node.sourcePath}
          </code>
        </div>
      )}
    </div>
  );
}

function LinkDetails({
  link,
  nodesById,
  onClose,
}: {
  link: CalculationGraphLink;
  nodesById: Map<string, CalculationGraphNode>;
  onClose: () => void;
}) {
  const source = nodesById.get(endpointId(link.source));
  const target = nodesById.get(endpointId(link.target));
  const meta = RELATION_META[link.type];
  const formula = formulaDefinition(link.formulaId);

  return (
    <div>
      <div className="flex items-start justify-between gap-4">
        <div>
          <p className="font-mono text-xs font-semibold text-[var(--fin-muted)]">
            {link.type}
          </p>
          <h2 className="mt-3 text-xl font-semibold tracking-tight text-[var(--fin-text)]">
            {meta.label}
          </h2>
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label="Đóng chi tiết"
          className="flex size-8 shrink-0 items-center justify-center rounded-lg text-[var(--fin-muted)] transition hover:bg-white/[0.06] hover:text-[var(--fin-text)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
        >
          <X className="size-4" aria-hidden="true" />
        </button>
      </div>

      <div className="mt-6 grid gap-3">
        <div className="rounded-xl border border-[var(--fin-soft-border)] p-4">
          <p className="text-xs font-medium text-[var(--fin-muted)]">Từ</p>
          <p className="mt-1 text-sm font-semibold text-[var(--fin-text)]">
            {source ? graphNodeCaption(source) : endpointId(link.source)}
          </p>
        </div>
        <div className="flex justify-center" aria-hidden="true">
          <span className="h-6 w-px" style={{ backgroundColor: meta.color }} />
        </div>
        <div className="rounded-xl border border-[var(--fin-soft-border)] p-4">
          <p className="text-xs font-medium text-[var(--fin-muted)]">Đến</p>
          <p className="mt-1 text-sm font-semibold text-[var(--fin-text)]">
            {target ? graphNodeCaption(target) : endpointId(link.target)}
          </p>
        </div>
      </div>

      <dl className="mt-6 divide-y divide-white/[0.07]">
        {formula && (
          <PropertyRow label="Công thức" value={formula.expression} />
        )}
        {link.formulaId && (
          <PropertyRow label="Mã công thức" value={link.formulaId} mono />
        )}
        <PropertyRow
          label="Nguồn agent"
          value={link.sourceStage || "Không xác định"}
        />
      </dl>
    </div>
  );
}

export type GraphExplorerProps = {
  /** Pin the view to one graph; omit to read the most recent graph in Neo4j. */
  graphId?: string | null;
  /** Contract to open on. Ignored if the graph does not contain it. */
  contractId?: string | null;
  /** Hide the contract picker — for embeds that own the contract choice. */
  lockContract?: boolean;
  /** Outside facts to paint onto the nodes they will move. */
  highlights?: GraphHighlight[];
};

export function GraphExplorer({
  graphId = null,
  contractId = null,
  lockContract = false,
  highlights = [],
}: GraphExplorerProps = {}) {
  const [data, setData] = useState<CalculationGraphResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [selectedContractId, setSelectedContractId] = useState<string | null>(
    null,
  );
  const [preset, setPreset] = useState<GraphViewPreset>("all");
  const [search, setSearch] = useState("");
  const [visibleTypes, setVisibleTypes] = useState<Set<CalculationNodeType>>(
    () => new Set(ALL_NODE_TYPES),
  );
  const [selection, setSelection] = useState<Selection>(null);
  const [focusHighlights, setFocusHighlights] = useState(false);
  const graphHandleRef = useRef<GraphCanvasHandle | null>(null);
  const theme = useSyncExternalStore<Theme>(
    subscribeToTheme,
    getThemeSnapshot,
    () => "dark",
  );
  const { ref: containerRef, size, remeasure } = useContainerSize();

  /**
   * Re-measure across the sidebar toggle, then refit.
   *
   * Two frames: the first lets the grid reflow to its new column count, the
   * second reads the settled box. Without the refit the graph keeps the old
   * zoom and sits off-centre in the wider canvas.
   */
  const sidebarOpen = Boolean(selection);
  useEffect(() => {
    let second = 0;
    const first = window.requestAnimationFrame(() => {
      second = window.requestAnimationFrame(() => {
        remeasure();
        graphHandleRef.current?.zoomToFit(400, GRAPH_FIT_PADDING);
      });
    });
    return () => {
      window.cancelAnimationFrame(first);
      window.cancelAnimationFrame(second);
    };
  }, [remeasure, sidebarOpen]);
  const handleCanvasReady = useCallback((handle: GraphCanvasHandle | null) => {
    graphHandleRef.current = handle;
  }, []);

  // When the embedder points at a different graph or contract — e.g. the Crisis
  // Planner swapping the baseline graph for the scenario one — drop the state
  // tied to the old graph during render rather than in the effect below, so the
  // stale selection never paints.
  const requestKey = `${graphId ?? ""}|${contractId ?? ""}`;
  const [loadedRequestKey, setLoadedRequestKey] = useState(requestKey);
  if (loadedRequestKey !== requestKey) {
    setLoadedRequestKey(requestKey);
    setSelection(null);
    setError(null);
    setRefreshing(true);
  }

  useEffect(() => {
    const controller = new AbortController();
    void fetchGraphData(contractId, controller.signal, graphId)
      .then((payload) => {
        setData(payload);
        setSelectedContractId(payload.selectedContractId);
      })
      .catch((caught) => {
        if (caught instanceof DOMException && caught.name === "AbortError") return;
        setError(graphErrorMessage(caught));
      })
      .finally(() => {
        if (controller.signal.aborted) return;
        setLoading(false);
        setRefreshing(false);
      });
    return () => controller.abort();
  }, [contractId, graphId]);

  const nodesById = useMemo(
    () => new Map(data?.nodes.map((node) => [node.id, node]) || []),
    [data],
  );

  const highlightIndex = useMemo(
    () => highlightsByNodeId(data?.nodes || [], highlights),
    [data, highlights],
  );

  const highlightedNodeIds = useMemo(
    () => new Set(highlightIndex.keys()),
    [highlightIndex],
  );

  /** The changed fields plus everything the change reaches downstream. */
  const impactDepths = useMemo(
    () => computeImpactDepths(highlightedNodeIds, data?.links || []),
    [data, highlightedNodeIds],
  );

  /** Edges carrying the impact, so the zone shows a path not a scatter. */
  const impactFlowLinkIds = useMemo(
    () => computeImpactFlowLinkIds(impactDepths, data?.links || []),
    [data, impactDepths],
  );

  /** Node count per hop, for the zone legend. */
  const impactByDepth = useMemo(() => {
    const counts = new Map<number, number>();
    for (const depth of impactDepths.values()) {
      counts.set(depth, (counts.get(depth) || 0) + 1);
    }
    return [...counts.entries()].sort((a, b) => a[0] - b[0]);
  }, [impactDepths]);

  /** How many nodes each highlight lands on, so the sidebar can be specific. */
  const highlightMatchCounts = useMemo(() => {
    const counts = new Map<string, number>();
    for (const list of highlightIndex.values()) {
      for (const highlight of list) {
        counts.set(highlight.id, (counts.get(highlight.id) || 0) + 1);
      }
    }
    return counts;
  }, [highlightIndex]);

  /** Highlights that resolved to nothing visible in the current contract view. */
  const unmatchedHighlights = useMemo(
    () => highlights.filter((highlight) => !highlightMatchCounts.has(highlight.id)),
    [highlightMatchCounts, highlights],
  );

  const filteredData = useMemo(() => {
    if (!data) return { nodes: [], links: [] };
    const allowedRelations = PRESET_RELATIONS[preset];
    const allowedNodeIds = new Set(
      data.nodes
        .filter((node) => visibleTypes.has(node.type))
        .map((node) => node.id),
    );
    let links = data.links.filter(
      (link) =>
        allowedRelations.has(link.type) &&
        allowedNodeIds.has(endpointId(link.source)) &&
        allowedNodeIds.has(endpointId(link.target)),
    );

    const normalizedSearch = search.trim().toLocaleLowerCase("vi");
    if (normalizedSearch) {
      const matches = new Set(
        data.nodes
          .filter((node) =>
            [
              node.displayLabel,
              node.displayName,
              node.scopeId,
              node.contractId,
              node.canonicalKey,
            ]
              .filter(Boolean)
              .some((value) =>
                String(value).toLocaleLowerCase("vi").includes(normalizedSearch),
              ),
          )
          .map((node) => node.id),
      );
      const searchNodeIds = new Set(matches);
      for (const link of links) {
        const source = endpointId(link.source);
        const target = endpointId(link.target);
        if (matches.has(source) || matches.has(target)) {
          searchNodeIds.add(source);
          searchNodeIds.add(target);
        }
      }
      allowedNodeIds.forEach((id) => {
        if (!searchNodeIds.has(id)) allowedNodeIds.delete(id);
      });
      links = links.filter(
        (link) =>
          allowedNodeIds.has(endpointId(link.source)) &&
          allowedNodeIds.has(endpointId(link.target)),
      );
    }

    const linkedNodeIds = new Set<string>();
    for (const link of links) {
      linkedNodeIds.add(endpointId(link.source));
      linkedNodeIds.add(endpointId(link.target));
    }

    let nodes = data.nodes.filter(
      (node) =>
        allowedNodeIds.has(node.id) &&
        (linkedNodeIds.has(node.id) || (!search && preset === "all")),
    );

    if (focusHighlights && impactDepths.size > 0) {
      const keep = new Set<string>();
      for (const node of nodes) {
        if (impactDepths.has(node.id)) keep.add(node.id);
      }
      for (const link of links) {
        const source = endpointId(link.source);
        const target = endpointId(link.target);
        if (impactDepths.has(source)) keep.add(target);
        if (impactDepths.has(target)) keep.add(source);
      }
      nodes = nodes.filter((node) => keep.has(node.id));
      links = links.filter(
        (link) =>
          keep.has(endpointId(link.source)) && keep.has(endpointId(link.target)),
      );
    }

    return {
      nodes: nodes.map((node) => ({ ...node })),
      links: links.map((link) => ({ ...link })),
    };
  }, [data, focusHighlights, impactDepths, preset, search, visibleTypes]);

  const toggleType = (type: CalculationNodeType) => {
    setVisibleTypes((current) => {
      const next = new Set(current);
      if (next.has(type)) next.delete(type);
      else next.add(type);
      return next;
    });
    setSelection(null);
  };

  const handleRefresh = async () => {
    setError(null);
    if (!data) setLoading(true);
    setRefreshing(true);
    try {
      const payload = await fetchGraphData(
        selectedContractId,
        undefined,
        graphId,
      );
      setData(payload);
      setSelectedContractId(payload.selectedContractId);
    } catch (caught) {
      setError(graphErrorMessage(caught));
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  };

  const handleContractChange = async (nextContractId: string) => {
    if (nextContractId === selectedContractId) return;
    setError(null);
    setRefreshing(true);
    setSelection(null);
    try {
      const payload = await fetchGraphData(
        nextContractId,
        undefined,
        graphId,
      );
      setData(payload);
      setSelectedContractId(payload.selectedContractId);
    } catch (caught) {
      setError(graphErrorMessage(caught));
    } finally {
      setRefreshing(false);
    }
  };

  if (loading) {
    return (
      <section className="overflow-hidden rounded-2xl border border-[var(--fin-soft-border)] bg-[var(--fin-surface)] shadow-[0_24px_80px_rgba(0,0,0,.2)]">
        <LoadingState />
      </section>
    );
  }

  if (error || !data) {
    return (
      <section className="overflow-hidden rounded-2xl border border-[var(--fin-soft-border)] bg-[var(--fin-surface)] shadow-[0_24px_80px_rgba(0,0,0,.2)]">
        <ErrorState message={error || "Không có dữ liệu."} onRetry={handleRefresh} />
      </section>
    );
  }

  return (
    <section className="overflow-hidden rounded-2xl border border-[var(--fin-soft-border)] bg-[var(--fin-surface)] shadow-[0_24px_80px_rgba(0,0,0,.22)]">
      <div className="flex flex-col gap-3 border-b border-[var(--fin-soft-border)] px-4 py-3.5 xl:flex-row xl:items-center xl:justify-between">
        <div className="flex min-w-0 flex-1 flex-col gap-3 sm:flex-row sm:items-center">
          {lockContract ? (
            <p className="flex h-10 shrink-0 items-center rounded-lg border border-amber-400/25 bg-amber-400/[0.07] px-3 font-mono text-xs font-semibold text-amber-300">
              Hợp đồng {selectedContractId || "—"}
            </p>
          ) : (
            <label className="relative block min-w-0 sm:w-52">
              <span className="sr-only">Chọn hợp đồng</span>
              <select
                value={selectedContractId || ""}
                onChange={(event) => {
                  void handleContractChange(event.target.value);
                }}
                disabled={refreshing}
                className="h-10 w-full appearance-none rounded-lg border border-amber-400/25 bg-amber-400/[0.07] pl-3 pr-9 font-mono text-xs font-semibold text-amber-300 outline-none transition focus:border-amber-300/60 focus:ring-2 focus:ring-amber-300/15 disabled:cursor-wait disabled:opacity-60"
              >
                {data.contracts.map((contract) => (
                  <option key={contract.id} value={contract.id}>
                    Hợp đồng {contract.id}
                  </option>
                ))}
              </select>
              <ChevronDown
                className="pointer-events-none absolute right-3 top-1/2 size-4 -translate-y-1/2 text-amber-300"
                aria-hidden="true"
              />
            </label>
          )}

          <label className="relative block min-w-0 sm:w-72">
            <span className="sr-only">Tìm node</span>
            <Search
              className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-[var(--fin-muted)]"
              aria-hidden="true"
            />
            <input
              value={search}
              onChange={(event) => setSearch(event.target.value)}
              placeholder="Tìm hợp đồng, chỉ số, risk rule"
              className="h-10 w-full rounded-lg border border-[var(--fin-soft-border)] bg-white/[0.035] pl-9 pr-9 text-sm text-[var(--fin-text)] outline-none placeholder:text-[var(--fin-muted)] focus:border-emerald-400/50 focus:ring-2 focus:ring-emerald-400/15"
            />
            {search && (
              <button
                type="button"
                onClick={() => setSearch("")}
                aria-label="Xóa tìm kiếm"
                className="absolute right-2 top-1/2 flex size-7 -translate-y-1/2 items-center justify-center rounded-md text-[var(--fin-muted)] hover:bg-white/[0.06] hover:text-[var(--fin-text)]"
              >
                <X className="size-3.5" aria-hidden="true" />
              </button>
            )}
          </label>

          <div
            className="flex rounded-lg border border-[var(--fin-soft-border)] bg-white/[0.025] p-1"
            aria-label="Chế độ hiển thị"
          >
            {(Object.keys(PRESET_LABELS) as GraphViewPreset[]).map((item) => (
              <button
                key={item}
                type="button"
                onClick={() => {
                  setPreset(item);
                  setSelection(null);
                }}
                aria-pressed={preset === item}
                className={`min-w-0 flex-1 whitespace-nowrap rounded-md px-3 py-1.5 text-xs font-semibold transition sm:flex-none ${
                  preset === item
                    ? "bg-emerald-400 text-emerald-950"
                    : "text-[var(--fin-muted)] hover:text-[var(--fin-text)]"
                }`}
              >
                {PRESET_LABELS[item]}
              </button>
            ))}
          </div>

          {impactDepths.size > 0 && (
            <button
              type="button"
              onClick={() => {
                setFocusHighlights((current) => !current);
                setSelection(null);
              }}
              aria-pressed={focusHighlights}
              className={`inline-flex h-10 shrink-0 items-center gap-2 whitespace-nowrap rounded-lg border px-3 text-xs font-semibold transition ${
                focusHighlights
                  ? "border-amber-300/60 bg-amber-400/15 text-amber-200"
                  : "border-[var(--fin-soft-border)] text-[var(--fin-muted)] hover:text-[var(--fin-text)]"
              }`}
            >
              <Crosshair className="size-4" aria-hidden="true" />
              Vùng bị tác động ({impactDepths.size})
            </button>
          )}
        </div>

        <div className="flex items-center justify-between gap-3 xl:justify-end">
          <p className="font-mono text-xs text-[var(--fin-muted)]">
            {filteredData.nodes.length} nodes / {filteredData.links.length} edges
          </p>
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={() =>
                graphHandleRef.current?.zoomToFit(500, GRAPH_FIT_PADDING)
              }
              title="Đưa graph vừa khung"
              aria-label="Đưa graph vừa khung"
              className="flex size-9 items-center justify-center rounded-lg border border-[var(--fin-soft-border)] text-[var(--fin-muted)] transition hover:bg-white/[0.06] hover:text-[var(--fin-text)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
            >
              <Focus className="size-4" aria-hidden="true" />
            </button>
            <button
              type="button"
              onClick={handleRefresh}
              disabled={refreshing}
              title="Tải lại từ Neo4j"
              aria-label="Tải lại từ Neo4j"
              className="flex size-9 items-center justify-center rounded-lg border border-[var(--fin-soft-border)] text-[var(--fin-muted)] transition hover:bg-white/[0.06] hover:text-[var(--fin-text)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400 disabled:cursor-wait disabled:opacity-50"
            >
              <RefreshCw
                className={`size-4 ${refreshing ? "animate-spin" : ""}`}
                aria-hidden="true"
              />
            </button>
          </div>
        </div>
      </div>

      {contractId && selectedContractId !== contractId && (
        <div className="flex items-start gap-2 border-b border-rose-400/20 bg-rose-400/[0.07] px-4 py-3 text-xs leading-5 text-rose-200">
          <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
          <span>
            Graph <span className="font-mono">{data.graph.id}</span> không chứa
            hợp đồng <span className="font-mono">{contractId}</span>. Đang hiển
            thị <span className="font-mono">{selectedContractId || "—"}</span>,
            nên phần tô sáng bên dưới không phản ánh Crisis Card.
          </span>
        </div>
      )}

      {unmatchedHighlights.length > 0 && (
        <div className="flex items-start gap-2 border-b border-amber-400/20 bg-amber-400/[0.06] px-4 py-3 text-xs leading-5 text-amber-200">
          <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
          <span>
            Graph <span className="font-mono">{data.graph.id}</span> không có
            node cho{" "}
            {unmatchedHighlights.map((highlight, index) => (
              <span key={highlight.id}>
                {index > 0 && ", "}
                <span className="font-mono">{highlight.id}</span>
              </span>
            ))}
            , nên các change này không được tô sáng. Baseline chỉ sinh node cho
            trường mà Finance pack có lưu dữ liệu gốc.
          </span>
        </div>
      )}

      {/* The sidebar is a detail inspector. With nothing selected it has no
          job, so the canvas takes the full width instead of sitting beside an
          empty column; the Crisis Card summary moves onto the canvas legend. */}
      <div
        className={`grid ${
          selection ? "lg:grid-cols-[minmax(0,1fr)_340px]" : "lg:grid-cols-1"
        }`}
      >
        <div
          ref={containerRef}
          className="relative min-h-[560px] overflow-hidden bg-[#f7faf8] dark:bg-[#080b0a] lg:min-h-[650px]"
        >
          {impactByDepth.length > 0 ? (
            <div className="pointer-events-none absolute left-4 top-4 z-10 rounded-xl border border-[var(--fin-soft-border)] bg-[var(--fin-surface)]/92 px-3 py-2.5 backdrop-blur">
              <p className="text-[10px] font-semibold uppercase tracking-[0.11em] text-amber-300">
                Vùng bị tác động
              </p>
              {focusHighlights ? (
              <>
              <ul className="mt-2 space-y-1">
                {impactByDepth.map(([depth, count]) => (
                  <li key={depth} className="flex items-center gap-2 text-[11px]">
                    <span
                      aria-hidden="true"
                      className="size-2.5 shrink-0 rounded-full"
                      style={{
                        backgroundColor: impactRingColor(depth),
                        opacity: depth === 0 ? 1 : 0.75,
                      }}
                    />
                    <span className="text-[var(--fin-text)]">{impactDepthLabel(depth)}</span>
                    <span className="font-mono text-[var(--fin-muted)]">{count}</span>
                  </li>
                ))}
              </ul>
              <p className="mt-2 max-w-[15rem] text-[10px] leading-4 text-[var(--fin-muted)]">
                Viền liền là trường Crisis Card đổi trực tiếp; viền đứt là các node
                nhận ảnh hưởng theo luồng tính.
              </p>
              </>
              ) : (
                <p className="mt-2 max-w-[15rem] text-[10px] leading-4 text-[var(--fin-muted)]">
                  Bấm <span className="font-semibold text-amber-200">Vùng bị tác động</span> trên
                  thanh công cụ để thu hẹp graph còn {impactDepths.size} node mà thay
                  đổi này chạm tới.
                </p>
              )}

              {/* Moved off the sidebar: this is the only thing tying the card's
                  wording to the picture, and the node counts are what catch a
                  wrong mapping before the scenario runs. */}
              {highlights.length > 0 ? (
                <ul className="mt-3 max-w-[15rem] space-y-1.5 border-t border-[var(--fin-soft-border)] pt-2.5">
                  {highlights.map((highlight) => (
                    <li key={highlight.id}>
                      <div className="flex items-baseline justify-between gap-2">
                        <span className="font-mono text-[10px] text-amber-200/90">
                          {highlight.title}
                        </span>
                        <span className="shrink-0 font-mono text-[10px] text-[var(--fin-muted)]">
                          {highlightMatchCounts.get(highlight.id) || 0} node
                        </span>
                      </div>
                      <p className="text-[11px] font-semibold text-[var(--fin-text)]">
                        {highlight.detail}
                      </p>
                    </li>
                  ))}
                </ul>
              ) : null}
            </div>
          ) : null}

          <GraphCanvas
            nodes={filteredData.nodes}
            links={filteredData.links}
            width={size.width}
            height={size.height}
            theme={theme}
            viewPreset={preset}
            selectedNodeId={
              selection?.kind === "node" ? selection.item.id : null
            }
            selectedLinkId={
              selection?.kind === "link" ? selection.item.id : null
            }
            impactDepths={impactDepths}
            impactFlowLinkIds={impactFlowLinkIds}
            zoneFocused={focusHighlights}
            onNodeSelect={(node) => setSelection({ kind: "node", item: node })}
            onLinkSelect={(link) => setSelection({ kind: "link", item: link })}
            onClearSelection={() => setSelection(null)}
            onReady={handleCanvasReady}
          />

          <div className="pointer-events-none absolute left-4 top-4 rounded-lg border border-black/10 bg-white/85 px-3 py-2 text-[11px] font-medium text-zinc-600 shadow-sm backdrop-blur-md dark:border-white/10 dark:bg-[#0d110f]/85 dark:text-zinc-400">
            {preset === "formula"
              ? "M/Σ xanh = đầu vào hoặc TeamPack · ƒ hồng = tính từ đầu vào"
              : preset === "decision"
                ? "Chỉ hiện caption so sánh rủi ro quan trọng"
                : "Di chuột hoặc chọn quan hệ để xem tên edge"}
          </div>

          <div className="pointer-events-none absolute inset-x-3 bottom-3 flex min-w-0 justify-center">
            <div className="pointer-events-auto flex w-full min-w-0 max-w-5xl flex-wrap justify-center gap-x-3 gap-y-2 rounded-xl border border-black/10 bg-white/90 px-3 py-2.5 shadow-xl backdrop-blur-md dark:border-white/10 dark:bg-[#0d110f]/90">
              {(preset === "formula"
                ? (["METRIC"] as CalculationNodeType[])
                : ALL_NODE_TYPES
              ).map((type) => {
                const meta = NODE_META[type];
                const active = visibleTypes.has(type);
                return (
                  <button
                    key={type}
                    type="button"
                    onClick={() => toggleType(type)}
                    aria-pressed={active}
                    className={`flex items-center gap-2 rounded-md px-1.5 py-1 text-[11px] font-semibold transition ${
                      active
                        ? "text-zinc-800 dark:text-zinc-100"
                        : "text-zinc-400 line-through dark:text-zinc-600"
                    }`}
                  >
                    <span
                      className={`size-2.5 shrink-0 ${meta.shapeClass}`}
                      style={{
                        backgroundColor: active ? meta.color : "#52525b",
                      }}
                      aria-hidden="true"
                    />
                    {meta.label}
                  </button>
                );
              })}
              {highlightedNodeIds.size > 0 && (
                <span className="flex items-center gap-2 px-1.5 py-1 text-[11px] font-semibold text-zinc-700 dark:text-zinc-200">
                  <span
                    className="size-2.5 shrink-0 rounded-full border-2 border-dashed"
                    style={{ borderColor: HIGHLIGHT_COLOR }}
                    aria-hidden="true"
                  />
                  Bị Crisis Card tác động
                </span>
              )}
              {preset === "all" && (
                <span className="flex items-center gap-2 px-1.5 py-1 text-[11px] font-semibold text-zinc-700 dark:text-zinc-200">
                  <span className="flex size-3 items-center justify-center rounded-full border border-pink-100 bg-pink-400 font-mono text-[8px] font-bold text-pink-950">
                    ƒ
                  </span>
                  Chỉ số tính ra
                </span>
              )}
              {preset === "formula" && (
                <>
                  <span className="flex items-center gap-2 px-1.5 py-1 text-[11px] font-semibold text-zinc-700 dark:text-zinc-200">
                    <span className="flex size-3 items-center justify-center rounded-full border border-pink-100 bg-pink-400 font-mono text-[8px] font-bold text-pink-950">
                      ƒ
                    </span>
                    Chỉ số tính ra
                  </span>
                  <span className="flex items-center gap-2 px-1.5 py-1 text-[11px] font-semibold text-zinc-700 dark:text-zinc-200">
                    <span className="flex size-3 items-center justify-center rounded-full border border-emerald-100 bg-emerald-400 font-mono text-[8px] font-bold text-emerald-950">
                      Σ
                    </span>
                    Tổng hợp từ TeamPack
                  </span>
                </>
              )}
              {preset !== "formula" &&
                (
                [
                  "TRIGGERED",
                  "NOT_TRIGGERED",
                  "NOT_APPLICABLE",
                ] as const
                ).map((status) => {
                  const statusMeta = RISK_STATUS_META[status];
                  return (
                    <span
                      key={status}
                      className="flex items-center gap-2 px-1.5 py-1 text-[11px] font-semibold text-zinc-700 dark:text-zinc-200"
                    >
                      <span
                        className="size-2.5 rotate-45 rounded-[2px]"
                        style={{ backgroundColor: statusMeta.color }}
                        aria-hidden="true"
                      />
                      {statusMeta.label}
                    </span>
                  );
                })}
            </div>
          </div>
        </div>

        {selection ? (
          <aside className="min-h-[360px] border-t border-[var(--fin-soft-border)] bg-[var(--fin-surface-raised)]/45 p-5 sm:p-6 lg:min-h-0 lg:border-l lg:border-t-0">
          {selection?.kind === "node" ? (
            <NodeDetails
              node={selection.item}
              links={data.links}
              nodesById={nodesById}
              highlights={highlightIndex.get(selection.item.id) || []}
              onClose={() => setSelection(null)}
            />
          ) : selection?.kind === "link" ? (
            <LinkDetails
              link={selection.item}
              nodesById={nodesById}
              onClose={() => setSelection(null)}
            />
          ) : null}
          </aside>
        ) : null}
      </div>

      <p className="sr-only">
        Graph {data.graph.id} có {filteredData.nodes.length} node và{" "}
        {filteredData.links.length} relationship đang hiển thị.
      </p>
    </section>
  );
}
