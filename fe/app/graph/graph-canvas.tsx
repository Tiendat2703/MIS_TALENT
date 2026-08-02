"use client";

import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type RefObject,
} from "react";
import ForceGraph2D, {
  type ForceGraphMethods,
  type LinkObject,
  type NodeObject,
} from "react-force-graph-2d";

import {
  formulaDefinition,
  graphNodeCaption,
  RISK_STATUS_META,
  riskRuleStatus,
  structuredNodeValue,
} from "@/lib/graph-presentation";
import {
  impactRingAlpha,
  impactRingColor,
} from "@/lib/graph-impact";
import type {
  CalculationGraphLink,
  CalculationGraphNode,
  CalculationNodeType,
  CalculationRelationType,
  GraphViewPreset,
} from "@/lib/graph-types";

export type GraphCanvasHandle = ForceGraphMethods<
  CalculationGraphNode,
  CalculationGraphLink
>;

type Theme = "light" | "dark";

type GraphCanvasProps = {
  nodes: CalculationGraphNode[];
  links: CalculationGraphLink[];
  width: number;
  height: number;
  theme: Theme;
  viewPreset: GraphViewPreset;
  selectedNodeId: string | null;
  selectedLinkId: string | null;
  /** Dataflow hops from the changed fields; drives the impact shading.
   *  Seeds are depth 0, so this supersedes the old highlighted-id set. */
  impactDepths?: Map<string, number>;
  /** Edges that carry the impact, so the zone reads as a path not a scatter. */
  impactFlowLinkIds?: Set<string>;
  /** Whether the reader asked to focus the zone. Off by default: a Crisis Card
   *  existing is not a reason to fade two thirds of the graph unprompted. */
  zoneFocused?: boolean;
  onNodeSelect: (node: CalculationGraphNode) => void;
  onLinkSelect: (link: CalculationGraphLink) => void;
  onClearSelection: () => void;
  onReady: (handle: GraphCanvasHandle | null) => void;
};

type Shape = "circle" | "diamond" | "hexagon" | "rounded" | "ring";

const GRAPH_FIT_PADDING = 150;

const NODE_STYLE: Record<
  CalculationNodeType,
  { color: string; stroke: string; radius: number; shape: Shape; short: string }
> = {
  CONTRACT: {
    color: "#f59e0b",
    stroke: "#fde68a",
    radius: 12,
    shape: "rounded",
    short: "C",
  },
  INPUT: {
    color: "#34d399",
    stroke: "#a7f3d0",
    radius: 9,
    shape: "rounded",
    short: "I",
  },
  METRIC: {
    color: "#34d399",
    stroke: "#a7f3d0",
    radius: 8,
    shape: "circle",
    short: "M",
  },
  EVIDENCE: {
    color: "#94a3b8",
    stroke: "#e2e8f0",
    radius: 8,
    shape: "rounded",
    short: "E",
  },
  RISK_RULE: {
    color: "#fb7185",
    stroke: "#fecdd3",
    radius: 10,
    shape: "diamond",
    short: "R",
  },
  BANK_PRODUCT: {
    color: "#f472b6",
    stroke: "#fbcfe8",
    radius: 11,
    shape: "rounded",
    short: "B",
  },
  DECISION: {
    color: "#34d399",
    stroke: "#a7f3d0",
    radius: 12,
    shape: "hexagon",
    short: "D",
  },
  PORTFOLIO: {
    color: "#a78bfa",
    stroke: "#ddd6fe",
    radius: 12,
    shape: "ring",
    short: "P",
  },
};

const LINK_STYLE: Record<
  CalculationRelationType,
  { color: string; label: string }
> = {
  BELONGS_TO: { color: "#a78bfa", label: "thuộc danh mục" },
  HAS_INPUT: { color: "#34d399", label: "có input" },
  HAS_METRIC: { color: "#64748b", label: "có chỉ số" },
  INPUT_TO: { color: "#f472b6", label: "đầu vào tính" },
  EVALUATED_BY: { color: "#f59e0b", label: "được đánh giá bởi" },
  EXPLAINS: { color: "#94a3b8", label: "lý do không áp dụng" },
  MATCHES_PRODUCT: { color: "#f472b6", label: "khớp sản phẩm" },
  INFORMS: { color: "#34d399", label: "cung cấp cho" },
  HAS_DECISION: { color: "#22c55e", label: "có quyết định" },
};

