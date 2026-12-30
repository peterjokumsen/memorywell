import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import {
  ApiError,
  defaultBffClient,
  friendlyMessageForStatus,
} from '@memorywell/ts-lib-api-client';
import type { Memory, Role } from '@memorywell/ts-lib-domain';
import {
  AuthService,
  SessionContextService,
  createSessionResponse,
  sessionFetch,
} from '@memorywell/web-lib-auth';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { TimelineComponent } from './timeline.component';

const memory = (overrides: Partial<Memory> = {}): Memory => ({
  id: '1',
  chronicleId: 'c1',
  contributorId: 'c1',
  authorName: 'Alice',
  authorAlias: 'Nana',
  authorRelation: 'Grandmother',
  date: '2026-01-01',
  text: 'First steps in the garden',
  ...overrides,
});

describe('TimelineComponent', () => {
  let fixture: ComponentFixture<TimelineComponent>;
  let comp: TimelineComponent;
  let session: SessionContextService;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [TimelineComponent],
      providers: [provideRouter([])],
    }).compileComponents();
    fixture = TestBed.createComponent(TimelineComponent);
    comp = fixture.componentInstance;
    session = TestBed.inject(SessionContextService);
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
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

  function setChronicle(): void {
    session.setHouseholds([{ id: 'h1', name: 'Home' }]);
    session.selectHousehold('h1');
    session.setChronicles([
      {
        id: 'c1',
        householdId: 'h1',
        name: 'Mila',
        age: '3 years',
        avatar: '',
        memoryCount: 2,
        lastActivity: 'today',
      },
    ]);
  }

  it('uses a personal chronicle title and subtitle', async () => {
    await setRole('Owner');
    setChronicle();
    fixture.detectChanges();

    const text = fixture.nativeElement.textContent as string;
    expect(text).toContain("Mila's Story");
    expect(text).toContain('Memories for Mila');
  });

  it('shows a no-chronicle state instead of loading unauthorized data', async () => {
    await setRole('Observer');
    const list = vi.spyOn(defaultBffClient, 'listMemories');
    fixture.detectChanges();
    expect(list).not.toHaveBeenCalled();
    expect(fixture.nativeElement.textContent).toContain('Choose a chronicle');
    expect(fixture.nativeElement.querySelector('a[href="/dashboard"]')).not.toBeNull();
  });

  it('filters memories by query signal', async () => {
    await setRole('Owner');
    comp.memories.set([
      memory({ id: '1', text: 'First steps in the garden' }),
      memory({
        id: '2',
        authorName: 'Bob',
        authorAlias: 'Pop',
        authorRelation: 'Grandfather',
        date: '2026-01-02',
        text: 'Bedtime story',
      }),
    ]);
    comp.query.set('garden');
    expect(comp.filteredMemories()).toHaveLength(1);
    expect(comp.filteredMemories()[0].id).toBe('1');
  });

  it('hides other contributors memories from contributors', async () => {
    await setRole('Full Contributor');
    comp.memories.set([
      memory({ id: '1', contributorId: 'someone-else', text: 'Other memory' }),
      memory({ id: '2', contributorId: 'c1', text: 'Own memory' }),
    ]);
    expect(comp.filteredMemories().map((item) => item.id)).toEqual(['2']);
  });

  it('groups memories by readable month/year and marks milestones without relying on color alone', async () => {
    vi.spyOn(defaultBffClient, 'listMemories').mockResolvedValue([
      memory({
        id: '1',
        date: '2026-12-05',
        text: 'A December memory',
        milestoneChapter: 'First words',
      }),
      memory({ id: '2', date: '2026-12-01', text: 'Earlier December memory' }),
      memory({ id: '3', date: '2026-11-20', text: 'A November memory' }),
      memory({ id: '4', date: '', text: 'A memory with no date' }),
    ]);
    await setRole('Owner');
    setChronicle();
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();

    expect(comp.groupedMemories().map((group) => group.label)).toEqual([
      'December 2026',
      'November 2026',
      'Undated memories',
    ]);
    expect(comp.groupedMemories()[0].memories.map((item) => item.id)).toEqual(['1', '2']);
    const text = fixture.nativeElement.textContent as string;
    expect(text).toContain('Milestone: First words');
    const card = fixture.nativeElement.querySelector('.mw-memory-card') as HTMLElement;
    expect(card.classList.contains('mw-memory-card--milestone')).toBe(true);
    expect(card.querySelector('.mw-memory-card__milestone-icon')?.textContent).toContain('✦');
    expect(text).toContain('2 memories');
  });

  it('renders a legacy memory without a date safely in the undated group', async () => {
    vi.spyOn(defaultBffClient, 'listMemories').mockResolvedValue([
      memory({
        id: 'legacy-undated',
        date: null as unknown as string,
        text: 'A legacy memory with no stored date',
      }),
    ]);
    await setRole('Owner');
    setChronicle();
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();

    expect(comp.groupedMemories().map((group) => group.label)).toEqual(['Undated memories']);
    const text = fixture.nativeElement.textContent as string;
    expect(text).toContain('A legacy memory with no stored date');
    expect(text).not.toContain('null');
    expect(text).not.toContain('Invalid Date');
  });

  it('filters by contributor, month, milestone and memory type and reports result count', async () => {
    vi.spyOn(defaultBffClient, 'listMemories').mockResolvedValue([
      memory({
        id: 'varied-1',
        contributorId: 'c1',
        authorAlias: 'Grandma June',
        date: '2026-12-05',
        text: 'A voice note from the garden',
        hasAudio: true,
        audioDuration: '0:42',
        milestoneChapter: 'Autumn adventures',
        tags: ['outdoors'],
      }),
      memory({
        id: 'varied-2',
        contributorId: 'c2',
        authorAlias: 'Uncle Sam',
        date: '2026-12-04',
        text: 'First snowman photo',
        photoUrl: 'photos/synthetic-snowman.png',
      }),
      memory({
        id: 'varied-3',
        contributorId: 'c1',
        authorAlias: 'Grandma June',
        date: '2026-11-03',
        text: 'Counted to ten',
        milestoneChapter: 'First numbers',
      }),
    ]);
    await setRole('Owner');
    setChronicle();
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();

    comp.contributorFilter.set('Uncle Sam');
    expect(comp.filteredMemories().map((item) => item.id)).toEqual(['varied-2']);
    comp.contributorFilter.set('all');

    comp.dateFilter.set('2026-12');
    expect(comp.filteredMemories().map((item) => item.id)).toEqual(['varied-1', 'varied-2']);
    comp.dateFilter.set('all');

    comp.milestoneFilter.set('First numbers');
    expect(comp.filteredMemories().map((item) => item.id)).toEqual(['varied-3']);
    comp.milestoneFilter.set('all');

    comp.typeFilter.set('voice');
    expect(comp.filteredMemories().map((item) => item.id)).toEqual(['varied-1']);
    comp.typeFilter.set('photo');
    expect(comp.filteredMemories().map((item) => item.id)).toEqual(['varied-2']);
    comp.typeFilter.set('text');
    expect(comp.filteredMemories().map((item) => item.id)).toEqual(['varied-3']);
    comp.typeFilter.set('all');

    comp.query.set('outdoors');
    expect(comp.resultCount()).toBe(1);
    expect(comp.hasActiveFilters()).toBe(true);
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('1 of 3 memories match your filters.');

    comp.clearFilters();
    expect(comp.resultCount()).toBe(3);
    expect(comp.hasActiveFilters()).toBe(false);
  });

  it('matches mixed voice-and-photo memories in both media type filters', async () => {
    await setRole('Owner');
    comp.memories.set([
      memory({
        id: 'mixed',
        hasAudio: true,
        audioUrl: '/api/media/mixed?kind=voice',
        photoUrl: '/api/media/mixed?kind=photo&variant=display',
      }),
      memory({ id: 'text-only', text: 'Text only memory' }),
    ]);

    comp.typeFilter.set('voice');
    expect(comp.filteredMemories().map((item) => item.id)).toEqual(['mixed']);
    comp.typeFilter.set('photo');
    expect(comp.filteredMemories().map((item) => item.id)).toEqual(['mixed']);
    comp.typeFilter.set('text');
    expect(comp.filteredMemories().map((item) => item.id)).toEqual(['text-only']);
  });

  it('shows a friendly API error without technical details when loading fails', async () => {
    vi.spyOn(defaultBffClient, 'listMemories').mockRejectedValue(
      new ApiError(404, friendlyMessageForStatus(404), undefined, {
        path: '/api/memories?chronicleId=c1',
        technicalMessage: 'BFF request failed (404): /api/memories?chronicleId=c1',
      }),
    );
    await setRole('Owner');
    setChronicle();
    await comp.ngOnInit();
    expect(comp.error()).toBe(
      'We could not find what you were looking for. It may have been moved or removed.',
    );
    expect(comp.error()).not.toMatch(/BFF request failed|404|\/api\//);
  });

  it('resolves authorized photo and voice media through authenticated API fetches', async () => {
    vi.spyOn(defaultBffClient, 'listMemories').mockResolvedValue([
      memory({
        id: 'm-photo',
        photoUrl: '/api/media/m-photo?kind=photo&variant=display',
      }),
      memory({
        id: 'm-voice',
        hasAudio: true,
        audioUrl: '/api/media/m-voice?kind=voice',
      }),
    ]);
    let objectUrlCount = 0;
    const urlRuntime = URL as unknown as {
      createObjectURL: () => string;
      revokeObjectURL: () => void;
    };
    urlRuntime.createObjectURL = vi.fn(() => `blob:memorywell-${++objectUrlCount}`);
    urlRuntime.revokeObjectURL = vi.fn();
    const fetchMock = vi.fn(
      async (_input: RequestInfo | URL, _init?: RequestInit) =>
        new Response(new Blob(['media']), {
          status: 200,
          headers: { 'Content-Type': 'image/jpeg' },
        }),
    );
    vi.stubGlobal('fetch', fetchMock);
    await setRole('Owner');
    setChronicle();
    fixture.detectChanges();
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve, 0));
    fixture.detectChanges();

    const photo = fixture.nativeElement.querySelector(
      'img.mw-memory-card__photo',
    ) as HTMLImageElement;
    expect(photo.getAttribute('src')).toMatch(/^blob:memorywell-/);
    expect(photo.getAttribute('src')).not.toContain('token');
    expect(photo.getAttribute('alt')).toContain('Nana');
    const audio = fixture.nativeElement.querySelector(
      'audio.mw-memory-card__audio',
    ) as HTMLAudioElement;
    expect(audio.getAttribute('src')).toMatch(/^blob:memorywell-/);
    expect(audio.getAttribute('controls')).not.toBeNull();
    const requested = fetchMock.mock.calls.map(([input]) => String(input));
    expect(requested).toContain('/api/media/m-photo?kind=photo&variant=display');
    expect(requested).toContain('/api/media/m-voice?kind=voice');
  });

  it('lets owners toggle memory privacy and reports update failures without hiding the timeline', async () => {
    await setRole('Owner');
    const target = memory({ id: '1', isPrivate: false });
    comp.memories.set([target]);
    const update = vi
      .spyOn(defaultBffClient, 'updateMemoryPrivacy')
      .mockResolvedValueOnce({ ...target, isPrivate: true })
      .mockResolvedValueOnce({ ...target, isPrivate: false })
      .mockRejectedValueOnce(new Error('boom'));
    await comp.toggleMemoryPrivacy(target);
    expect(update).toHaveBeenCalledWith('1', true);
    expect(comp.memories()[0].isPrivate).toBe(true);
    expect(comp.feedback()).toBe('Memory marked private.');
    await comp.toggleMemoryPrivacy(comp.memories()[0]);
    expect(comp.feedback()).toBe('Memory made public.');
    await comp.toggleMemoryPrivacy(comp.memories()[0]);
    expect(comp.actionError()).toBe('We could not update this memory. Please try again.');

    await setRole('Full Contributor');
    await comp.toggleMemoryPrivacy(comp.memories()[0]);
    expect(update).toHaveBeenCalledTimes(3);
  });

  it('distinguishes a filtered no-match state from an empty chronicle and clears filters', async () => {
    vi.spyOn(defaultBffClient, 'listMemories').mockResolvedValue([
      memory({ id: '1', text: 'First steps in the garden' }),
    ]);
    await setRole('Owner');
    setChronicle();
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();
    comp.query.set('beach');
    fixture.detectChanges();
    const text = fixture.nativeElement.textContent as string;
    expect(text).toContain('No memories match your filters');
    expect(text).toContain('Clear filters');
    expect(text).not.toContain('No memories found');

    comp.clearFilters();
    fixture.detectChanges();
    expect(comp.filteredMemories()).toHaveLength(1);
  });

  it('renders a distinct error state with retry when loading fails', async () => {
    vi.spyOn(defaultBffClient, 'listMemories').mockRejectedValue(
      new ApiError(503, friendlyMessageForStatus(503), undefined, {
        path: '/api/memories?chronicleId=c1',
        technicalMessage: 'BFF request failed (503): /api/memories?chronicleId=c1',
      }),
    );
    await setRole('Owner');
    setChronicle();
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
    await setRole('Owner');
    setChronicle();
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

  it('reloads and clears stale memories when the active chronicle changes', async () => {
    const list = vi
      .spyOn(defaultBffClient, 'listMemories')
      .mockResolvedValueOnce([memory({ id: 'c1-memory', chronicleId: 'c1', text: 'Mila memory' })])
      .mockResolvedValueOnce([
        memory({ id: 'c2-memory', chronicleId: 'c2', text: 'Theo memory', date: '2026-12-02' }),
      ]);
    await setRole('Owner');
    setChronicle();
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();
    expect(list).toHaveBeenCalledWith('c1');
    expect(fixture.nativeElement.textContent).toContain('Mila memory');

    session.setChronicles([
      ...session.chronicles(),
      {
        id: 'c2',
        householdId: 'h1',
        name: 'Theo',
        age: '1 year',
        avatar: '',
        memoryCount: 1,
        lastActivity: 'yesterday',
      },
    ]);
    session.selectChronicle('c2');
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();
    expect(list).toHaveBeenCalledWith('c2');
    expect(fixture.nativeElement.textContent).toContain("Theo's Story");
    expect(fixture.nativeElement.textContent).toContain('Theo memory');
    expect(fixture.nativeElement.textContent).not.toContain('Mila memory');
  });
});
