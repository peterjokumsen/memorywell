import { ComponentFixture, TestBed } from '@angular/core/testing';
import type { ChildChronicle, Household } from '@memorywell/ts-lib-domain';
import { vi } from 'vitest';
import { ChroniclesCardComponent } from './chronicles-card.component';

describe('ChroniclesCardComponent', () => {
  let fixture: ComponentFixture<ChroniclesCardComponent>;
  let component: ChroniclesCardComponent;

  const household = { id: 'h1', name: 'Home' } as Household;
  const chronicle = {
    id: 'c1',
    householdId: 'h1',
    name: 'Mila',
    age: '3 years',
    avatar: '',
    memoryCount: 2,
    lastActivity: '',
  } as ChildChronicle;

  function render(
    inputs: {
      chronicles?: ChildChronicle[];
      activeHousehold?: Household | null;
      busy?: boolean;
    } = {},
  ): void {
    fixture.componentRef.setInput('chronicles', inputs.chronicles ?? [chronicle]);
    fixture.componentRef.setInput(
      'activeHousehold',
      inputs.activeHousehold === undefined ? household : inputs.activeHousehold,
    );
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
      imports: [ChroniclesCardComponent],
    }).compileComponents();
    fixture = TestBed.createComponent(ChroniclesCardComponent);
    component = fixture.componentInstance;
  });

  it('renders chronicles for the active household', () => {
    render();

    const text = fixture.nativeElement.textContent as string;
    expect(text).toContain('Chronicles');
    expect(text).toContain('for Home');
    expect(text).toContain('(1)');
    expect(text).toContain('Mila');
    expect(text).toContain('3 years');
    expect(
      fixture.nativeElement.querySelector('button[aria-label="Edit chronicle Mila"]'),
    ).not.toBeNull();
  });

  it('shows a prompt and disables creation when no household is active', () => {
    render({ activeHousehold: null, chronicles: [] });

    const text = fixture.nativeElement.textContent as string;
    expect(text).toContain('Select or create a household to manage chronicles.');
    expect(buttonByText('New chronicle').disabled).toBe(true);
  });

  it('renders the empty state for an active household without chronicles', () => {
    render({ chronicles: [] });

    expect(fixture.nativeElement.textContent).toContain(
      'Create a chronicle for this household to begin collecting memories.',
    );
  });

  it('emits create and edit events', () => {
    const created = vi.fn();
    const edited = vi.fn();
    component.create.subscribe(created);
    component.edit.subscribe(edited);
    render();

    buttonByText('New chronicle').click();
    fixture.nativeElement.querySelector('button[aria-label="Edit chronicle Mila"]').click();

    expect(created).toHaveBeenCalled();
    expect(edited).toHaveBeenCalledWith(chronicle);
  });

  it('disables actions while busy', () => {
    render({ busy: true });

    expect(buttonByText('New chronicle').disabled).toBe(true);
    expect(
      (
        fixture.nativeElement.querySelector(
          'button[aria-label="Edit chronicle Mila"]',
        ) as HTMLButtonElement
      ).disabled,
    ).toBe(true);
  });
});
