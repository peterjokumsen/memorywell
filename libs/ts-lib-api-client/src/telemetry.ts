export type TelemetryAttributeValue = string | number | boolean;

export interface BrowserTelemetryEvent {
  name: string;
  timestamp: string;
  attributes: Record<string, TelemetryAttributeValue>;
}

declare global {
  interface Window {
    __MEMWELL_TELEMETRY__?: BrowserTelemetryEvent[];
    __MEMWELL_TELEMETRY_ENDPOINT__?: string;
  }
}

const SENSITIVE_KEY_FRAGMENTS = [
  'prompt',
  'token',
  'secret',
  'password',
  'api_key',
  'apikey',
  'authorization',
  'content',
  'body',
  'text',
  'alias',
  'email',
  'phone',
  'author',
  'question',
  'query',
  'transcript',
  'audio',
  'cookie',
];

function randomHex(length: number): string {
  if (typeof globalThis.crypto?.getRandomValues !== 'function') {
    throw new TypeError('Secure browser randomness is unavailable for trace propagation.');
  }
  const bytes = new Uint8Array(Math.ceil(length / 2));
  globalThis.crypto.getRandomValues(bytes);
  let value = '';
  for (const byte of bytes) {
    value += byte.toString(16).padStart(2, '0');
  }
  return value.slice(0, length);
}

/** Creates a W3C traceparent header value (version 00, sampled). */
export function createTraceparent(): string {
  let traceId = randomHex(32);
  while (/^0+$/.test(traceId)) {
    traceId = randomHex(32);
  }
  let spanId = randomHex(16);
  while (/^0+$/.test(spanId)) {
    spanId = randomHex(16);
  }
  return `00-${traceId}-${spanId}-01`;
}

export function isTraceparent(value: string | undefined): boolean {
  return typeof value === 'string' && /^00-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{2}$/.test(value);
}

export function sanitizeTelemetryPath(path: string): string {
  return path
    .split('?')[0]
    .replace(/\/[0-9a-f]{8}-[0-9a-f-]{27,}/gi, '/:id')
    .replace(/\/[0-9a-f]{16,}/gi, '/:id');
}

export function sanitizeTelemetryAttributes(
  attributes: Record<string, unknown>,
): Record<string, TelemetryAttributeValue> {
  const safe: Record<string, TelemetryAttributeValue> = {};
  for (const [key, value] of Object.entries(attributes)) {
    const normalized = key.toLowerCase();
    if (SENSITIVE_KEY_FRAGMENTS.some((fragment) => normalized.includes(fragment))) {
      continue;
    }
    if (typeof value === 'string' || typeof value === 'number' || typeof value === 'boolean') {
      safe[key] = value;
    }
  }
  return safe;
}

/**
 * Records a privacy-safe browser telemetry event. Sends it to a configured
 * beacon endpoint when present, otherwise queues it on the window for local
 * verification. No memory content, prompts, tokens, aliases or personal
 * details are included.
 */
export function emitBrowserTelemetry(name: string, attributes: Record<string, unknown> = {}): void {
  if (typeof window === 'undefined') {
    return;
  }
  const event: BrowserTelemetryEvent = {
    name,
    timestamp: new Date().toISOString(),
    attributes: sanitizeTelemetryAttributes(attributes),
  };
  const queue = (window.__MEMWELL_TELEMETRY__ ??= []);
  queue.push(event);
  if (queue.length > 100) {
    queue.shift();
  }
  const endpoint = window.__MEMWELL_TELEMETRY_ENDPOINT__;
  if (endpoint && typeof navigator !== 'undefined' && typeof navigator.sendBeacon === 'function') {
    try {
      navigator.sendBeacon(endpoint, JSON.stringify(event));
    } catch {
      /* telemetry must never break application behavior */
    }
  }
}
