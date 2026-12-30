import type {
  ChildChronicle,
  Contributor,
  Household,
  Invite,
  Memory,
  ReviewFlag,
} from '@memorywell/ts-lib-domain';
import { normalizeContributor } from '@memorywell/ts-lib-domain';
import { ApiClientConfig, apiJson } from './client';

export const BFF_ENTITIES = [
  'households',
  'chronicles',
  'contributors',
  'invites',
  'memories',
  'transcripts',
  'flags',
  'alias-history',
] as const;

export type BffEntity = (typeof BFF_ENTITIES)[number];

export interface UploadedMedia {
  filename: string;
  size: number;
  status: string;
  event_id?: string;
  kind?: string;
  content_type?: string;
  content_hash?: string;
  container?: string;
  blob_name?: string;
  derived_variants?: string[];
  derived?: Record<string, string>;
}

export interface IntegrationGrant {
  id: string;
  householdId: string;
  chronicleId: string;
  scopes: string[];
  clientId?: string | null;
  status: 'active' | 'revoked';
  createdAt: string;
  revokedAt?: string | null;
  expiresAt?: string | null;
}

export interface IntegrationGrantList {
  grants: IntegrationGrant[];
  availableScopes: string[];
  availableClients?: string[];
}

function buildQuery(params?: Record<string, string>): string {
  if (!params) return '';
  const entries = Object.entries(params).filter(([, v]) => v !== undefined && v !== '');
  if (entries.length === 0) return '';
  return '?' + new URLSearchParams(entries).toString();
}

export class BffClient {
  constructor(private readonly config: ApiClientConfig = {}) {}

  list<T = unknown>(entity: BffEntity, params?: Record<string, string>): Promise<T[]> {
    return apiJson<T[]>(`/api/${entity}${buildQuery(params)}`, {}, this.config);
  }

  get<T = unknown>(entity: BffEntity, id: string, params?: Record<string, string>): Promise<T> {
    return apiJson<T>(
      `/api/${entity}/${encodeURIComponent(id)}${buildQuery(params)}`,
      {},
      this.config,
    );
  }

  create<T = unknown>(entity: BffEntity, body: unknown): Promise<T> {
    return apiJson<T>(
      `/api/${entity}`,
      { method: 'POST', body: JSON.stringify(body) },
      this.config,
    );
  }

  update<T = unknown>(entity: BffEntity, id: string, body: unknown): Promise<T> {
    return apiJson<T>(
      `/api/${entity}/${encodeURIComponent(id)}`,
      { method: 'PUT', body: JSON.stringify(body) },
      this.config,
    );
  }

  patch<T = unknown>(entity: BffEntity, id: string, body: unknown): Promise<T> {
    return apiJson<T>(
      `/api/${entity}/${encodeURIComponent(id)}`,
      { method: 'PATCH', body: JSON.stringify(body) },
      this.config,
    );
  }

  delete(entity: BffEntity, id: string): Promise<void> {
    return apiJson<void>(
      `/api/${entity}/${encodeURIComponent(id)}`,
      { method: 'DELETE' },
      this.config,
    );
  }

  listHouseholds(): Promise<Household[]> {
    return this.list<Household>('households');
  }

  createHousehold(name: string): Promise<Household> {
    return this.create<Household>('households', { name });
  }

  updateHousehold(id: string, payload: Partial<Pick<Household, 'name'>>): Promise<Household> {
    return this.patch<Household>('households', id, payload);
  }

  listChronicles(householdId: string): Promise<ChildChronicle[]> {
    return this.list<ChildChronicle>('chronicles', { householdId });
  }

  createChronicle(
    householdId: string,
    name: string,
    details: Partial<Pick<ChildChronicle, 'age' | 'avatar' | 'memoryCount' | 'lastActivity'>> = {},
  ): Promise<ChildChronicle> {
    return this.create<ChildChronicle>('chronicles', { householdId, name, ...details });
  }

  updateChronicle(
    id: string,
    payload: Partial<
      Pick<ChildChronicle, 'name' | 'age' | 'avatar' | 'memoryCount' | 'lastActivity'>
    >,
  ): Promise<ChildChronicle> {
    return this.patch<ChildChronicle>('chronicles', id, payload);
  }

  async listContributors(householdId: string): Promise<Contributor[]> {
    const docs = await this.list<unknown>('contributors', { householdId });
    return docs.map(normalizeContributor);
  }

  async createContributor(
    householdId: string,
    payload: Partial<Contributor>,
  ): Promise<Contributor> {
    const doc = await this.create<unknown>('contributors', { householdId, ...payload });
    return normalizeContributor(doc);
  }

