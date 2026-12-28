import type {
  ChildChronicle,
  Contributor,
  Household,
  Invite,
  Memory,
  ReviewFlag,
} from '@memorywell/ts-lib-domain';
import type { Page } from '@playwright/test';

function normalizeAlias(value: unknown): Record<string, string> {
  if (typeof value === 'string') {
    const alias = value.trim();
    return alias ? { '*': alias } : {};
  }
  if (!value || typeof value !== 'object' || Array.isArray(value)) {
    return {};
  }
  return Object.fromEntries(
    Object.entries(value).filter(
      (entry): entry is [string, string] => typeof entry[1] === 'string',
    ),
  );
}

export interface MockBffOverrides {
  households?: Household[];
  chronicles?: ChildChronicle[];
  contributors?: Contributor[];
  invites?: Invite[];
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
    displayAlias: { 'chronicle-1': 'Grandma June' },
    role: 'Owner',
    cadence: 'monthly',
  },
  {
    id: 'contributor-2',
    householdId: 'household-1',
    name: 'Sam Jokumsen',
    canonicalRelation: 'Uncle',
    displayAlias: { 'chronicle-1': 'Uncle Sam' },
    role: 'Full Contributor',
    cadence: 'weekly',
  },
];

export const SAMPLE_INVITES: Invite[] = [
  {
    id: 'invite-1',
    householdId: 'household-1',
    code: 'LAKE-2026',
    role: 'Full Contributor',
    canonicalRelation: 'Cousin',
    displayAlias: 'Cousin Bea',
    status: 'pending',
    expiresAt: '2027-01-01',
    token: 'LAKE-2026',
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

export const SAMPLE_VARIED_MEMORIES: Memory[] = [
  {
    id: 'varied-1',
    chronicleId: 'chronicle-1',
    contributorId: 'contributor-1',
    authorName: 'June Hansen',
    authorAlias: 'Grandma June',
    authorRelation: 'Grandmother',
    date: '2026-12-05',
    text: 'A long-press voice note about the afternoon we built a leaf fort in the garden and told stories until the streetlights came on.',
    audioDuration: '0:42',
    hasAudio: true,
    milestoneChapter: 'Autumn adventures',
    tags: ['voice', 'outdoors'],
  },
  {
    id: 'varied-2',
    chronicleId: 'chronicle-1',
    contributorId: 'contributor-2',
    authorName: 'Sam Jokumsen',
    authorAlias: 'Uncle Sam',
    authorRelation: 'Uncle',
    date: '2026-12-04',
    text: 'Photo memory: the first snowman of the season with a bright carrot nose.',
    photoUrl: 'photos/synthetic-snowman.png',
    tags: ['photo', 'winter'],
  },
  {
    id: 'varied-3',
    chronicleId: 'chronicle-1',
    contributorId: 'contributor-1',
    authorName: 'June Hansen',
    authorAlias: 'Grandma June',
    authorRelation: 'Grandmother',
    date: '2026-12-03',
    text: 'Milestone: counted to ten for the very first time.',
    milestoneChapter: 'First numbers',
  },
];

export const SAMPLE_SECOND_CHRONICLE: ChildChronicle = {
  id: 'chronicle-2',
  householdId: 'household-1',
  name: 'Theo',
  age: '1 year',
  avatar: '',
  memoryCount: 1,
  lastActivity: '2026-12-02',
};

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

function patchItem<T extends { id: string }>(
  items: T[],
  id: string,
  body: Record<string, unknown>,
): T | undefined {
  const index = items.findIndex((item) => item.id === id);
  if (index === -1) return undefined;
  const updated = { ...items[index], ...body, id } as T;
  items[index] = updated;
  return updated;
}

export async function mockBff(page: Page, overrides: MockBffOverrides = {}) {
  const households = [...(overrides.households ?? [SAMPLE_HOUSEHOLD])];
  const chronicles = [...(overrides.chronicles ?? [SAMPLE_CHRONICLE])];
  const contributors = [...(overrides.contributors ?? SAMPLE_CONTRIBUTORS)];
  const invites = [...(overrides.invites ?? SAMPLE_INVITES)];
  const memories = [...(overrides.memories ?? SAMPLE_MEMORIES)];
  const flags = overrides.flags ?? [SAMPLE_PENDING_FLAG];
  const requests: RecordedBffRequest[] = [];
  let sequence = 0;
  const nextId = (prefix: string) => {
    sequence += 1;
    return sequence === 1 ? `${prefix}-created` : `${prefix}-created-${sequence}`;
  };

  await page.route('**/api/**', async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    if (path === '/api/session') {
      return route.fallback();
    }
    const method = request.method();
    const contentType = request.headers()['content-type'] ?? '';
    const body =
      (method === 'POST' || method === 'PUT' || method === 'PATCH') &&
      contentType.includes('application/json')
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
    if (method === 'GET' && path === '/api/invites') {
      const householdId = url.searchParams.get('householdId');
      return route.fulfill({
        json: householdId
          ? invites.filter((invite) => invite.householdId === householdId)
          : invites,
      });
    }
    if (method === 'GET' && path === '/api/memories') {
      const chronicleId = url.searchParams.get('chronicleId');
      const householdId = url.searchParams.get('householdId');
      const since = url.searchParams.get('since');
      const limit = Number(url.searchParams.get('limit') ?? '0');
      const offset = Number(url.searchParams.get('offset') ?? '0');
      const householdChronicles = householdId
        ? new Set(
            chronicles
              .filter((chronicle) => chronicle.householdId === householdId)
              .map((chronicle) => chronicle.id),
          )
        : null;
      let filtered = memories.filter((memory) => {
        if (chronicleId && memory.chronicleId !== chronicleId) return false;
        if (householdChronicles && !householdChronicles.has(memory.chronicleId)) return false;
        if (since && (memory.date ?? '') < since) return false;
        return true;
      });
      filtered = [...filtered].sort((left, right) =>
        (right.date ?? '').localeCompare(left.date ?? ''),
      );
      if (offset > 0) filtered = filtered.slice(offset);
      if (limit > 0) filtered = filtered.slice(0, limit);
      return route.fulfill({ json: filtered });
    }
    if (method === 'GET' && path === '/api/flags') {
      return route.fulfill({ json: flags });
    }
    if (method === 'POST' && path === '/api/households') {
      const household: Household = {
        id: nextId('household'),
        name: String(body?.name ?? ''),
      };
      households.push(household);
      return route.fulfill({ status: 201, json: household });
    }
    if (method === 'POST' && path === '/api/chronicles') {
      const chronicle: ChildChronicle = {
        id: nextId('chronicle'),
        householdId: String(body?.householdId ?? ''),
        name: String(body?.name ?? ''),
        age: typeof body?.age === 'string' ? body.age : 'newborn',
        avatar: '',
        memoryCount: 0,
        lastActivity: '',
      };
      chronicles.push(chronicle);
      return route.fulfill({ status: 201, json: chronicle });
    }
    if (method === 'POST' && path === '/api/contributors') {
      const contributor: Contributor = {
        id: nextId('contributor'),
        householdId: String(body?.householdId ?? ''),
        name: String(body?.name ?? ''),
        canonicalRelation: String(body?.canonicalRelation ?? ''),
        displayAlias: normalizeAlias(body?.displayAlias),
        role: (body?.role as Contributor['role']) ?? 'Full Contributor',
        cadence: (body?.cadence as Contributor['cadence']) ?? 'monthly',
        promptCadence: (body?.promptCadence as Contributor['promptCadence']) ?? undefined,
      };
      contributors.push(contributor);
      return route.fulfill({ status: 201, json: contributor });
    }
    if (method === 'POST' && path === '/api/invites') {
      const invite: Invite = {
        id: nextId('invite'),
        householdId: String(body?.householdId ?? ''),
        code: typeof body?.code === 'string' ? body.code : undefined,
        role: (body?.role as Invite['role']) ?? 'Full Contributor',
        canonicalRelation: String(body?.canonicalRelation ?? ''),
        displayAlias: typeof body?.displayAlias === 'string' ? body.displayAlias : undefined,
        status: (body?.status as Invite['status']) ?? 'pending',
        expiresAt: typeof body?.expiresAt === 'string' ? body.expiresAt : undefined,
      };
      invites.push(invite);
      return route.fulfill({ status: 201, json: invite });
    }
    if (method === 'POST' && path === '/api/memories') {
      const memory: Memory = {
        ...(body as Partial<Memory>),
        id: nextId('memory'),
        chronicleId: String(body?.chronicleId ?? ''),
        contributorId: typeof body?.contributorId === 'string' ? body.contributorId : undefined,
        authorName: String(body?.alias ?? ''),
        authorAlias: String(body?.alias ?? ''),
        authorRelation: 'Family',
        date: '2026-12-20',
        text: String(body?.text ?? ''),
      };
      memories.push(memory);
      return route.fulfill({ status: 201, json: memory });
    }
    if (method === 'POST' && path === '/api/uploads') {
      return route.fulfill({
        json: {
          filename: 'upload',
          size: 16,
          status: 'queued',
          kind: 'voice',
          content_hash: 'synthetic-hash',
          derived_variants: [],
        },
      });
    }
    if (method === 'GET' && path === '/api/prompts/pending') {
      return route.fulfill({ json: { prompt: null } });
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
        role: 'Full Contributor',
        canonicalRelation: 'Family',
        displayAlias: String(body?.displayAlias ?? ''),
        status: 'claimed',
      };
      return route.fulfill({ json: invite });
    }

    const memoryItemMatch = path.match(/^\/api\/memories\/([^/]+)$/);
    if (method === 'PATCH' && memoryItemMatch) {
      const updated = patchItem(memories, decodeURIComponent(memoryItemMatch[1]), body ?? {});
      return updated
        ? route.fulfill({ json: updated })
        : route.fulfill({ status: 404, json: { error: 'Not found' } });
    }

    const itemMatch = path.match(/^\/api\/(households|chronicles|contributors|invites)\/([^/]+)$/);
    if (method === 'PATCH' && itemMatch) {
      const id = decodeURIComponent(itemMatch[2]);
      const patch = body ?? {};
      const updated =
        itemMatch[1] === 'households'
          ? patchItem(households, id, patch)
          : itemMatch[1] === 'chronicles'
            ? patchItem(chronicles, id, patch)
            : itemMatch[1] === 'contributors'
              ? patchItem(contributors, id, patch)
              : patchItem(invites, id, patch);
      return updated
        ? route.fulfill({ json: updated })
        : route.fulfill({ status: 404, json: { error: 'Not found' } });
    }

    return route.fulfill({ status: 404, json: { error: `Unhandled ${method} ${path}` } });
  });

  return { requests };
}
