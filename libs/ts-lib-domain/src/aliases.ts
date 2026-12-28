import { cadenceForChronicle, normalizeCadenceMap } from './cadence';
import type { Contributor, ContributorDisplayAlias } from './models';

/** Stored or legacy input accepted by alias helpers. */
export type ContributorDisplayAliasInput = ContributorDisplayAlias | string | undefined;

/**
 * Key used for aliases that came from legacy plain-string documents. Keeping
 * them under a reserved key lets a chronicle-specific alias override the
 * fallback without renaming the contributor in every chronicle.
 */
export const LEGACY_DISPLAY_ALIAS_KEY = '*';

/**
 * Normalise a stored `displayAlias` value to the canonical per-chronicle map.
 * Legacy plain strings are kept as a fallback under
 * {@link LEGACY_DISPLAY_ALIAS_KEY}.
 */
export function normalizeDisplayAlias(value: unknown): ContributorDisplayAlias {
  if (typeof value === 'string') {
    const alias = value.trim();
    return alias ? { [LEGACY_DISPLAY_ALIAS_KEY]: alias } : {};
  }
  if (!value || typeof value !== 'object' || Array.isArray(value)) {
    return {};
  }
  const aliases: ContributorDisplayAlias = {};
  for (const [chronicleId, alias] of Object.entries(value)) {
    if (typeof alias === 'string' && alias.trim()) {
      aliases[chronicleId] = alias;
    }
  }
  return aliases;
}

/** Normalise an untyped BFF contributor document into the domain model. */
export function normalizeContributor(value: unknown): Contributor {
  const doc =
    value && typeof value === 'object' && !Array.isArray(value)
      ? (value as Record<string, unknown>)
      : {};
  const promptCadence = normalizeCadenceMap(doc['promptCadence']);
  return {
    ...(doc as unknown as Contributor),
    displayAlias: normalizeDisplayAlias(doc['displayAlias']),
    promptCadence,
    cadence: cadenceForChronicle({
      cadence: doc['cadence'],
      promptCadence,
    }),
  };
}

/** Read the alias in force for one chronicle from a displayAlias value. */
export function aliasForChronicle(
  current: ContributorDisplayAliasInput,
  chronicleId?: string,
): string | undefined {
  const aliases = normalizeDisplayAlias(current);
  if (chronicleId && aliases[chronicleId]) {
    return aliases[chronicleId];
  }
  return aliases[LEGACY_DISPLAY_ALIAS_KEY];
}

/**
 * Merge a new alias for one chronicle into the canonical per-chronicle map,
 * preserving every other chronicle's alias.
 */
export function withAlias(
  current: ContributorDisplayAliasInput,
  chronicleId: string | undefined,
  alias: string,
): ContributorDisplayAlias {
  const key = chronicleId || LEGACY_DISPLAY_ALIAS_KEY;
  return { ...normalizeDisplayAlias(current), [key]: alias };
}

/** Pick a single alias to show in forms: active chronicle, fallback, then first. */
export function resolveDisplayAlias(
  current: ContributorDisplayAliasInput,
  chronicleId?: string | null,
): string {
  const aliases = normalizeDisplayAlias(current);
  if (chronicleId && aliases[chronicleId]) {
    return aliases[chronicleId];
  }
  return aliases[LEGACY_DISPLAY_ALIAS_KEY] ?? Object.values(aliases)[0] ?? '';
}

/** Human-readable list of aliases for summaries and success messages. */
export function displayAliasLabel(
  current: ContributorDisplayAliasInput,
  chronicleId?: string | null,
): string {
  const aliases = normalizeDisplayAlias(current);
  if (chronicleId && aliases[chronicleId]) {
    return aliases[chronicleId];
  }
  const values = [...new Set(Object.values(aliases))];
  return values.join(', ');
}
