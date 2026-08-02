/**
 * Numeric values embedded in Decision reasons. Identifiers such as RR-007 and
 * BANKPROD-003 are deliberately excluded because their digits are labels, not
 * business measurements.
 */
export const NUMBER_TOKEN = /(?<![A-Za-z0-9-])-?\d[\d.,]*%?/g;

function numericCore(raw: string): { core: string; negative: boolean; percent: boolean } {
  const percent = raw.endsWith("%");
  const withoutPercent = percent ? raw.slice(0, -1) : raw;
  const negative = withoutPercent.startsWith("-");
  return {
    core: (negative ? withoutPercent.slice(1) : withoutPercent).replace(/[.,]+$/, ""),
    negative,
    percent,
  };
}

/**
 * Convert locale-specific spellings of one number to a stable comparison key.
 *
 * Examples:
 * - 4.200.000.000 and 4200000000.0 -> 4200000000
 * - 24,5% and 24.5% -> 24.5%
 */
export function normalizeNumericToken(raw: string): string {
  const { core, negative, percent } = numericCore(raw);
  const sign = negative ? "-" : "";
  if (!core) return percent ? "%" : "";
  if (/^\d+$/.test(core)) return `${sign}${core.replace(/^0+(?=\d)/, "")}${percent ? "%" : ""}`;

  const separators = [...core.matchAll(/[.,]/g)];
  if (separators.length === 0) return `${core}${percent ? "%" : ""}`;

  const parts = core.split(/[.,]/);
  const lastPart = parts.at(-1) ?? "";
  const onlyOneSeparatorKind = !core.includes(".") || !core.includes(",");
  const groupedThousands = (
    parts.length > 2
    && parts.slice(1).every((part) => part.length === 3)
  ) || (
    parts.length === 2
    && parts[0] !== "0"
    && lastPart.length === 3
  );

  let normalized: string;
  if (onlyOneSeparatorKind && groupedThousands) {
    normalized = parts.join("");
  } else {
    // In a mixed spelling such as 1,600,000,000.0, the final short group is
    // the decimal fraction; everything before it is grouping punctuation.
    const decimalDigits = lastPart.length <= 2 ? lastPart : "";
    if (decimalDigits) {
      const integerDigits = parts.slice(0, -1).join("").replace(/^0+(?=\d)/, "") || "0";
      const trimmedFraction = decimalDigits.replace(/0+$/, "");
      normalized = trimmedFraction ? `${integerDigits}.${trimmedFraction}` : integerDigits;
    } else {
      normalized = parts.join("").replace(/^0+(?=\d)/, "");
    }
  }

  return `${sign}${normalized}${percent ? "%" : ""}`;
}

export function numericTokens(texts: string[]): Set<string> {
  const found = new Set<string>();
  for (const text of texts) {
    for (const match of text.matchAll(NUMBER_TOKEN)) {
      found.add(normalizeNumericToken(match[0]));
    }
  }
  return found;
}

function groupedVietnameseInteger(value: string): string {
  return value.replace(/\B(?=(\d{3})+(?!\d))/g, ".");
}

function formatNumericToken(raw: string, source: string, offset: number): string {
  const normalized = normalizeNumericToken(raw);
  const trailingPunctuation = raw.match(/[.,]+$/)?.[0] ?? "";
  const isPercent = normalized.endsWith("%");
  const signedCore = isPercent ? normalized.slice(0, -1) : normalized;
  const negative = signedCore.startsWith("-");
  const core = negative ? signedCore.slice(1) : signedCore;
  const sign = negative ? "-" : "";

  if (isPercent) return `${sign}${core.replace(".", ",")}%${trailingPunctuation}`;
  if (!/^\d+(?:\.\d+)?$/.test(core)) return raw;

  const [integer, fraction] = core.split(".");
  const isMoneyAmount = !fraction && integer.length >= 7;
  const formatted = isMoneyAmount
    ? groupedVietnameseInteger(integer)
    : fraction
      ? `${integer},${fraction}`
      : integer;
  const tail = source.slice(offset + raw.length);
  const alreadyHasCurrency = /^\s*(?:VND|VNĐ|đồng)\b/i.test(tail);
  const currency = isMoneyAmount && !alreadyHasCurrency ? " VND" : "";
  return `${sign}${formatted}${currency}${trailingPunctuation}`;
}

/** Make model-authored prose readable without changing its business meaning. */
export function presentDecisionReason(reason: string): string {
  const businessText = reason
    .replace(/thiếu\s+reference_date\b/gi, "chưa có mốc ngày đối chiếu tiến độ")
    .replace(/\breference_date\b/gi, "mốc ngày đối chiếu tiến độ");

  return businessText.replace(
    NUMBER_TOKEN,
    (raw, offset: number) => formatNumericToken(raw, businessText, offset),
  );
}

export function splitReasonConclusion(reason: string): {
  conclusion: string;
  evidence: string | null;
} {
  const arrowIndex = reason.indexOf("→");
  if (arrowIndex < 0) return { conclusion: reason, evidence: null };
  const evidence = reason.slice(0, arrowIndex).trim().replace(/[;,.]+$/, "");
  const conclusion = reason.slice(arrowIndex + 1).trim();
  if (!evidence || !conclusion) return { conclusion: reason, evidence: null };
  return { conclusion, evidence };
}
