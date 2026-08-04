/**
 * The Planner's transcript is client state; the mapping it produced is a server
 * draft. Keeping the draft id next to the transcript lets a reload — or the
 * round trip to /agent and back — reopen the same conversation, mapping and
 * graph instead of an empty page.
 *
 * Sessions are kept as a list rather than a single slot so starting a new
 * Crisis Card archives the previous one instead of destroying it.
 */

export const PLANNER_SESSION_STORAGE_KEY = "mis-planner-sessions-v1";

export type PlannerSessionMessage = {
  id: string;
  role: "user" | "assistant";
  content: string;
};

export type PlannerSessionRecord = {
  sessionId: string;
  draftId: string | null;
  contractId: string | null;
  status: string | null;
  title: string;
  updatedAt: string;
  messages: PlannerSessionMessage[];
  /**
   * The pipeline run that was live when this transcript started.
   *
   * A Crisis Card is measured against one Finance baseline, and the server binds
   * the draft to it on confirm. The transcript survives tab switches and new
   * runs, so without this the operator cannot tell whether the chat in front of
   * them belongs to the baseline the dashboard is showing. Older stored sessions
   * have no value here and simply show nothing.
   */
  baselineRunId: string | null;
};

export type PlannerSessionStore = {
  activeSessionId: string | null;
  /** Most recently updated first. */
  sessions: PlannerSessionRecord[];
};

/** Long chats are still cheap to store, but the quota is not worth risking. */
const MAX_STORED_MESSAGES = 80;
const MAX_SESSIONS = 12;
const MAX_TITLE_LENGTH = 70;

const EMPTY_STORE: PlannerSessionStore = { activeSessionId: null, sessions: [] };

export function createPlannerSessionId(): string {
  return `planner-${crypto.randomUUID()}`;
}

export function plannerSessionTitle(
  messages: PlannerSessionMessage[],
  contractId: string | null,
): string {
  const firstUserMessage = messages.find((message) => message.role === "user");
  const source = firstUserMessage?.content.trim() || contractId || "";
  if (!source) return "Phiên chưa có nội dung";
  return source.length > MAX_TITLE_LENGTH
    ? `${source.slice(0, MAX_TITLE_LENGTH).trimEnd()}…`
    : source;
}

function isMessage(value: unknown): value is PlannerSessionMessage {
  if (!value || typeof value !== "object") return false;
  const message = value as Partial<PlannerSessionMessage>;
  return (
    typeof message.id === "string"
    && typeof message.content === "string"
    && (message.role === "user" || message.role === "assistant")
  );
}

function asText(value: unknown): string | null {
  return typeof value === "string" && value ? value : null;
}

function parseRecord(value: unknown): PlannerSessionRecord | null {
  if (!value || typeof value !== "object") return null;
  const record = value as Partial<PlannerSessionRecord>;
  if (typeof record.sessionId !== "string" || !record.sessionId) return null;
  const messages = Array.isArray(record.messages)
    ? record.messages.filter(isMessage)
    : [];
  const contractId = asText(record.contractId);
  return {
    sessionId: record.sessionId,
    draftId: asText(record.draftId),
    contractId,
    status: asText(record.status),
    title: asText(record.title) || plannerSessionTitle(messages, contractId),
    updatedAt: asText(record.updatedAt) || new Date(0).toISOString(),
    messages,
    baselineRunId: asText(record.baselineRunId),
  };
}

export function readPlannerSessions(): PlannerSessionStore {
  if (typeof window === "undefined") return EMPTY_STORE;
  try {
    const raw = window.localStorage.getItem(PLANNER_SESSION_STORAGE_KEY);
    if (!raw) return EMPTY_STORE;
    const parsed = JSON.parse(raw) as Partial<PlannerSessionStore>;
    const sessions = Array.isArray(parsed.sessions)
      ? parsed.sessions
        .map(parseRecord)
        .filter((record): record is PlannerSessionRecord => record !== null)
      : [];
    return { activeSessionId: asText(parsed.activeSessionId), sessions };
  } catch {
    // A corrupt or unreadable entry must never keep the page from loading.
    return EMPTY_STORE;
  }
}

function write(store: PlannerSessionStore): PlannerSessionStore {
  if (typeof window === "undefined") return store;
  try {
    window.localStorage.setItem(
      PLANNER_SESSION_STORAGE_KEY,
      JSON.stringify(store),
    );
  } catch {
    // Private mode or a full quota: the page works, it just will not resume.
  }
  return store;
}

/**
 * Save one session and make it the active one.
 *
 * Null `draftId`, `contractId` and `status` keep whatever is already stored:
 * a transcript restored while the draft fetch was failing, or the moment right
 * after switching sessions, must not erase the link to that draft.
 */
export function upsertPlannerSession(
  record: PlannerSessionRecord,
): PlannerSessionStore {
  const store = readPlannerSessions();
  const previous = store.sessions.find(
    (session) => session.sessionId === record.sessionId,
  );
  const merged: PlannerSessionRecord = {
    ...record,
    draftId: record.draftId ?? previous?.draftId ?? null,
    contractId: record.contractId ?? previous?.contractId ?? null,
    status: record.status ?? previous?.status ?? null,
    // Stamped once, when the transcript begins. A later run must not silently
    // re-label an existing conversation as belonging to it.
    baselineRunId: previous?.baselineRunId ?? record.baselineRunId ?? null,
    messages: record.messages.slice(-MAX_STORED_MESSAGES),
  };
  const sessions = [
    merged,
    ...store.sessions.filter((session) => session.sessionId !== record.sessionId),
  ].slice(0, MAX_SESSIONS);
  return write({ activeSessionId: record.sessionId, sessions });
}

export function setActivePlannerSession(sessionId: string | null): PlannerSessionStore {
  const store = readPlannerSessions();
  return write({ ...store, activeSessionId: sessionId });
}

/** Drop one archived session; used when its draft no longer exists server-side. */
export function forgetPlannerSession(sessionId: string): PlannerSessionStore {
  const store = readPlannerSessions();
  return write({
    activeSessionId: store.activeSessionId === sessionId ? null : store.activeSessionId,
    sessions: store.sessions.filter((session) => session.sessionId !== sessionId),
  });
}
