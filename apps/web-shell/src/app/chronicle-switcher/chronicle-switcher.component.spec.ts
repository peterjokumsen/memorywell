import { ComponentFixture, TestBed } from '@angular/core/testing';
import type { ChildChronicle } from '@memorywell/ts-lib-domain';
import { beforeEach, describe, expect, it } from 'vitest';
import { ChronicleSwitcherComponent } from './chronicle-switcher.component';

const chronicles: ChildChronicle[] = [
  {
    id: 'c1',
    name: 'Mila',
    age: '3 years',
    avatar: '',
    memoryCount: 2,
    lastActivity: 'today',
  },
  {
    id: 'c2',
    name: 'Theo',
    age: '1 year',
    avatar: '',
    memoryCount: 1,
    lastActivity: 'yesterday',
  },
];

describe('ChronicleSwitcherComponent', () => {
  let fixture: ComponentFixture<ChronicleSwitcherComponent>;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [ChronicleSwitcherComponent],
    }).compileComponents();
    fixture = TestBed.createComponent(ChronicleSwitcherComponent);
    fixture.componentRef.setInput('chronicles', chronicles);
    fixture.componentRef.setInput('activeChronicleId', 'c1');
    fixture.componentRef.setInput('activeChronicleName', 'Mila');
    fixture.detectChanges();
  });

  it('renders the accessible active chronicle control', () => {
    const button = fixture.nativeElement.querySelector(
      'button.chronicle-switch',
    ) as HTMLButtonElement;
    expect(button.getAttribute('aria-label')).toBe('Current chronicle: Mila. Switch chronicle');
    expect(button.textContent).toContain('Mila');
  });

  it('opens the menu, marks the active chronicle and emits selections', async () => {
    const emitted: string[] = [];
    fixture.componentInstance.chronicleSelected.subscribe((id) => emitted.push(id));

    (fixture.nativeElement.querySelector('button.chronicle-switch') as HTMLButtonElement).click();
    fixture.detectChanges();
    await fixture.whenStable();

    const items = Array.from(document.querySelectorAll<HTMLButtonElement>('[role="menuitem"]'));
    expect(items.map((item) => item.textContent?.replace(/\s+/g, '').trim())).toEqual(
      expect.arrayContaining(['Mila✓', 'Theo']),
    );
    const active = items.find((item) => item.textContent?.includes('Mila'));
    expect(active?.getAttribute('aria-pressed')).toBe('true');
    active?.click();
    expect(emitted).toEqual(['c1']);
  });
});
