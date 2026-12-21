import type { Memory } from '@memorywell/ts-lib-domain';
import { describe, expect, it } from 'vitest';
import { hasMoreMemories, selectRecentMemories } from './recent-memories';

describe('recent memories', () => {
  const memories: Memory[] = [
    {
      id: '1',
      chronicleId: 'c1',
      authorName: 'A',
      authorAlias: 'Nana',
      authorRelation: 'Grandmother',
      date: '2026-01-02',
      text: 'First',
    },
    {
      id: '2',
      chronicleId: 'c1',
      authorName: 'A',
      authorAlias: 'Nana',
      authorRelation: 'Grandmother',
      date: '2026-01-03',
      text: 'Second',
    },
    {
      id: '3',
      chronicleId: 'c1',
      authorName: 'A',
      authorAlias: 'Nana',
      authorRelation: 'Grandmother',
      date: '2026-01-01',
      text: 'Third',
    },
  ];

  it('sorts by newest date and slices to the visible count', () => {
    const result = selectRecentMemories(memories, 2);
    expect(result.map((memory) => memory.id)).toEqual(['2', '1']);
  });

  it('reports whether more memories are available', () => {
    expect(hasMoreMemories(memories, 2)).toBe(true);
    expect(hasMoreMemories(memories, 3)).toBe(false);
  });
});
