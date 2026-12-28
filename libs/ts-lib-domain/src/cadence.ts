import type { Cadence, Contributor, ContributorCadenceMap } from './models';

const CADENCE_VALUES: readonly Cadence[] = ['none', 'special-occasions', 'monthly', 'weekly'];
const WILDCARD_CADENCE_KEY = '*';

export interface CadenceOption {
  value: Cadence;
  label: string;
  description: string;
}

export const CADENCE_OPTIONS: readonly CadenceOption[] = [
  {
    value: 'weekly',
    label: 'Weekly',
    description: 'A gentle prompt once a week',
  },
  {
    value: 'monthly',
    label: 'Monthly',
    description: 'One thoughtful reflection each month',
  },
  {
    value: 'special-occasions',
    label: 'Special Occasions',
    description: 'Birthdays, holidays, and key milestones',
  },
  {
    value: 'none',
    label: 'Paused',
    description: 'No scheduled prompts (contribute anytime)',
  },
];

export function formatCadenceLabel(cadence: Cadence | undefined): string {
  if (!cadence) return '';
  return CADENCE_OPTIONS.find((opt) => opt.value === cadence)?.label ?? cadence;
}

export function normalizeCadence(value: unknown): Cadence | null {
  return typeof value === 'string' && CADENCE_VALUES.includes(value as Cadence)
    ? (value as Cadence)
    : null;
}

/** Normalize stored/legacy cadence input into the canonical per-chronicle map. */
export function normalizeCadenceMap(value: unknown): ContributorCadenceMap {
  if (typeof value === 'string') {
    const cadence = normalizeCadence(value);
    return cadence ? { [WILDCARD_CADENCE_KEY]: cadence } : {};
  }
  if (!value || typeof value !== 'object' || Array.isArray(value)) {
    return {};
  }
  const cadences: ContributorCadenceMap = {};
  for (const [chronicleId, candidate] of Object.entries(value)) {
    const cadence = normalizeCadence(candidate);
    if (cadence) cadences[chronicleId] = cadence;
  }
  return cadences;
}

/** Resolve cadence for one chronicle with wildcard, legacy and default fallback. */
export function cadenceForChronicle(
  contributor:
    | (Pick<Contributor, 'cadence'> & { promptCadence?: unknown })
    | { cadence?: unknown; promptCadence?: unknown }
    | null
    | undefined,
  chronicleId?: string | null,
): Cadence {
  const doc = contributor && typeof contributor === 'object' ? contributor : undefined;
  const cadences = normalizeCadenceMap(doc?.promptCadence);
  if (chronicleId && cadences[chronicleId]) return cadences[chronicleId];
  if (cadences[WILDCARD_CADENCE_KEY]) return cadences[WILDCARD_CADENCE_KEY];
  return normalizeCadence(doc?.cadence) ?? 'monthly';
}

/** Merge one chronicle's cadence while preserving every other chronicle entry. */
export function withCadence(
  current: unknown,
  chronicleId: string | null | undefined,
  cadence: Cadence,
): ContributorCadenceMap {
  const cadences = normalizeCadenceMap(current);
  const key = chronicleId?.trim();
  if (key) {
    cadences[key] = cadence;
  }
  return cadences;
}

export function isValidAlias(alias: string): boolean {
  const trimmed = alias.trim();
  return trimmed.length >= 1 && trimmed.length <= 60;
}
