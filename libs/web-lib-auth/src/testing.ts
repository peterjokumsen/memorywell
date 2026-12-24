import type { Role } from '@memorywell/ts-lib-domain';
import type { SessionMembership, SessionResponse, SessionStatus } from './auth.service';

export interface TestSessionOptions {
  status?: SessionStatus;
  role?: Role | null;
  userId?: string;
  displayName?: string;
  identityProvider?: string;
  householdId?: string;
  contributorId?: string;
  memberships?: SessionMembership[];
  canInitializeHousehold?: boolean;
}

function resolveSessionStatus(options: TestSessionOptions): SessionStatus {
  if (options.status) return options.status;
  if (options.role === null) return 'unassigned';
  if (options.memberships && options.memberships.length > 0) return 'ready';
  if (options.role) return 'ready';
  return 'unassigned';
}

function resolveMemberships(
  options: TestSessionOptions,
  status: SessionStatus,
): SessionMembership[] {
  if (options.memberships) return options.memberships;
  if (status !== 'ready') return [];
  return [
    {
      householdId: options.householdId ?? 'h1',
      contributorId: options.contributorId ?? 'contributor-1',
      role: options.role ?? 'Owner',
    },
  ];
}

/** Builds a validated BFF /api/session payload for unit tests. */
export function createSessionResponse(options: TestSessionOptions = {}): SessionResponse {
  const userId = options.userId ?? 'test-user-1';
  const status = resolveSessionStatus(options);
  return {
    status,
    user: {
      userId,
      displayName: options.displayName ?? userId,
      identityProvider: options.identityProvider ?? 'aad',
    },
    memberships: resolveMemberships(options, status),
    canInitializeHousehold: options.canInitializeHousehold ?? status === 'setup_required',
  };
}

/** Returns a fetch stub for AuthService.loadSession in unit tests. */
export function sessionFetch(
  sessionOrStatus: SessionResponse | number | null = createSessionResponse({ role: 'Owner' }),
): typeof fetch {
  return async () => {
    if (sessionOrStatus === null) {
      return new Response(JSON.stringify({ detail: 'Unauthorized' }), {
        status: 401,
        headers: { 'Content-Type': 'application/json' },
      });
    }
    if (typeof sessionOrStatus === 'number') {
      return new Response(JSON.stringify({ detail: 'Unavailable' }), {
        status: sessionOrStatus,
        headers: { 'Content-Type': 'application/json' },
      });
    }
    return new Response(JSON.stringify(sessionOrStatus), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    });
  };
}
