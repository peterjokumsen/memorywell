import { TestBed } from '@angular/core/testing';
import {
  ApiError,
  defaultBffClient,
  friendlyMessageForStatus,
} from '@memorywell/ts-lib-api-client';
import { AuthService, SessionContextService } from '@memorywell/web-lib-auth';
import { vi } from 'vitest';
import { TimelineComponent } from './timeline.component';

describe('TimelineComponent', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('filters memories by query signal', () => {
    const fixture = TestBed.createComponent(TimelineComponent);
    const comp = fixture.componentInstance;
    TestBed.inject(AuthService).setCurrentRole('Owner');
    comp.memories.set([
      {
        id: '1',
        chronicleId: 'c1',
        authorName: 'Alice',
        authorAlias: 'Nana',
        authorRelation: 'Grandmother',
        date: '2026-01-01',
        text: 'First steps in the garden',
      },
      {
        id: '2',
        chronicleId: 'c1',
        authorName: 'Bob',
        authorAlias: 'Pop',
        authorRelation: 'Grandfather',
        date: '2026-01-02',
        text: 'Bedtime story',
      },
    ]);
    comp.query.set('garden');
    expect(comp.filteredMemories()).toHaveLength(1);
    expect(comp.filteredMemories()[0].id).toBe('1');
  });

  it('hides other contributors memories from contributors', () => {
    const fixture = TestBed.createComponent(TimelineComponent);
    const comp = fixture.componentInstance;
    const auth = TestBed.inject(AuthService);
    auth.setCurrentRole('Full Contributor');
    comp.memories.set([
      {
        id: '1',
        chronicleId: 'c1',
        contributorId: 'someone-else',
        authorName: 'Alice',
        authorAlias: 'Nana',
        authorRelation: 'Grandmother',
        date: '2026-01-01',
        text: 'Other memory',
      },
      {
        id: '2',
        chronicleId: 'c1',
        contributorId: 'e2e-contributor-1',
        authorName: 'Bob',
        authorAlias: 'Pop',
        authorRelation: 'Grandfather',
        date: '2026-01-02',
        text: 'Own memory',
      },
    ]);
    auth.setDevIdentity('e2e-contributor-1', 'Contributor', 'Full Contributor');
    expect(comp.filteredMemories().map((memory) => memory.id)).toEqual(['2']);
  });

  it('shows a friendly API error without technical details when loading fails', async () => {
    vi.spyOn(defaultBffClient, 'listMemories').mockRejectedValue(
      new ApiError(404, friendlyMessageForStatus(404), undefined, {
        path: '/api/memories?chronicleId=c1',
        technicalMessage: 'BFF request failed (404): /api/memories?chronicleId=c1',
      }),
    );
    const fixture = TestBed.createComponent(TimelineComponent);
    TestBed.inject(SessionContextService).selectChronicle('c1');
    await fixture.componentInstance.ngOnInit();
    expect(fixture.componentInstance.error()).toBe(
      'We could not find what you were looking for. It may have been moved or removed.',
    );
    expect(fixture.componentInstance.error()).not.toMatch(/BFF request failed|404|\/api\//);
  });
});
