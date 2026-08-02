import neo4j, {
  type Driver,
  type Node as Neo4jNode,
  type Relationship as Neo4jRelationship,
} from "neo4j-driver";

import type {
  CalculationGraphLink,
  CalculationGraphNode,
  CalculationGraphResponse,
  CalculationNodeType,
  CalculationRelationType,
} from "@/lib/graph-types";

export const dynamic = "force-dynamic";
export const runtime = "nodejs";

const NODE_TYPES = new Set<CalculationNodeType>([
  "CONTRACT",
  "INPUT",
  "METRIC",
  "EVIDENCE",
  "RISK_RULE",
  "BANK_PRODUCT",
  "DECISION",
  "PORTFOLIO",
]);

const RELATION_TYPES = new Set<CalculationRelationType>([
  "BELONGS_TO",
  "HAS_INPUT",
  "HAS_METRIC",
  "INPUT_TO",
  "EVALUATED_BY",
  "EXPLAINS",
  "MATCHES_PRODUCT",
  "INFORMS",
  "HAS_DECISION",
]);

const GRAPH_QUERY = `
  MATCH (graph:CalculationGraph)
  WHERE ($graph_id IS NULL OR graph.graph_id = $graph_id)
    AND (
      $contract_id IS NULL OR EXISTS {
        MATCH (graph)-[:CONTAINS]->(contract:CalculationNode)
        WHERE contract.node_type = 'CONTRACT'
          AND contract.scope_id = $contract_id
      }
    )
  WITH graph
  ORDER BY graph.updated_at DESC
  LIMIT 1
  MATCH (graph)-[:CONTAINS]->(node:CalculationNode)
  OPTIONAL MATCH (node)-[relationship]->(target:CalculationNode)
  WHERE target.graph_id = graph.graph_id
  RETURN graph.graph_id AS graph_id,
         graph.baseline_session_id AS baseline_session_id,
         graph.status AS graph_status,
         node,
         labels(node) AS node_labels,
         relationship,
         target,
         CASE
           WHEN target IS NULL THEN []
           ELSE labels(target)
         END AS target_labels
  ORDER BY node.node_id
`;

class Neo4jConfigurationError extends Error {}

declare global {
  var __finwiseNeo4jDriver: Driver | undefined;
}

// The driver rejects anything else, and Aura's console shows an https:// URL
// that looks copy-pasteable but is not a Bolt endpoint.
const BOLT_SCHEMES = [
  "neo4j+s",
  "neo4j+ssc",
  "neo4j",
  "bolt+s",
  "bolt+ssc",
  "bolt",
];

function requiredEnvironment(name: string): string {
  const value = process.env[name]?.trim();
  if (!value) {
    throw new Neo4jConfigurationError(
      `Thiếu biến môi trường ${name}. Hãy đặt NEO4J_URI, NEO4J_USERNAME, ` +
        "NEO4J_PASSWORD và NEO4J_DATABASE cho môi trường đang chạy.",
    );
  }
  return value;
}

function requiredBoltUri(): string {
  const value = requiredEnvironment("NEO4J_URI");
  const scheme = value.split("://", 1)[0].toLowerCase();
  if (!BOLT_SCHEMES.includes(scheme)) {
    throw new Neo4jConfigurationError(
      `NEO4J_URI dùng scheme "${scheme}" mà driver không hỗ trợ. Dùng địa chỉ ` +
        `Bolt của Aura, ví dụ neo4j+s://<instance>.databases.neo4j.io ` +
        `(scheme hợp lệ: ${BOLT_SCHEMES.join(", ")}).`,
    );
  }
  return value;
}

function getDriver(): Driver {
  if (globalThis.__finwiseNeo4jDriver) {
    return globalThis.__finwiseNeo4jDriver;
  }

  const driver = neo4j.driver(
    requiredBoltUri(),
    neo4j.auth.basic(
      requiredEnvironment("NEO4J_USERNAME"),
      requiredEnvironment("NEO4J_PASSWORD"),
    ),
    {
      connectionTimeout: 10_000,
      maxConnectionPoolSize: 12,
      maxTransactionRetryTime: 8_000,
      userAgent: "finwise-calculation-graph/1.0",
    },
  );

  globalThis.__finwiseNeo4jDriver = driver;
  return driver;
}

function asNumber(value: unknown): number {
  if (neo4j.isInt(value)) {
    return value.inSafeRange() ? value.toNumber() : Number(value.toString());
  }
  return Number(value);
}

function parseStoredValue(value: unknown): unknown {
  if (typeof value !== "string") {
    return value ?? null;
  }
  try {
    return JSON.parse(value);
  } catch {
    return value;
  }
}

function normalizeNodeType(
  value: unknown,
  labels: string[],
): CalculationNodeType {
  const candidate = String(value || "").toUpperCase() as CalculationNodeType;
  if (NODE_TYPES.has(candidate)) {
    return candidate;
  }

  const labelMap: Record<string, CalculationNodeType> = {
    Contract: "CONTRACT",
    TeamInput: "INPUT",
    Metric: "METRIC",
    Evidence: "EVIDENCE",
    RiskRule: "RISK_RULE",
    BankProduct: "BANK_PRODUCT",
    Decision: "DECISION",
    Portfolio: "PORTFOLIO",
  };
  const type = labels.map((label) => labelMap[label]).find(Boolean);
  if (!type) {
    throw new Error("Calculation node has no supported semantic type");
  }
  return type;
}

function fallbackDisplayLabel(
  type: CalculationNodeType,
  scopeId: string,
  displayName: string,
): string {
  if (type === "CONTRACT") return `Contract ${scopeId}`;
  if (type === "PORTFOLIO") return `Portfolio ${scopeId}`;
  if (type === "DECISION") return `Decision ${scopeId}`;
  return displayName;
}

