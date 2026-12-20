import { TestBed } from '@angular/core/testing';
import {
  ApiError,
  defaultBffClient,
  friendlyMessageForStatus,
} from '@memorywell/ts-lib-api-client';
import { SessionContextService } from '@memorywell/web-lib-auth';
import { vi } from 'vitest';
import { AdminComponent } from './admin.component';

describe('AdminComponent', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('validates missing household/name on createChronicle', async () => {
    const fixture = TestBed.createComponent(AdminComponent);
    const comp = fixture.componentInstance;
    await comp.createChronicle();
    expect(comp.statusTone()).toBe('error');
  });

  it('shows a friendly API error when loading contributors fails', async () => {
    vi.spyOn(defaultBffClient, 'listContributors').mockRejectedValue(
      new ApiError(503, friendlyMessageForStatus(503), undefined, {
        path: '/api/contributors',
        technicalMessage: 'BFF request failed (503): /api/contributors',
      }),
    );
    const fixture = TestBed.createComponent(AdminComponent);
    TestBed.inject(SessionContextService).selectHousehold('h1');
    await fixture.componentInstance.ngOnInit();
    expect(fixture.componentInstance.statusMessage()).toBe(
      'Something went wrong on our end. Please try again in a moment.',
    );
    expect(fixture.componentInstance.statusMessage()).not.toMatch(
      /BFF request failed|503|\/api\/contributors/,
    );
  });

  it('uses a friendly fallback when creating a chronicle fails', async () => {
    vi.spyOn(defaultBffClient, 'createChronicle').mockRejectedValue(new Error('boom'));
    const fixture = TestBed.createComponent(AdminComponent);
    const comp = fixture.componentInstance;
    TestBed.inject(SessionContextService).selectHousehold('h1');
    comp.chronicleName = 'Child';
    await comp.createChronicle();
    expect(comp.statusMessage()).toBe('We could not create the chronicle. Please try again.');
    expect(comp.statusMessage()).not.toContain('boom');
  });
});
