export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

/** Call the Quaywatch API. Signed out (401) sends the browser to the login page. */
export async function api<T = unknown>(path: string, method = "GET", body?: unknown): Promise<T> {
  const res = await fetch(path, {
    method,
    credentials: "same-origin",
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (res.status === 401) {
    window.location.href = "/login?next=" + encodeURIComponent(window.location.pathname + window.location.hash);
    throw new ApiError(401, "sign-in required");
  }
  const text = await res.text();
  let data: unknown = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = null;
  }
  if (res.status === 403 && data && typeof data === "object" && (data as { mfa_setup?: unknown }).mfa_setup) {
    // two-factor authentication is required but not set up yet: the account page does that
    window.location.href = "#/account";
    throw new ApiError(403, "two-factor setup required");
  }
  if (!res.ok) {
    const detail = data && typeof data === "object" && "detail" in data ? String((data as { detail: unknown }).detail) : res.statusText;
    throw new ApiError(res.status, detail || `HTTP ${res.status}`);
  }
  return data as T;
}