function nodeStyle(node: CalculationGraphNode) {
  const base = NODE_STYLE[node.type];
  const formula = formulaDefinition(node.formulaId);
  if (node.type === "METRIC" && formula) {
    if (formula.kind === "aggregate") {
      return {
        ...base,
        color: "#34d399",
        stroke: "#a7f3d0",
        radius: 9,
        short: "Σ",
      };
    }
    return {
      ...base,
      color: "#f472b6",
      stroke: "#fbcfe8",
      radius: 10,
      short: "ƒ",
    };
  }
  const status = riskRuleStatus(node);
  if (!status) return base;
  const statusStyle = RISK_STATUS_META[status];
  return {
    ...base,
    color: statusStyle.color,
    stroke: statusStyle.stroke,
  };
}

function compactValue(value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "number") {
    return new Intl.NumberFormat("vi-VN", {
      maximumFractionDigits: 2,
      notation: Math.abs(value) >= 1_000_000 ? "compact" : "standard",
    }).format(value);
  }
  if (typeof value === "string") return value;
  return "giá trị log";
}

function linkCaption(
  link: CalculationGraphLink &
    LinkObject<CalculationGraphNode, CalculationGraphLink>,
): string {
  if (
    link.type !== "EVALUATED_BY" ||
    !link.source ||
    !link.target ||
    typeof link.source === "string" ||
    typeof link.source === "number" ||
    typeof link.target === "string" ||
    typeof link.target === "number"
  ) {
    return LINK_STYLE[link.type].label;
  }

  const comparison = structuredNodeValue(link.target);
  const operator = comparison?.comparison_operator;
  const threshold = comparison?.comparison_value;
  if (!operator || threshold === null || threshold === undefined) {
    return LINK_STYLE[link.type].label;
  }

  const outcome =
    riskRuleStatus(link.target) === "NOT_TRIGGERED"
      ? "không đạt ngưỡng"
      : "đạt ngưỡng";
  return `${compactValue(link.source.value)} ${String(operator)} ${compactValue(
    threshold,
  )} · ${outcome}`;
}

function endpointId(
  endpoint: string | CalculationGraphNode | undefined,
): string {
  if (typeof endpoint === "string") return endpoint;
  return endpoint?.id || "";
}

function splitCaption(value: string, limit = 22): string[] {
  if (value.length <= limit) return [value];
  const words = value.split(/\s+/);
  const lines: string[] = [];
  let line = "";

  for (const word of words) {
    const candidate = line ? `${line} ${word}` : word;
    if (candidate.length <= limit || !line) {
      line = candidate;
      continue;
    }
    lines.push(line);
    line = word;
    if (lines.length === 2) break;
  }
  if (line && lines.length < 2) lines.push(line);

  const consumed = lines.join(" ").length;
  if (consumed < value.length && lines.length > 0) {
    lines[lines.length - 1] = `${lines[lines.length - 1].slice(0, limit - 1)}…`;
  }
  return lines.slice(0, 2);
}

function traceShape(
  context: CanvasRenderingContext2D,
  shape: Shape,
  x: number,
  y: number,
  radius: number,
) {
  context.beginPath();
  if (shape === "circle" || shape === "ring") {
    context.arc(x, y, radius, 0, Math.PI * 2);
    return;
  }
  if (shape === "diamond") {
    context.moveTo(x, y - radius);
    context.lineTo(x + radius, y);
    context.lineTo(x, y + radius);
    context.lineTo(x - radius, y);
    context.closePath();
    return;
  }
  if (shape === "hexagon") {
    for (let index = 0; index < 6; index += 1) {
      const angle = Math.PI / 3 * index - Math.PI / 2;
      const px = x + Math.cos(angle) * radius;
      const py = y + Math.sin(angle) * radius;
      if (index === 0) context.moveTo(px, py);
      else context.lineTo(px, py);
    }
    context.closePath();
    return;
  }
  context.roundRect(
    x - radius,
    y - radius * 0.78,
    radius * 2,
    radius * 1.56,
    radius * 0.38,
  );
}

