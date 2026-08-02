import type {
  CalculationGraphLink,
  CalculationRelationType,
} from "@/lib/graph-types";

/**
 * Edges a value actually travels along.
 *
 * The rest of the graph is containment — a contract *has* an input, a portfolio
 * *owns* a metric — and following those would spill the impact zone across the
 * whole contract the moment any one field moves. The backend's own
 * `graph_impact` walks the same dataflow subset, so the picture matches the
 * `impacted_keys` recorded in the scenario envelope.
 */
const PROPAGATING: ReadonlySet<CalculationRelationType> = new Set([
  "INPUT_TO",
  "EVALUATED_BY",
  "INFORMS",
  "HAS_DECISION",
  "MATCHES_PRODUCT",
]);

/** Deepest ring drawn; past this the shading is indistinguishable anyway. */
export const MAX_IMPACT_DEPTH = 6;

function endpointId(endpoint: CalculationGraphLink["source"]): string {
  return typeof endpoint === "string" ? endpoint : endpoint?.id || "";
}

/**
 * Distance in dataflow hops from the nodes a Crisis Card moves.
 *
 * Highlights only mark the fields the card targets, which is one or two dots on
 * a graph of seventy-five. What a reader needs to see is how far the change
 * travels, so this walks forward and returns depth 0 for the changed fields and
 * 1, 2, 3… for everything they reach. Breadth-first, so each node keeps its
 * shortest path and the shading reads as distance rather than discovery order.
 */
export function impactDepths(
  seedIds: Iterable<string>,
  links: CalculationGraphLink[],
): Map<string, number> {
  const depths = new Map<string, number>();
  let frontier: string[] = [];
  for (const id of seedIds) {
    if (depths.has(id)) continue;
    depths.set(id, 0);
    frontier.push(id);
  }
  if (frontier.length === 0) return depths;

  const outgoing = new Map<string, string[]>();
  for (const link of links) {
    if (!PROPAGATING.has(link.type)) continue;
    const from = endpointId(link.source);
    const to = endpointId(link.target);
    if (!from || !to) continue;
    const bucket = outgoing.get(from);
    if (bucket) bucket.push(to);
    else outgoing.set(from, [to]);
  }

  for (let depth = 1; depth <= MAX_IMPACT_DEPTH && frontier.length; depth += 1) {
    const next: string[] = [];
    for (const id of frontier) {
      for (const target of outgoing.get(id) || []) {
        if (depths.has(target)) continue;
        depths.set(target, depth);
        next.push(target);
      }
    }
    frontier = next;
  }
  return depths;
}

/** Amber at the source, cooling as the change travels. */
export function impactRingColor(depth: number): string {
  if (depth <= 0) return "#fbbf24";
  if (depth === 1) return "#fb923c";
  if (depth === 2) return "#f87171";
  if (depth === 3) return "#f472b6";
  return "#c084fc";
}

/** Rings fade with distance so the origin stays the loudest thing on screen. */
export function impactRingAlpha(depth: number): number {
  return Math.max(0.22, 0.9 - depth * 0.14);
}

export function impactDepthLabel(depth: number): string {
  if (depth <= 0) return "Nguồn thay đổi";
  return `Lan cấp ${depth}`;
}


/**
 * The edges the change actually travels along.
 *
 * A zone drawn only on nodes barely reads: the link mesh stays at full
 * brightness on top and the picture looks unchanged. These are the hops that
 * carry the impact — source and target both in the zone, and the target strictly
 * deeper — so lighting them up draws the path instead of a scatter of dots.
 */
export function impactFlowLinkIds(
  depths: Map<string, number>,
  links: CalculationGraphLink[],
): Set<string> {
  const flow = new Set<string>();
  if (depths.size === 0) return flow;
  for (const link of links) {
    if (!PROPAGATING.has(link.type)) continue;
    const from = depths.get(endpointId(link.source));
    const to = depths.get(endpointId(link.target));
    if (from === undefined || to === undefined) continue;
    if (to > from) flow.add(link.id);
  }
  return flow;
}
