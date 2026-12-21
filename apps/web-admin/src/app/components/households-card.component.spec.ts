import { ComponentFixture, TestBed } from '@angular/core/testing';
import type { Household } from '@memorywell/ts-lib-domain';
import { vi } from 'vitest';
import { HouseholdsCardComponent } from './households-card.component';

describe('HouseholdsCardComponent', () => {
  let fixture: ComponentFixture<HouseholdsCardComponent>;
  let component: HouseholdsCardComponent;

  const household = { id: 'h1', name: 'Home' } as Household;
  const household2 = { id: 'h2', name: 'Second Home' } as Household;

  function render(
    inputs: {
      households?: Household[];
      activeHouseholdId?: string | null;
      busy?: boolean;
    } = {},
  ): void {
    fixture.componentRef.setInput('households', inputs.households ?? [household, household2]);
    fixture.componentRef.setInput('activeHouseholdId', inputs.activeHouseholdId ?? 'h1');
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
      imports: [HouseholdsCardComponent],
    }).compileComponents();
    fixture = TestBed.createComponent(HouseholdsCardComponent);
    component = fixture.componentInstance;
  });

  it('renders household names, count, active badge, and actions', () => {
    render();

    const text = fixture.nativeElement.textContent as string;
    expect(text).toContain('Households (2)');
    expect(text).toContain('Home');
    expect(text).toContain('Second Home');
    expect(text).toContain('Active');
    expect(text).toContain('Use');
    expect(
      fixture.nativeElement.querySelector('button[aria-label="Edit household Home"]'),
    ).not.toBeNull();
    expect(
      fixture.nativeElement.querySelector('button[aria-label="Make Second Home active"]'),
    ).not.toBeNull();
    expect(fixture.nativeElement.querySelector('button[aria-label="Make Home active"]')).toBeNull();
  });

  it('renders the empty state when there are no households', () => {
    render({ households: [], activeHouseholdId: null });

    const text = fixture.nativeElement.textContent as string;
    expect(text).toContain('Households (0)');
    expect(text).toContain('No households yet. Create one to start organizing chronicles.');
  });

  it('emits create, selectHousehold, and edit events', () => {
    const created = vi.fn();
    const selected = vi.fn();
    const edited = vi.fn();
    component.create.subscribe(created);
    component.selectHousehold.subscribe(selected);
    component.edit.subscribe(edited);
    render();

    buttonByText('New household').click();
    buttonByText('Use').click();
    fixture.nativeElement.querySelector('button[aria-label="Edit household Home"]').click();

    expect(created).toHaveBeenCalled();
    expect(selected).toHaveBeenCalledWith('h2');
    expect(edited).toHaveBeenCalledWith(household);
  });

  it('disables actions while busy', () => {
    render({ busy: true });

    expect(buttonByText('New household').disabled).toBe(true);
    expect((buttonByText('Use') as HTMLButtonElement).disabled).toBe(true);
    expect(
      (
        fixture.nativeElement.querySelector(
          'button[aria-label="Edit household Home"]',
        ) as HTMLButtonElement
      ).disabled,
    ).toBe(true);
  });
});
