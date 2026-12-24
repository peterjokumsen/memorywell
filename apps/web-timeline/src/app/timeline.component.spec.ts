import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import {
  ApiError,
  defaultBffClient,
  friendlyMessageForStatus,
} from '@memorywell/ts-lib-api-client';
import type { Role } from '@memorywell/ts-lib-domain';
import {
  AuthService,
  SessionContextService,
  createSessionResponse,
  sessionFetch,
} from '@memorywell/web-lib-auth';
import { vi } from 'vitest';
import { TimelineComponent } from './timeline.component';

describe('TimelineComponent', () => {
  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [TimelineComponent],
      providers: [provideRouter([])],
    }).compileComponents();
  });
  afterEach(() => {
    vi.restoreAllMocks();
  });

  async function setRole(role: Role): Promise<void> {
    await TestBed.inject(AuthService).loadSession(
      sessionFetch(
        createSessionResponse({
          role,
          userId: 'e2e-contributor-1',
          householdId: 'h1',
          contributorId: 'c1',
        }),
      ),
    );
  }

  it('filters memories by query signal', async () => {
    const fixture = TestBed.createComponent(TimelineComponent);
    const comp = fixture.componentInstance;
    await setRole('Owner');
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

  it('hides other contributors memories from contributors', async () => {
    const fixture = TestBed.createComponent(TimelineComponent);
    const comp = fixture.componentInstance;
    await setRole('Full Contributor');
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
    await setRole('Full Contributor');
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

  it('lets owners toggle memory privacy and reports update failures', async () => {
    const fixture = TestBed.createComponent(TimelineComponent);
    const comp = fixture.componentInstance;
    await setRole('Owner');
    const memory = {
      id: '1',
      chronicleId: 'c1',
      contributorId: 'owner-1',
      authorName: 'Alice',
      authorAlias: 'Nana',
      authorRelation: 'Grandmother',
      date: '2026-01-01',
      text: 'First steps',
    };
    comp.memories.set([memory]);
    const update = vi
      .spyOn(defaultBffClient, 'updateMemoryPrivacy')
      .mockResolvedValueOnce({ ...memory, isPrivate: true })
      .mockResolvedValueOnce({ ...memory, isPrivate: false })
      .mockRejectedValueOnce(new Error('boom'));
    await comp.toggleMemoryPrivacy(memory);
    expect(update).toHaveBeenCalledWith('1', true);
    expect(comp.memories()[0].isPrivate).toBe(true);
    expect(comp.feedback()).toBe('Memory marked private.');
    await comp.toggleMemoryPrivacy(comp.memories()[0]);
    expect(comp.feedback()).toBe('Memory made public.');
    await comp.toggleMemoryPrivacy(comp.memories()[0]);
    expect(comp.error()).toBe('We could not update this memory. Please try again.');

    await setRole('Full Contributor');
    await comp.toggleMemoryPrivacy(comp.memories()[0]);
    expect(update).toHaveBeenCalledTimes(3);
  });

  it('distinguishes a search with no matches from an empty chronicle', () => {
    const fixture = TestBed.createComponent(TimelineComponent);
    const comp = fixture.componentInstance;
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
    ]);
    comp.query.set('beach');
    fixture.detectChanges();
    const text = fixture.nativeElement.textContent as string;
    expect(text).toContain('No memories match your search');
    expect(text).toContain('Clear search');
    expect(text).not.toContain('No memories found');
  });

  it('renders a distinct error state with retry when loading fails', async () => {
    vi.spyOn(defaultBffClient, 'listMemories').mockRejectedValue(
      new ApiError(503, friendlyMessageForStatus(503), undefined, {
        path: '/api/memories?chronicleId=c1',
        technicalMessage: 'BFF request failed (503): /api/memories?chronicleId=c1',
      }),
    );
    const fixture = TestBed.createComponent(TimelineComponent);
    TestBed.inject(SessionContextService).selectChronicle('c1');
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();
    const element = fixture.nativeElement as HTMLElement;
    expect(element.querySelector('.mw-error-state')?.textContent).toContain('Timeline unavailable');
    expect(element.querySelector('.mw-empty-state')).toBeNull();
    expect(element.querySelector('mw-error-state button')).not.toBeNull();
  });

  it('renders the empty chronicle state with a permitted capture action and retries errors', async () => {
    vi.spyOn(defaultBffClient, 'listMemories').mockRejectedValueOnce(new Error('boom'));
    const fixture = TestBed.createComponent(TimelineComponent);
    await setRole('Owner');
    TestBed.inject(SessionContextService).selectChronicle('c1');
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();
    const element = fixture.nativeElement as HTMLElement;
    expect(element.querySelector('mw-error-state')).not.toBeNull();
    vi.spyOn(defaultBffClient, 'listMemories').mockResolvedValueOnce([]);
    (element.querySelector('mw-error-state button') as HTMLButtonElement).click();
    await fixture.whenStable();
    fixture.detectChanges();
    expect(element.textContent).toContain('No memories found');
    expect(element.textContent).toContain('Capture a memory');
  });
});
