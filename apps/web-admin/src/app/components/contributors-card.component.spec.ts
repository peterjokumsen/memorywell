import { ComponentFixture, TestBed } from '@angular/core/testing';
import type { Contributor } from '@memorywell/ts-lib-domain';
import { vi } from 'vitest';
import { ContributorsCardComponent } from './contributors-card.component';

describe('ContributorsCardComponent', () => {
  let fixture: ComponentFixture<ContributorsCardComponent>;
  let component: ContributorsCardComponent;

  const contributor = {
    id: 'p1',
    householdId: 'h1',
    name: 'June Hansen',
    canonicalRelation: 'Grandmother',
    displayAlias: { c1: 'Grandma June' },
    role: 'Owner',
  } as Contributor;

  function render(
    inputs: {
      contributors?: Contributor[];
      activeChronicleId?: string | null;
      hasActiveHousehold?: boolean;
      busy?: boolean;
    } = {},
  ): void {
    fixture.componentRef.setInput('contributors', inputs.contributors ?? [contributor]);
    fixture.componentRef.setInput('activeChronicleId', inputs.activeChronicleId ?? null);
    fixture.componentRef.setInput('hasActiveHousehold', inputs.hasActiveHousehold ?? true);
    fixture.componentRef.setInput('busy', inputs.busy ?? false);
    fixture.detectChanges();
  }

  function buttonByText(label: string): HTMLButtonElement {
    const button = Array.from(
      fixture.nativeElement.querySelectorAll('button') as NodeListOf<HTMLButtonElement>,
    ).find((item) => item.textContent?.trim() === label);
    expect(button, `button "${label}"`).toBeDefined();
    return button as HTMLButtonElement;
  }

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [ContributorsCardComponent],
    }).compileComponents();
    fixture = TestBed.createComponent(ContributorsCardComponent);
    component = fixture.componentInstance;
  });

  it('renders per-chronicle aliases without object stringification', () => {
    const withMultipleAliases = {
      ...contributor,
      displayAlias: { c1: 'Gaga', c2: 'Granny' },
    } as Contributor;
    render({ contributors: [withMultipleAliases], activeChronicleId: 'c2' });

    const text = fixture.nativeElement.textContent as string;
    expect(text).toContain('Granny');
    expect(text).not.toContain('[object Object]');
    expect(
      fixture.nativeElement.querySelector('button[aria-label="Edit contributor Granny"]'),
    ).not.toBeNull();
  });

  it('shows a prompt and disables creation when no household is active', () => {
    render({ hasActiveHousehold: false, contributors: [] });

    const text = fixture.nativeElement.textContent as string;
    expect(text).toContain('Select or create a household to manage contributors.');
    expect(buttonByText('Add contributor').disabled).toBe(true);
  });

  it('renders the empty state for an active household without contributors', () => {
    render({ contributors: [] });

    expect(fixture.nativeElement.textContent).toContain(
      'Add a contributor to this household to start sharing memories.',
    );
  });

  it('emits create and edit events', () => {
    const created = vi.fn();
    const edited = vi.fn();
    component.create.subscribe(created);
    component.edit.subscribe(edited);
    render();

    buttonByText('Add contributor').click();
    fixture.nativeElement
      .querySelector('button[aria-label="Edit contributor Grandma June"]')
      .click();

    expect(created).toHaveBeenCalled();
    expect(edited).toHaveBeenCalledWith(contributor);
  });

  it('disables actions while busy', () => {
    render({ busy: true });

    expect(buttonByText('Add contributor').disabled).toBe(true);
    expect(
      (
        fixture.nativeElement.querySelector(
          'button[aria-label="Edit contributor Grandma June"]',
        ) as HTMLButtonElement
      ).disabled,
    ).toBe(true);
  });
});
