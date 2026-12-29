export interface StatsSummary {
  count: number;
  median: number | null;
  p95: number | null;
  min: number | null;
  max: number | null;
}

function roundMetric(value: number): number {
  return Math.round(value * 10) / 10;
}

export function quantile(values: readonly number[], fraction: number): number | null {
  if (values.length === 0) return null;
  const sorted = [...values].sort((left, right) => left - right);
  if (sorted.length === 1) return sorted[0];
  const position = fraction * (sorted.length - 1);
  const lower = Math.floor(position);
  const upper = Math.ceil(position);
  if (lower === upper) return sorted[lower];
  return sorted[lower] + (sorted[upper] - sorted[lower]) * (position - lower);
}

export function summarizeValues(values: Iterable<number | null | undefined>): StatsSummary {
  const numbers: number[] = [];
  for (const value of values) {
    if (typeof value === 'number' && Number.isFinite(value)) {
      numbers.push(value);
    }
  }
  if (numbers.length === 0) {
    return { count: 0, median: null, p95: null, min: null, max: null };
  }
  const median = quantile(numbers, 0.5);
  const p95 = quantile(numbers, 0.95);
  return {
    count: numbers.length,
    median: median === null ? null : roundMetric(median),
    p95: p95 === null ? null : roundMetric(p95),
    min: roundMetric(Math.min(...numbers)),
    max: roundMetric(Math.max(...numbers)),
  };
}