  async updateContributor(
    id: string,
    payload: Partial<
      Pick<Contributor, 'name' | 'canonicalRelation' | 'displayAlias' | 'role' | 'avatar'>
    >,
  ): Promise<Contributor> {
    const doc = await this.patch<unknown>('contributors', id, payload);
    return normalizeContributor(doc);
  }

  listInvites(householdId: string): Promise<Invite[]> {
    return this.list<Invite>('invites', { householdId });
  }

  createInvite(
    householdId: string,
    payload: {
      role: Invite['role'];
      canonicalRelation: string;
      displayAlias?: string;
      expiresAt?: string;
    },
  ): Promise<Invite> {
    const body: Record<string, unknown> = {
      householdId,
      role: payload.role,
      canonicalRelation: payload.canonicalRelation,
      status: 'pending',
    };
    if (payload.displayAlias?.trim()) {
      body['displayAlias'] = payload.displayAlias.trim();
    }
    if (payload.expiresAt?.trim()) {
      body['expiresAt'] = payload.expiresAt.trim();
    }
    return this.create<Invite>('invites', body);
  }

  updateInviteStatus(id: string, status: Invite['status']): Promise<Invite> {
    return this.patch<Invite>('invites', id, { status });
  }

  listMemories(chronicleId: string): Promise<Memory[]> {
    return this.list<Memory>('memories', { chronicleId });
  }

  listMemoriesByHousehold(
    householdId: string,
    options: { limit?: number; offset?: number; since?: string } = {},
  ): Promise<Memory[]> {
    const params: Record<string, string> = { householdId };
    if (options.limit !== undefined) params['limit'] = String(options.limit);
    if (options.offset !== undefined) params['offset'] = String(options.offset);
    if (options.since !== undefined) params['since'] = options.since;
    return this.list<Memory>('memories', params);
  }

  createMemory(payload: {
    chronicleId: string;
    contributorId: string;
    alias: string;
    text: string;
    tags?: string[];
    isPrivate?: boolean;
  }): Promise<Memory> {
    return this.create<Memory>('memories', payload);
  }

  updateMemoryPrivacy(id: string, isPrivate: boolean): Promise<Memory> {
    return this.patch<Memory>('memories', id, { isPrivate });
  }

  listFlags(householdId?: string): Promise<ReviewFlag[]> {
    return this.list<ReviewFlag>('flags', householdId ? { householdId } : undefined);
  }

  updateFlagStatus(id: string, status: ReviewFlag['status']): Promise<ReviewFlag> {
    return this.patch<ReviewFlag>('flags', id, { status });
  }

  applyAlias(flagId: string): Promise<ReviewFlag> {
    return apiJson<ReviewFlag>(
      `/api/review/alias/${encodeURIComponent(flagId)}/apply`,
      { method: 'POST' },
      this.config,
    );
  }

  claimInvite(token: string, displayAlias: string): Promise<Invite> {
    return apiJson<Invite>(
      '/api/invites/claim',
      { method: 'POST', body: JSON.stringify({ token, displayAlias }) },
      this.config,
    );
  }

  uploadMedia(
    file: Blob,
    payload: {
      filename: string;
      memoryId: string;
      chronicleId: string;
      contributorId?: string;
      householdId?: string;
      kind?: 'voice' | 'photo';
    },
  ): Promise<UploadedMedia> {
    const form = new FormData();
    form.append('file', file, payload.filename);
    form.append('memory_id', payload.memoryId);
    form.append('chronicle_id', payload.chronicleId);
    if (payload.contributorId) form.append('contributor_id', payload.contributorId);
    if (payload.householdId) form.append('household_id', payload.householdId);
    if (payload.kind) form.append('kind', payload.kind);
    return apiJson<UploadedMedia>('/api/uploads', { method: 'POST', body: form }, this.config);
  }

  listIntegrationGrants(includeRevoked = false): Promise<IntegrationGrantList> {
    const suffix = includeRevoked ? '?includeRevoked=true' : '';
    return apiJson<IntegrationGrantList>(`/api/v1/grants${suffix}`, {}, this.config);
  }

  createIntegrationGrant(payload: {
    chronicleId: string;
    scopes: string[];
    clientId?: string;
    expiresAt?: string;
  }): Promise<IntegrationGrant> {
    return apiJson<IntegrationGrant>(
      '/api/v1/grants',
      { method: 'POST', body: JSON.stringify(payload) },
      this.config,
    );
  }

  revokeIntegrationGrant(id: string): Promise<IntegrationGrant> {
    return apiJson<IntegrationGrant>(
      `/api/v1/grants/${encodeURIComponent(id)}/revoke`,
      { method: 'POST' },
      this.config,
    );
  }
}

export const defaultBffClient = new BffClient();
