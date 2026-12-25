import '@angular/compiler';
import { DestroyRef, Injector, runInInjectionContext } from '@angular/core';
import { defaultBffClient } from '@memorywell/ts-lib-api-client';
import { parseMemoryTags } from '@memorywell/ts-lib-domain';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { MemorySaveService } from './memory-save.service';

const injector = Injector.create({
  providers: [{ provide: DestroyRef, useValue: { onDestroy: () => () => undefined } }],
});

function createService(): MemorySaveService {
  return runInInjectionContext(injector, () => new MemorySaveService());
}

describe('MemorySaveService', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('parses trimmed unique tags', () => {
    expect(parseMemoryTags(' beach, family ,beach,, ')).toEqual(['beach', 'family']);
  });

  it('validates and saves through the shared API client with optional details', async () => {
    const created = { id: 'm1', text: 'At the lake' } as never;
    const createMemory = vi.spyOn(defaultBffClient, 'createMemory').mockResolvedValue(created);
    const service = createService();

    await expect(
      service.save({
        chronicleId: 'c1',
        contributorId: 'p1',
        alias: ' Nana ',
        text: ' At the lake ',
        tags: ['beach'],
        isPrivate: true,
      }),
    ).resolves.toBe(created);
    expect(createMemory).toHaveBeenCalledWith({
      chronicleId: 'c1',
      contributorId: 'p1',
      alias: 'Nana',
      text: 'At the lake',
      tags: ['beach'],
      isPrivate: true,
    });
  });

  it('rejects missing chronicle, contributor, alias or text without calling the API', async () => {
    const createMemory = vi.spyOn(defaultBffClient, 'createMemory');
    const service = createService();

    await expect(
      service.save({ chronicleId: '', contributorId: 'p1', alias: 'Nana', text: 'Hi' }),
    ).rejects.toThrow('Choose a chronicle');
    await expect(
      service.save({ chronicleId: 'c1', contributorId: '', alias: 'Nana', text: 'Hi' }),
    ).rejects.toThrow('sign in');
    await expect(
      service.save({ chronicleId: 'c1', contributorId: 'p1', alias: ' ', text: 'Hi' }),
    ).rejects.toThrow('valid alias');
    await expect(
      service.save({ chronicleId: 'c1', contributorId: 'p1', alias: 'Nana', text: ' ' }),
    ).rejects.toThrow('valid alias');
    expect(createMemory).not.toHaveBeenCalled();
  });
});
