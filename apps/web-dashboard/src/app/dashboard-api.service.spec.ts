import { TestBed } from '@angular/core/testing';
import { defaultBffClient } from '@memorywell/ts-lib-api-client';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { DashboardApiService } from './dashboard-api.service';

describe('DashboardApiService', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('delegates dashboard requests including memory privacy updates', async () => {
    const household = { id: 'h1', name: 'Home' };
    const chronicle = {
      id: 'c1',
      name: 'Mila',
      age: '3',
      avatar: '',
      memoryCount: 1,
      lastActivity: 'today',
    };
    const memory = {
      id: 'm1',
      chronicleId: 'c1',
      authorName: 'A',
      authorAlias: 'Nana',
      authorRelation: 'x',
      date: '2026-01-01',
      text: 'Hi',
      isPrivate: true,
    };
    vi.spyOn(defaultBffClient, 'listHouseholds').mockResolvedValue([household]);
    vi.spyOn(defaultBffClient, 'createHousehold').mockResolvedValue(household);
    vi.spyOn(defaultBffClient, 'listChronicles').mockResolvedValue([chronicle]);
    vi.spyOn(defaultBffClient, 'createChronicle').mockResolvedValue(chronicle);
    vi.spyOn(defaultBffClient, 'listFlags').mockResolvedValue([]);
    vi.spyOn(defaultBffClient, 'listMemories').mockResolvedValue([memory]);
    vi.spyOn(defaultBffClient, 'updateMemoryPrivacy').mockResolvedValue(memory);
    const service = TestBed.inject(DashboardApiService);

    await expect(service.listHouseholds()).resolves.toEqual([household]);
    await expect(service.createHousehold('Home')).resolves.toEqual(household);
    await expect(service.listChronicles('h1')).resolves.toEqual([chronicle]);
    await expect(service.createChronicle('h1', 'Mila')).resolves.toEqual(chronicle);
    await expect(service.listFlags('h1')).resolves.toEqual([]);
    await expect(service.listMemories('c1')).resolves.toEqual([memory]);
    await expect(service.updateMemoryPrivacy('m1', true)).resolves.toEqual(memory);
    expect(defaultBffClient.updateMemoryPrivacy).toHaveBeenCalledWith('m1', true);
  });
});
