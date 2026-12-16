export class ApiError extends Error {
  constructor(
    public readonly status: number,
    message: string,
    public readonly body?: unknown,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

export interface ApiClientConfig {
  baseUrl?: string;
  fetchImpl?: typeof fetch;
  getHeaders?: () => Record<string, string>;
}

export async function apiFetch(
  path: string,
  init: RequestInit = {},
  config: ApiClientConfig = {},
): Promise<Response> {
  const fetchFn = config.fetchImpl ?? fetch;
  const baseUrl = config.baseUrl ?? "";
  const extraHeaders = config.getHeaders ? config.getHeaders() : {};
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...extraHeaders,
    ...((init.headers as Record<string, string> | undefined) ?? {}),
  };

  return fetchFn(`${baseUrl}${path}`, {
    ...init,
    credentials: init.credentials ?? "include",
    headers,
  });
}

export async function apiJson<T>(
  path: string,
  init: RequestInit = {},
  config: ApiClientConfig = {},
): Promise<T> {
  const res = await apiFetch(path, init, config);
  if (!res.ok) {
    let body: unknown;
    try {
      body = await res.json();
    } catch {
      body = await res.text().catch(() => undefined);
    }
    throw new ApiError(res.status, `BFF request failed (${res.status}): ${path}`, body);
  }
  if (res.status === 204) {
    return undefined as T;
  }
  return (await res.json()) as T;
}
