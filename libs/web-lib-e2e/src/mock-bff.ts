import type {
  ChildChronicle,
  Contributor,
  Household,
  Invite,
  Memory,
  ReviewFlag,
} from '@memorywell/ts-lib-domain';
import type { Page } from '@playwright/test';

export interface MockBffOverrides {
  households?: Household[];
  chronicles?: ChildChronicle[];
  contributors?: Contributor[];
  memories?: Memory[];
  flags?: ReviewFlag[];
}

export interface RecordedBffRequest {
  method: string;
  path: string;
  body?: Record<string, unknown>;
}

export const SAMPLE_HOUSEHOLD: Household = {
  id: 'household-1',
  name: 'The Jokumsen Family',
};

export const SAMPLE_CHRONICLE: ChildChronicle = {
  id: 'chronicle-1',
  householdId: 'household-1',
  name: 'Mila',
  age: '3 years',
  avatar: '',
  memoryCount: 6,
  lastActivity: '2026-12-01',
};

export const SAMPLE_CONTRIBUTORS: Contributor[] = [
  {
    id: 'contributor-1',
    householdId: 'household-1',
    name: 'June Hansen',
    canonicalRelation: 'Grandmother',
    displayAlias: 'Grandma June',
    role: 'Owner',
    cadence: 'monthly',
  },
  {
    id: 'contributor-2',
    householdId: 'household-1',
    name: 'Sam Jokumsen',
    canonicalRelation: 'Uncle',
    displayAlias: 'Uncle Sam',
    role: 'Full Contributor',
    cadence: 'weekly',
  },
];

export const SAMPLE_MEMORIES: Memory[] = [
  {
    id: 'memory-1',
    chronicleId: 'chronicle-1',
    authorName: 'June Hansen',
    authorAlias: 'Grandma June',
    authorRelation: 'Grandmother',
    date: '2026-12-01',
    text: 'First day at the lake',
    tags: ['milestone'],
    milestoneChapter: 'First steps',
  },
  {
    id: 'memory-2',
    chronicleId: 'chronicle-1',
    authorName: 'Sam Jokumsen',
    authorAlias: 'Uncle Sam',
    authorRelation: 'Uncle',
    date: '2026-11-30',
    text: 'Baked cookies together',
  },
  {
    id: 'memory-3',
    chronicleId: 'chronicle-1',
    authorName: 'June Hansen',
    authorAlias: 'Grandma June',
    authorRelation: 'Grandmother',
    date: '2026-11-29',
    text: 'Read a bedtime story',
  },
  {
    id: 'memory-4',
    chronicleId: 'chronicle-1',
    authorName: 'Sam Jokumsen',
    authorAlias: 'Uncle Sam',
    authorRelation: 'Uncle',
    date: '2026-11-28',
    text: 'Built a pillow fort',
  },
  {
    id: 'memory-5',
    chronicleId: 'chronicle-1',
    authorName: 'June Hansen',
    authorAlias: 'Grandma June',
    authorRelation: 'Grandmother',
    date: '2026-11-27',
    text: 'Painted autumn leaves',
  },
  {
    id: 'memory-6',
    chronicleId: 'chronicle-1',
    authorName: 'Sam Jokumsen',
    authorAlias: 'Uncle Sam',
    authorRelation: 'Uncle',
    date: '2026-11-26',
    text: 'Danced in the kitchen',
  },
];

export const SAMPLE_PENDING_FLAG: ReviewFlag = {
  id: 'flag-1',
  type: 'memory',
  reason: 'Possible duplicate',
  score: 0.4,
  authorAlias: 'Grandma June',
  contentPreview: 'First day at the lake',
  status: 'pending',
  timestamp: '2026-12-01T10:00:00.000Z',
};

export async function mockBff(page: Page, overrides: MockBffOverrides = {}) {
  const households = overrides.households ?? [SAMPLE_HOUSEHOLD];
  const chronicles = overrides.chronicles ?? [SAMPLE_CHRONICLE];
  const contributors = overrides.contributors ?? SAMPLE_CONTRIBUTORS;
  const memories = overrides.memories ?? SAMPLE_MEMORIES;
  const flags = overrides.flags ?? [SAMPLE_PENDING_FLAG];
  const requests: RecordedBffRequest[] = [];

  await page.route('**/api/**', async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    const method = request.method();
    const body =
      method === 'POST' || method === 'PUT' || method === 'PATCH'
        ? (request.postDataJSON() as Record<string, unknown> | undefined)
        : undefined;
    requests.push({ method, path, body });

    if (method === 'GET' && path === '/api/households') {
      return route.fulfill({ json: households });
    }
    if (method === 'GET' && path === '/api/chronicles') {
      const householdId = url.searchParams.get('householdId');
      return route.fulfill({
        json: householdId
          ? chronicles.filter((chronicle) => chronicle.householdId === householdId)
          : chronicles,
      });
    }
    if (method === 'GET' && path === '/api/contributors') {
      const householdId = url.searchParams.get('householdId');
      return route.fulfill({
        json: householdId
          ? contributors.filter((contributor) => contributor.householdId === householdId)
          : contributors,
      });
    }
    if (method === 'GET' && path === '/api/memories') {
      const chronicleId = url.searchParams.get('chronicleId');
      return route.fulfill({
        json: chronicleId
          ? memories.filter((memory) => memory.chronicleId === chronicleId)
          : memories,
      });
    }
    if (method === 'GET' && path === '/api/flags') {
      return route.fulfill({ json: flags });
    }
    if (method === 'POST' && path === '/api/memories') {
      return route.fulfill({
        status: 201,
        json: { ...body, id: 'memory-created', date: '2026-12-20' },
      });
    }
    if (method === 'POST' && path === '/api/chronicles') {
      return route.fulfill({
        status: 201,
        json: {
          id: 'chronicle-created',
          householdId: body?.householdId,
          name: body?.name,
          age: 'newborn',
          avatar: '',
          memoryCount: 0,
          lastActivity: '',
        },
      });
    }
    if (method === 'POST' && path === '/api/prompts/chat') {
      return route.fulfill({
        json: { reply: 'Thank you for sharing that memory.', savedMemoryId: 'memory-saved-1' },
      });
    }
    if (method === 'POST' && path === '/api/invites/claim') {
      const invite: Invite = {
        id: 'invite-1',
        householdId: 'household-1',
        code: String(body?.code ?? ''),
        displayAlias: String(body?.displayAlias ?? ''),
        role: 'Full Contributor',
        canonicalRelation: 'Family',
        status: 'claimed',
      };
      return route.fulfill({ json: invite });
    }

    return route.fulfill({ status: 404, json: { error: `Unhandled ${method} ${path}` } });
  });

  return { requests };
}
