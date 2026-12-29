import {
  createTraceparent,
  emitBrowserTelemetry,
  isTraceparent,
  sanitizeTelemetryPath,
} from './telemetry';

export const NETWORK_ERROR_MESSAGE =
  'We could not reach the service. Please check your connection and try again.';

const DEFAULT_ERROR_MESSAGE = 'We could not complete that request. Please try again.';

/** Maps HTTP/network statuses to copy that is safe to show to end users. */
export function friendlyMessageForStatus(status: number): string {
  if (status === 0) return NETWORK_ERROR_MESSAGE;
  if (status === 400 || status === 422) {
    return 'Some of the details look incorrect. Please check them and try again.';
  }
  if (status === 401) return 'Your session has expired. Please sign in again to continue.';
  if (status === 403) return 'You do not have permission to do that.';
  if (status === 404) {
    return 'We could not find what you were looking for. It may have been moved or removed.';
  }
  if (status === 408) return 'The request took too long. Please try again.';
  if (status === 409) {
    return 'That change conflicts with existing information. Please refresh and try again.';
  }
  if (status === 429) return 'Too many requests. Please wait a moment and try again.';
  if (status >= 500) return 'Something went wrong on our end. Please try again in a moment.';
  return DEFAULT_ERROR_MESSAGE;
}

export interface ApiErrorOptions {
  path?: string;
  technicalMessage?: string;
  cause?: unknown;
}

/** Error carrying a client-friendly message plus technical diagnostics in metadata. */
export class ApiError extends Error {
  readonly path?: string;
  readonly technicalMessage: string;

  constructor(
    public readonly status: number,
    message: string,
    public readonly body?: unknown,
    options: ApiErrorOptions = {},
  ) {
    super(message, options.cause !== undefined ? { cause: options.cause } : undefined);
    this.name = 'ApiError';
    this.path = options.path;
    this.technicalMessage = options.technicalMessage ?? message;
  }
}

/** An error whose message is intentionally safe to display to end users. */
export class UserFacingError extends Error {
  constructor(message: string, options?: { cause?: unknown }) {
    super(message, options);
    this.name = 'UserFacingError';
  }
}

/**
 * Returns a client-friendly message for known errors, or the supplied
 * operation-specific fallback. Raw error messages are never returned.
 */
export function toUserFacingMessage(err: unknown, fallback: string): string {
  if (err instanceof ApiError || err instanceof UserFacingError) {
    return err.message || fallback;
  }
  // Bundle boundaries can produce a second copy of the error classes, so
  // recognise their explicit safe names without trusting arbitrary Errors.
  if (
    err instanceof Error &&
    (err.name === 'ApiError' || err.name === 'UserFacingError') &&
    err.message
  ) {
    return err.message;
  }
  return fallback;
}

export interface ApiClientConfig {
  baseUrl?: string;
  fetchImpl?: typeof fetch;
  getHeaders?: () => Record<string, string>;
}

interface MemoryWellRuntimeConfig {
  apiBaseUrl?: string;
  auth?: {
    authority: string;
    clientId: string;
    redirectUri?: string;
    postLogoutRedirectUri?: string;
    scopes?: string[];
    discoveryUrl?: string;
    resource?: string;
    audience?: string;
  };
}

let defaultHeadersProvider: (() => Record<string, string>) | null = null;

/** Registers an in-memory auth header provider (never logs or persists tokens here). */
export function setDefaultRequestHeadersProvider(
  provider: (() => Record<string, string>) | null,
): void {
  defaultHeadersProvider = provider;
}

export function getRuntimeConfig(): MemoryWellRuntimeConfig {
  const runtime = (globalThis as { __MEMORYWELL_CONFIG__?: unknown }).__MEMORYWELL_CONFIG__;
  if (runtime && typeof runtime === 'object' && !Array.isArray(runtime)) {
    return runtime as MemoryWellRuntimeConfig;
  }
  if (typeof document !== 'undefined') {
    const meta = document.querySelector?.('meta[name="memorywell-config"]');
    const raw = meta?.getAttribute('content');
    if (raw) {
      try {
        const parsed = JSON.parse(raw) as unknown;
        if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
          return parsed as MemoryWellRuntimeConfig;
        }
      } catch {
        return {};
      }
    }
  }
  return {};
}

export function resolveApiBaseUrl(explicit?: string): string {
  if (explicit !== undefined) return explicit.replace(/\/$/, '');
  const configured = getRuntimeConfig().apiBaseUrl;
  return typeof configured === 'string' ? configured.trim().replace(/\/$/, '') : '';
}

export async function apiFetch(
  path: string,
  init: RequestInit = {},
  config: ApiClientConfig = {},
): Promise<Response> {
  const fetchFn = config.fetchImpl ?? fetch;
  const baseUrl = resolveApiBaseUrl(config.baseUrl);
  const authHeaders = defaultHeadersProvider ? defaultHeadersProvider() : {};
  const extraHeaders = config.getHeaders ? config.getHeaders() : {};
  const isFormData = typeof FormData !== 'undefined' && init.body instanceof FormData;
  const headers: Record<string, string> = {
    ...(isFormData ? {} : { 'Content-Type': 'application/json' }),
    ...authHeaders,
    ...extraHeaders,
    ...(init.headers as Record<string, string> | undefined),
  };
  if (!isTraceparent(headers['traceparent'])) {
    headers['traceparent'] = createTraceparent();
  }
  const method = (init.method ?? 'GET').toUpperCase();
  const safePath = sanitizeTelemetryPath(path);
  const startedAt = Date.now();
  try {
    const response = await fetchFn(`${baseUrl}${path}`, {
      ...init,
      credentials: init.credentials ?? 'include',
      headers,
    });
    emitBrowserTelemetry('http.client', {
      method,
      path: safePath,
      status: response.status,
      duration_ms: Date.now() - startedAt,
    });
    return response;
  } catch (error) {
    emitBrowserTelemetry('http.client.error', {
      method,
      path: safePath,
      status: 0,
      duration_ms: Date.now() - startedAt,
    });
    throw error;
  }
}

export async function apiJson<T>(
  path: string,
  init: RequestInit = {},
  config: ApiClientConfig = {},
): Promise<T> {
  let res: Response;
  try {
    res = await apiFetch(path, init, config);
  } catch (err) {
    const technicalMessage = `BFF request failed (network): ${path}`;
    console.error(technicalMessage, { status: 0, path, detail: err });
    throw new ApiError(0, friendlyMessageForStatus(0), undefined, {
      path,
      technicalMessage,
      cause: err,
    });
  }

  if (!res.ok) {
    let body: unknown;
    try {
      body = await res.json();
    } catch {
      body = await res.text().catch(() => undefined);
    }
    const technicalMessage = `BFF request failed (${res.status}): ${path}`;
    console.error(technicalMessage, { status: res.status, path, detail: body });
    throw new ApiError(res.status, friendlyMessageForStatus(res.status), body, {
      path,
      technicalMessage,
    });
  }
  if (res.status === 204) {
    return undefined as T;
  }
  return (await res.json()) as T;
}
