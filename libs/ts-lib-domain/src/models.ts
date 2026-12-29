export type Role = 'Owner' | 'Full Contributor' | 'Observer' | 'Recipient';

export type Cadence = 'none' | 'special-occasions' | 'monthly' | 'weekly';

export interface Household {
  id: string;
  name: string;
  ownerIds?: string[];
  createdAt?: string;
}

export interface ChildChronicle {
  id: string;
  householdId?: string;
  name: string;
  age: string;
  avatar: string;
  memoryCount: number;
  lastActivity: string;
}

/**
 * Per-chronicle display aliases keyed by chronicle ID. This is the one
 * canonical `displayAlias` shape for contributor documents; legacy plain
 * strings are normalised to this map when documents are read.
 */
export type ContributorDisplayAlias = Record<string, string>;
export type ContributorCadenceMap = Record<string, Cadence>;

export interface Contributor {
  id: string;
  householdId?: string;
  name: string;
  canonicalRelation: string;
  displayAlias: ContributorDisplayAlias;
  role: Role;
  /** Legacy flat cadence retained for compatibility; prefer promptCadence per chronicle. */
  cadence: Cadence;
  /** Canonical per-chronicle prompt cadence map stored by the BFF. */
  promptCadence?: ContributorCadenceMap;
  avatar?: string;
}

export interface Memory {
  id: string;
  chronicleId: string;
  contributorId?: string;
  authorName: string;
  authorAlias: string;
  authorRelation: string;
  date: string;
  text: string;
  audioDuration?: string;
  hasAudio?: boolean;
  audioUrl?: string;
  photoUrl?: string;
  tags?: string[];
  milestoneChapter?: string;
  flagged?: boolean;
  isPrivate?: boolean;
}

export interface ReviewFlag {
  id: string;
  type: 'memory' | 'alias';
  reason: string;
  score: number;
  authorAlias: string;
  contentPreview: string;
  requestedAlias?: string;
  status: 'pending' | 'approved' | 'hidden' | 'dismissed';
  timestamp: string;
}

export interface Invite {
  id: string;
  householdId: string;
  /** One-time plaintext token returned only when an invite is issued. */
  token?: string;
  /** Legacy alias for `token`; claim requests accept `token` (canonical). */
  code?: string;
  role: Role;
  canonicalRelation: string;
  displayAlias?: string;
  status: 'pending' | 'claimed' | 'revoked';
  expiresAt?: string;
  claimedAt?: string;
  contributorId?: string;
}

export interface ChatMessage {
  id: string;
  sender: 'prompter' | 'user';
  text: string;
  timestamp: string;
  savedMemoryId?: string;
  followupPromptId?: string;
}

export interface AuditEntry {
  id: string;
  timestamp: string;
  actor: string;
  action: string;
  target: string;
  details: string;
}
