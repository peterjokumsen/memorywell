import { TestBed } from '@angular/core/testing';
import {
  ApiError,
  defaultBffClient,
  friendlyMessageForStatus,
} from '@memorywell/ts-lib-api-client';
import { AuthService, createSessionResponse, sessionFetch } from '@memorywell/web-lib-auth';
import { vi } from 'vitest';
import { CaptureComponent } from './capture.component';

describe('CaptureComponent', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('validates empty memory submission', async () => {
    const fixture = TestBed.createComponent(CaptureComponent);
    const comp = fixture.componentInstance;
    comp.text = '   ';
    await comp.saveMemory();
    expect(comp.statusTone()).toBe('error');
  });

  it('shows a friendly API error when saving a memory fails', async () => {
    vi.spyOn(defaultBffClient, 'createMemory').mockRejectedValue(
      new ApiError(503, friendlyMessageForStatus(503), undefined, {
        path: '/api/memories',
        technicalMessage: 'BFF request failed (503): /api/memories',
      }),
    );
    await TestBed.inject(AuthService).loadSession(
      sessionFetch(
        createSessionResponse({ role: 'Owner', userId: 'dev-1', displayName: 'Dev Parent' }),
      ),
    );
    const fixture = TestBed.createComponent(CaptureComponent);
    const comp = fixture.componentInstance;
    comp.alias = 'Nana';
    comp.text = 'A memory worth keeping';
    await comp.saveMemory();
    expect(comp.statusMessage()).toBe(
      'Something went wrong on our end. Please try again in a moment.',
    );
    expect(comp.statusMessage()).not.toMatch(/BFF request failed|503|\/api\/memories/);
  });
});