function serializeNode(
  node: Neo4jNode,
  labels: string[],
): CalculationGraphNode {
  const properties = node.properties;
  const type = normalizeNodeType(properties.node_type, labels);
  const scopeId = String(properties.scope_id || "");
  const displayName = String(
    properties.display_name || properties.canonical_key || properties.node_id,
  );

  return {
    id: String(properties.node_id),
    type,
    labels,
    displayLabel: String(
      properties.display_label ||
        fallbackDisplayLabel(type, scopeId, displayName),
    ),
    displayName,
    canonicalKey: String(properties.canonical_key || ""),
    scopeId,
    scopeType: String(properties.scope_type || ""),
    contractId: properties.contract_id
      ? String(properties.contract_id)
      : null,
    sourceStage: properties.source_stage
      ? String(properties.source_stage)
      : null,
    sourcePath: properties.source_json_path
      ? String(properties.source_json_path)
      : null,
    unit: properties.unit ? String(properties.unit) : null,
    formulaId: properties.formula_id
      ? String(properties.formula_id)
      : null,
    value: parseStoredValue(properties.value_json),
  };
}

function serializeLink(
  relationship: Neo4jRelationship,
  sourceId: string,
  targetId: string,
): CalculationGraphLink | null {
  const type = relationship.type as CalculationRelationType;
  if (!RELATION_TYPES.has(type)) {
    return null;
  }
  const properties = relationship.properties;
  return {
    id: String(properties.edge_id || `${sourceId}:${type}:${targetId}`),
    source: sourceId,
    target: targetId,
    type,
    formulaId: properties.formula_id
      ? String(properties.formula_id)
      : null,
    sourceStage: properties.source_stage
      ? String(properties.source_stage)
      : null,
    sourcePath: properties.source_json_path
      ? String(properties.source_json_path)
      : null,
  };
}

export async function GET(request: Request): Promise<Response> {
  const searchParams = new URL(request.url).searchParams;
  const graphId = searchParams.get("graphId")?.trim() || null;
  const requestedContractId =
    searchParams.get("contractId")?.trim() || null;

  try {
    const session = getDriver().session({
      database: requiredEnvironment("NEO4J_DATABASE"),
      defaultAccessMode: neo4j.session.READ,
    });

    try {
      const result = await session.executeRead((transaction) =>
        transaction.run(GRAPH_QUERY, {
          graph_id: graphId,
          contract_id: requestedContractId,
        }),
      );

      if (result.records.length === 0) {
        return Response.json(
          {
            error: requestedContractId
              ? `Chưa có calculation graph cho hợp đồng ${requestedContractId}. Hãy chạy đủ Finance, Risk và Decision trước.`
              : "Không tìm thấy calculation graph trong Neo4j.",
          },
          { status: 404 },
        );
      }

      const nodes = new Map<string, CalculationGraphNode>();
      const links = new Map<string, CalculationGraphLink>();

      for (const record of result.records) {
        const node = serializeNode(
          record.get("node") as Neo4jNode,
          record.get("node_labels") as string[],
        );
        nodes.set(node.id, node);

        const target = record.get("target") as Neo4jNode | null;
        const relationship = record.get(
          "relationship",
        ) as Neo4jRelationship | null;
        if (!target || !relationship) continue;

        const targetNode = serializeNode(
          target,
          record.get("target_labels") as string[],
        );
        nodes.set(targetNode.id, targetNode);

        const link = serializeLink(relationship, node.id, targetNode.id);
        if (link) links.set(link.id, link);
      }

      const first = result.records[0];
      const allNodes = Array.from(nodes.values());
      const contracts = allNodes
        .filter((node) => node.type === "CONTRACT")
        .map((node) => ({ id: node.scopeId, label: node.displayLabel }))
        .sort((left, right) => left.id.localeCompare(right.id));
      const selectedContractId = requestedContractId
        ? contracts.some((contract) => contract.id === requestedContractId)
          ? requestedContractId
          : null
        : contracts[0]?.id || null;
      if (requestedContractId && !selectedContractId) {
        return Response.json(
          {
            error: `Không tìm thấy calculation graph cho hợp đồng ${requestedContractId}. Hãy chạy đủ Finance, Risk và Decision trước.`,
          },
          { status: 404 },
        );
      }
      const visibleNodes = selectedContractId
        ? allNodes.filter(
            (node) =>
              node.scopeType === "CONTRACT" &&
              (node.scopeId === selectedContractId ||
                node.contractId === selectedContractId),
          )
        : allNodes;
      const visibleNodeIds = new Set(visibleNodes.map((node) => node.id));
      const visibleLinks = Array.from(links.values()).filter(
        (link) =>
          visibleNodeIds.has(String(link.source)) &&
          visibleNodeIds.has(String(link.target)),
      );

      const response: CalculationGraphResponse = {
        graph: {
          id: String(first.get("graph_id")),
          baselineSessionId: asNumber(first.get("baseline_session_id")),
          status: String(first.get("graph_status") || "UNKNOWN"),
        },
        contracts,
        selectedContractId,
        nodes: visibleNodes,
        links: visibleLinks,
      };

      return Response.json(response, {
        headers: {
          "Cache-Control": "no-store",
        },
      });
    } finally {
      await session.close();
    }
  } catch (error) {
    if (error instanceof Neo4jConfigurationError) {
      console.error("Neo4j configuration error:", error.message);
      return Response.json({ error: error.message }, { status: 503 });
    }

    console.error(
      "Neo4j graph query failed:",
      error instanceof Error ? error.message : "Unknown error",
    );
    return Response.json(
      {
        error:
          "Không thể đọc calculation graph từ Neo4j. Kiểm tra kết nối và thử lại.",
      },
      { status: 502 },
    );
  }
}