export default function GraphCanvas({
  nodes,
  links,
  width,
  height,
  theme,
  viewPreset,
  selectedNodeId,
  selectedLinkId,
  impactDepths,
  impactFlowLinkIds,
  zoneFocused = false,
  onNodeSelect,
  onLinkSelect,
  onClearSelection,
  onReady,
}: GraphCanvasProps) {
  const graphRef = useRef<GraphCanvasHandle | undefined>(undefined);
  const fittedDataRef = useRef<string>("");
  const [hoveredLinkId, setHoveredLinkId] = useState<string | null>(null);

  const connectedNodeIds = useMemo(() => {
    if (!selectedNodeId) return new Set<string>();
    const ids = new Set<string>([selectedNodeId]);
    for (const link of links) {
      const source = endpointId(link.source);
      const target = endpointId(link.target);
      if (source === selectedNodeId) ids.add(target);
      if (target === selectedNodeId) ids.add(source);
    }
    return ids;
  }, [links, selectedNodeId]);

  const selectedLinkNodeIds = useMemo(() => {
    if (!selectedLinkId) return new Set<string>();
    const link = links.find((item) => item.id === selectedLinkId);
    return link
      ? new Set([endpointId(link.source), endpointId(link.target)])
      : new Set<string>();
  }, [links, selectedLinkId]);

  const dataKey = `${viewPreset}:${nodes.map((node) => node.id).join("|")}:${links
    .map((link) => link.id)
    .join("|")}`;

  useEffect(() => {
    const instance = graphRef.current;
    if (!instance) return;
    const charge =
      viewPreset === "formula" ? -390 : viewPreset === "decision" ? -330 : -300;
    const distance =
      viewPreset === "formula" ? 138 : viewPreset === "decision" ? 116 : 104;
    instance.d3Force("charge")?.strength?.(charge);
    instance.d3Force("link")?.distance?.(distance);
    instance.d3ReheatSimulation();
    onReady(instance);
    return () => onReady(null);
  }, [onReady, viewPreset]);

  useEffect(() => {
    const instance = graphRef.current;
    if (!instance || nodes.length === 0) return;

    let secondFrame = 0;
    const firstFrame = window.requestAnimationFrame(() => {
      secondFrame = window.requestAnimationFrame(() => {
        instance.zoomToFit(500, GRAPH_FIT_PADDING);
      });
    });

    return () => {
      window.cancelAnimationFrame(firstFrame);
      window.cancelAnimationFrame(secondFrame);
    };
  }, [dataKey, height, nodes.length, width]);

  const drawNode = useCallback(
    (
      rawNode: NodeObject<CalculationGraphNode>,
      context: CanvasRenderingContext2D,
      globalScale: number,
    ) => {
      const node = rawNode as CalculationGraphNode &
        Required<Pick<NodeObject, "x" | "y">>;
      if (node.x === undefined || node.y === undefined) return;

      const style = nodeStyle(node);
      const selected = node.id === selectedNodeId;
      const related =
        connectedNodeIds.has(node.id) || selectedLinkNodeIds.has(node.id);
      const hasSelection = Boolean(selectedNodeId || selectedLinkId);
      const depth = impactDepths?.get(node.id);
      const inImpactZone = depth !== undefined;
      const zoneActive =
        zoneFocused && Boolean(impactDepths && impactDepths.size > 0);
      // Two independent reasons to fade: the reader picked a node, or they
      // switched the zone on and this node is outside everything it touches.
      const dimmed =
        (hasSelection && !selected && !related) ||
        (zoneActive && !hasSelection && !inImpactZone);
      const labelLines = splitCaption(graphNodeCaption(node));
      const formula =
        viewPreset === "formula" ? formulaDefinition(node.formulaId) : null;
      const fontSize = Math.max(3.6, 11 / globalScale);
      const labelLineHeight = fontSize * 1.12;

      context.save();
      context.globalAlpha = dimmed ? 0.2 : 1;

      if (inImpactZone && (zoneActive || depth === 0)) {
        const ring = impactRingColor(depth as number);
        const alpha = impactRingAlpha(depth as number);
        // A filled halo makes the affected nodes read as one region rather than
        // as unrelated dots; the ring on top keeps each one individually legible.
        context.beginPath();
        context.arc(node.x, node.y, style.radius + 9, 0, Math.PI * 2);
        context.fillStyle = ring;
        context.globalAlpha = (dimmed ? 0.06 : 0.14) * alpha;
        context.fill();
        context.globalAlpha = dimmed ? 0.2 : 1;

        context.beginPath();
        context.arc(node.x, node.y, style.radius + 5, 0, Math.PI * 2);
        context.strokeStyle = ring;
        context.globalAlpha = dimmed ? 0.2 : alpha;
        // Only the origin gets a solid ring. Everything downstream is dashed, so
        // "what the card changed" never blurs into "what the change reached".
        context.lineWidth = (depth === 0 ? 2.6 : 1.6) / globalScale;
        if (depth !== 0) {
          context.setLineDash([4 / globalScale, 3 / globalScale]);
        }
        context.stroke();
        context.setLineDash([]);
        context.globalAlpha = dimmed ? 0.2 : 1;
      }

      if (selected) {
        context.beginPath();
        context.arc(node.x, node.y, style.radius + 4, 0, Math.PI * 2);
        context.fillStyle =
          theme === "dark" ? "rgba(255,255,255,.12)" : "rgba(15,23,42,.1)";
        context.fill();
      }

      traceShape(context, style.shape, node.x, node.y, style.radius);
      context.fillStyle = style.color;
      context.fill();
      context.lineWidth = selected ? 2.4 / globalScale : 1.4 / globalScale;
      context.strokeStyle = style.stroke;
      context.stroke();

      if (style.shape === "ring") {
        context.beginPath();
        context.arc(node.x, node.y, style.radius * 0.55, 0, Math.PI * 2);
        context.strokeStyle =
          theme === "dark" ? "rgba(15,23,42,.8)" : "rgba(255,255,255,.9)";
        context.lineWidth = 2 / globalScale;
        context.stroke();
      }

      context.font = `700 ${Math.min(style.radius * 0.85, 9 / globalScale)}px var(--font-geist-mono), monospace`;
      context.textAlign = "center";
      context.textBaseline = "middle";
      context.fillStyle = "#07110d";
      context.fillText(style.short, node.x, node.y + 0.25);

      // Which captions survive depends on how much room the zoom gives them.
      // Anchors and anything the reader is pointing at are always named; the
      // long tail of inputs and metrics only appears once you lean in.
      const anchorType =
        node.type === "CONTRACT" ||
        node.type === "DECISION" ||
        node.type === "RISK_RULE" ||
        node.type === "PORTFOLIO";
      const showLabel =
        selected ||
        related ||
        depth === 0 ||
        globalScale >= 1.6 ||
        (anchorType && globalScale >= 0.7) ||
        (inImpactZone && globalScale >= 1.1);
      if (!showLabel) {
        context.restore();
        return;
      }

      context.font = `650 ${fontSize}px var(--font-geist-sans), sans-serif`;
      const maxWidth = Math.max(
        ...labelLines.map((line) => context.measureText(line).width),
      );
      const labelX = node.x;
      const labelY = node.y + style.radius + fontSize * 0.95;
      const paddingX = 4 / globalScale;
      const paddingY = 2.5 / globalScale;
      const boxHeight = labelLines.length * labelLineHeight + paddingY * 2;

      context.fillStyle =
        theme === "dark" ? "rgba(8,11,10,.88)" : "rgba(247,250,248,.92)";
      context.beginPath();
      context.roundRect(
        labelX - maxWidth / 2 - paddingX,
        labelY - paddingY,
        maxWidth + paddingX * 2,
        boxHeight,
        4 / globalScale,
      );
      context.fill();

      if (depth === 0) {
        context.strokeStyle = impactRingColor(0);
        context.lineWidth = 1 / globalScale;
        context.stroke();
      }

      context.fillStyle = theme === "dark" ? "#f4f4f5" : "#17211b";
      context.textBaseline = "top";
      labelLines.forEach((line, index) => {
        context.fillText(line, labelX, labelY + index * labelLineHeight);
      });

      if (formula) {
        const formulaFontSize = Math.max(3.1, 8.5 / globalScale);
        const formulaLines = splitCaption(formula.shortExpression, 28);
        const formulaLineHeight = formulaFontSize * 1.12;
        context.font = `650 ${formulaFontSize}px var(--font-geist-mono), monospace`;
        const formulaWidth = Math.max(
          ...formulaLines.map((line) => context.measureText(line).width),
        );
        const formulaY = labelY + boxHeight + 2 / globalScale;
        const formulaPaddingX = 5 / globalScale;
        const formulaPaddingY = 3 / globalScale;
        const formulaHeight =
          formulaLines.length * formulaLineHeight + formulaPaddingY * 2;

        context.fillStyle =
          formula.kind === "aggregate"
            ? theme === "dark"
              ? "rgba(6,78,59,.94)"
              : "rgba(209,250,229,.96)"
            : theme === "dark"
              ? "rgba(131,24,67,.94)"
              : "rgba(252,231,243,.96)";
        context.beginPath();
        context.roundRect(
          labelX - formulaWidth / 2 - formulaPaddingX,
          formulaY,
          formulaWidth + formulaPaddingX * 2,
          formulaHeight,
          4 / globalScale,
        );
        context.fill();
        context.strokeStyle =
          formula.kind === "aggregate"
            ? theme === "dark"
              ? "rgba(110,231,183,.55)"
              : "rgba(5,150,105,.35)"
            : theme === "dark"
              ? "rgba(249,168,212,.55)"
              : "rgba(219,39,119,.35)";
        context.lineWidth = 0.8 / globalScale;
        context.stroke();

        context.fillStyle =
          formula.kind === "aggregate"
            ? theme === "dark"
              ? "#a7f3d0"
              : "#065f46"
            : theme === "dark"
              ? "#fbcfe8"
              : "#9d174d";
        context.textBaseline = "top";
        formulaLines.forEach((line, index) => {
          context.fillText(
            line,
            labelX,
            formulaY + formulaPaddingY + index * formulaLineHeight,
          );
        });
      }
      context.restore();
    },
    [
      connectedNodeIds,
      impactDepths,
      zoneFocused,
      selectedLinkId,
      selectedLinkNodeIds,
      selectedNodeId,
      theme,
      viewPreset,
    ],
  );

  const drawNodePointerArea = useCallback(
    (
      rawNode: NodeObject<CalculationGraphNode>,
      color: string,
      context: CanvasRenderingContext2D,
    ) => {
      const node = rawNode as CalculationGraphNode &
        Required<Pick<NodeObject, "x" | "y">>;
      if (node.x === undefined || node.y === undefined) return;
      context.beginPath();
      context.arc(node.x, node.y, nodeStyle(node).radius + 4, 0, Math.PI * 2);
      context.fillStyle = color;
      context.fill();
    },
    [],
  );

  const drawLinkLabel = useCallback(
    (
      rawLink: LinkObject<CalculationGraphNode, CalculationGraphLink>,
      context: CanvasRenderingContext2D,
      globalScale: number,
    ) => {
      const link = rawLink as CalculationGraphLink &
        LinkObject<CalculationGraphNode, CalculationGraphLink>;
      const source = link.source;
      const target = link.target;
      if (
        !source ||
        !target ||
        typeof source === "string" ||
        typeof source === "number" ||
        typeof target === "string" ||
        typeof target === "number" ||
        source.x === undefined ||
        source.y === undefined ||
        target.x === undefined ||
        target.y === undefined
      ) {
        return;
      }

      const focusedLink =
        link.id === selectedLinkId || link.id === hoveredLinkId;
      const relatedToSelectedNode =
        Boolean(selectedNodeId) &&
        (source.id === selectedNodeId || target.id === selectedNodeId);
      const semanticSelectedRelation =
        relatedToSelectedNode &&
        [
          "INPUT_TO",
          "EVALUATED_BY",
          "EXPLAINS",
          "MATCHES_PRODUCT",
        ].includes(link.type);
      const decisionComparison =
        viewPreset === "decision" && link.type === "EVALUATED_BY";
      if (!focusedLink && !semanticSelectedRelation && !decisionComparison) {
        return;
      }
      if (globalScale < 0.72 && !focusedLink) return;

      const x = (source.x + target.x) / 2;
      const y = (source.y + target.y) / 2;
      const label = linkCaption(link);
      const fontSize = Math.max(3.2, 9 / globalScale);

      context.save();
      context.font = `600 ${fontSize}px var(--font-geist-sans), sans-serif`;
      context.textAlign = "center";
      context.textBaseline = "middle";
      const width = context.measureText(label).width;
      context.fillStyle =
        theme === "dark" ? "rgba(8,11,10,.82)" : "rgba(247,250,248,.88)";
      context.fillRect(
        x - width / 2 - 2 / globalScale,
        y - fontSize * 0.7,
        width + 4 / globalScale,
        fontSize * 1.4,
      );
      context.fillStyle = theme === "dark" ? "#a1a1aa" : "#526158";
      context.fillText(label, x, y);
      context.restore();
    },
    [hoveredLinkId, selectedLinkId, selectedNodeId, theme, viewPreset],
  );

  return (
    <ForceGraph2D<CalculationGraphNode, CalculationGraphLink>
      ref={graphRef as RefObject<GraphCanvasHandle>}
      graphData={{ nodes, links }}
      width={width}
      height={height}
      backgroundColor={theme === "dark" ? "#080b0a" : "#f7faf8"}
      nodeCanvasObject={drawNode}
      nodeCanvasObjectMode={() => "replace"}
      nodePointerAreaPaint={drawNodePointerArea}
      nodeLabel={() => ""}
      nodeVal={(node) => nodeStyle(node).radius}
      linkColor={(link) => {
        const selected =
          link.id === selectedLinkId || link.id === hoveredLinkId;
        const related =
          selectedNodeId &&
          (endpointId(link.source) === selectedNodeId ||
            endpointId(link.target) === selectedNodeId);
        const faded =
          theme === "dark" ? "rgba(113,113,122,.12)" : "rgba(82,97,88,.14)";
        if (selected) return LINK_STYLE[link.type].color;
        if (selectedNodeId) return related ? LINK_STYLE[link.type].color : faded;
        // With a Crisis Card showing, the mesh is the loudest thing on screen.
        // Keep only the hops the change travels along; fade the rest so the
        // path is visible instead of drowning in seventy-five bright edges.
        if (zoneFocused && impactFlowLinkIds && impactFlowLinkIds.size > 0) {
          return impactFlowLinkIds.has(link.id)
            ? impactRingColor(1)
            : faded;
        }
        return LINK_STYLE[link.type].color;
      }}
      linkWidth={(link) =>
        link.id === selectedLinkId ||
        link.id === hoveredLinkId ||
        (selectedNodeId &&
          (endpointId(link.source) === selectedNodeId ||
            endpointId(link.target) === selectedNodeId))
          ? 2.2
          : !selectedNodeId && zoneFocused && impactFlowLinkIds?.has(link.id)
            ? 2
            : 1.1
      }
      linkDirectionalArrowLength={4.5}
      linkDirectionalArrowRelPos={0.88}
      linkDirectionalArrowColor={(link) => LINK_STYLE[link.type].color}
      linkCanvasObject={drawLinkLabel}
      linkCanvasObjectMode={() => "after"}
      linkLabel={() => ""}
      linkHoverPrecision={8}
      minZoom={0.35}
      maxZoom={7}
      d3AlphaDecay={0.028}
      d3VelocityDecay={0.32}
      cooldownTicks={160}
      onNodeClick={(node) => onNodeSelect(node)}
      onLinkClick={(link) => onLinkSelect(link)}
      onLinkHover={(link) => setHoveredLinkId(link?.id || null)}
      onBackgroundClick={onClearSelection}
      onEngineStop={() => {
        if (fittedDataRef.current === dataKey) return;
        fittedDataRef.current = dataKey;
        graphRef.current?.zoomToFit(650, GRAPH_FIT_PADDING);
      }}
    />
  );
}
