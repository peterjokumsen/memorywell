import { TestBed } from '@angular/core/testing';
import { describe, expect, it } from 'vitest';
import { DashboardAffectedComponent } from './dashboard-affected.component';
import { DashboardOverviewComponent } from './dashboard-overview.component';
import {
  FAILED_DASHBOARD_FIXTURE,
  GREEN_DASHBOARD_FIXTURE,
  NO_AFFECTED_DASHBOARD_FIXTURE,
  PARTIAL_DASHBOARD_FIXTURE,
  makeDashboardFixture,
} from './fixtures';

describe('DashboardOverviewComponent', () => {
  it('renders failure-first gate status, failed checks, candidate context and links', async () => {
    await TestBed.configureTestingModule({
      imports: [DashboardOverviewComponent],
    }).compileComponents();
    const fixture = TestBed.createComponent(DashboardOverviewComponent);
    fixture.componentRef.setInput('report', FAILED_DASHBOARD_FIXTURE);
    fixture.detectChanges();
    const element = fixture.nativeElement as HTMLElement;

    expect(element.querySelector('[role="alert"]')?.textContent).toContain('Required gate failed');
    expect(element.textContent).toContain('Failed or blocked required checks');
    expect(element.textContent).toContain('Required gate failed because validate did not succeed');
    expect(element.textContent).toContain(FAILED_DASHBOARD_FIXTURE.candidate.sha);
    expect(element.textContent).toContain('PR #343');
    expect(element.textContent).toContain('Check matrix');
    expect(element.textContent).toContain('Unified Nx validation');
    expect(element.querySelector('a[href*="actions/runs/51279026798"]')).not.toBeNull();
  });

  it('shows passing and unknown/no-affected context truthfully', async () => {
    await TestBed.configureTestingModule({
      imports: [DashboardOverviewComponent],
    }).compileComponents();
    const fixture = TestBed.createComponent(DashboardOverviewComponent);
    fixture.componentRef.setInput('report', NO_AFFECTED_DASHBOARD_FIXTURE);
    fixture.detectChanges();
    const element = fixture.nativeElement as HTMLElement;
    expect(element.textContent).toContain('Yes — verified no affected tasks');
    expect(element.textContent).toContain('affected');
    expect(element.querySelector('[role="alert"]')).toBeNull();

    fixture.componentRef.setInput(
      'report',
      makeDashboardFixture({ noAffected: null, gate: { status: 'unknown' } }),
    );
    fixture.detectChanges();
    expect(element.textContent).toContain('Unknown — task metadata unavailable or incomplete');
    expect(element.querySelector('[role="alert"]')?.textContent).toContain('not success');
  });
});

describe('DashboardAffectedComponent', () => {
  it('collapses identical incremental/cumulative sets and expands on demand', async () => {
    await TestBed.configureTestingModule({
      imports: [DashboardAffectedComponent],
    }).compileComponents();
    const fixture = TestBed.createComponent(DashboardAffectedComponent);
    fixture.componentRef.setInput('report', GREEN_DASHBOARD_FIXTURE);
    fixture.detectChanges();
    const element = fixture.nativeElement as HTMLElement;

    expect(element.textContent).toContain('Incremental and cumulative (identical sets)');
    expect(element.querySelectorAll('.scope-card')).toHaveLength(1);
    const toggle = Array.from(element.querySelectorAll<HTMLButtonElement>('button')).find(
      (button) => button.textContent?.includes('Show both scopes separately'),
    );
    toggle!.click();
    fixture.detectChanges();
    expect(element.querySelectorAll('.scope-card')).toHaveLength(2);
    expect(element.textContent).toContain('Incremental scope');
    expect(element.textContent).toContain('Cumulative scope');
  });

  it('filters project names, targets and distinguishes unknown/empty/full fallback evidence', async () => {
    await TestBed.configureTestingModule({
      imports: [DashboardAffectedComponent],
    }).compileComponents();
    const fixture = TestBed.createComponent(DashboardAffectedComponent);
    fixture.componentRef.setInput('report', GREEN_DASHBOARD_FIXTURE);
    fixture.detectChanges();
    const element = fixture.nativeElement as HTMLElement;

    const search = element.querySelector<HTMLInputElement>('[data-testid="affected-search"]')!;
    search.value = 'web';
    search.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    expect(element.textContent).toContain('web-dashboard');
    expect(element.textContent).not.toContain('ci-cli');

    fixture.componentInstance.updateTarget('build');
    fixture.detectChanges();
    expect(element.textContent).toContain('Showing 1 of 3 affected projects');

    fixture.componentInstance.updateTarget('');
    fixture.componentInstance.updateSearch('');
    fixture.componentRef.setInput('report', PARTIAL_DASHBOARD_FIXTURE);
    fixture.detectChanges();
    expect(element.textContent).toContain('Affected project list unknown or partial');
    expect(element.textContent).toContain('do not treat this list as complete');

    fixture.componentRef.setInput('report', NO_AFFECTED_DASHBOARD_FIXTURE);
    fixture.detectChanges();
    expect(element.textContent).toContain('Verified no-affected run');
    expect(element.textContent).toContain('Verified empty affected scope (0 projects)');

    fixture.componentRef.setInput(
      'report',
      makeDashboardFixture({
        scope: { mode: 'full', reason: 'main-or-manual-full', overlap: { available: false } },
      }),
    );
    fixture.detectChanges();
    expect(element.textContent).toContain('Full-scope validation fallback');
  });
});
