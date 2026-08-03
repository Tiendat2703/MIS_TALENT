const configuredApiUrl = process.env.NEXT_PUBLIC_API_URL?.trim();

function normalizeApiBaseUrl(value: string | undefined): string {
  if (!value) return "";

  try {
    const url = new URL(value);
    // 0.0.0.0 is a bind address, not a destination browsers should call.
    // Keep the existing env value intact while routing local requests to the
    // same backend through a valid loopback address.
    if (url.hostname === "0.0.0.0") url.hostname = "127.0.0.1";
    return url.toString().replace(/\/+$/, "");
  } catch {
    return value.replace(/\/+$/, "");
  }
}

export const API_BASE_URL = normalizeApiBaseUrl(configuredApiUrl);

export const API_REQUEST_HEADERS = {
  "ngrok-skip-browser-warning": "true",
} as const;

export function apiUrl(path: string): string {
  if (!API_BASE_URL) {
    throw new Error("Thiếu cấu hình NEXT_PUBLIC_API_URL.");
  }

  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  return `${API_BASE_URL}${normalizedPath}`;
}
