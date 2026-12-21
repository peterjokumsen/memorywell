import type { Memory } from '@memorywell/ts-lib-domain';

export const RECENT_PAGE_SIZE = 5;

export function selectRecentMemories(memories: readonly Memory[], visibleCount: number): Memory[] {
  const sorted = [...memories].sort((a, b) => (b.date ?? '').localeCompare(a.date ?? ''));
  return sorted.slice(0, visibleCount);
}

export function hasMoreMemories(memories: readonly Memory[], visibleCount: number): boolean {
  return visibleCount < memories.length;
}
