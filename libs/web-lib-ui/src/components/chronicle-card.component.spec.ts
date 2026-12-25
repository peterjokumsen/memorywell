import '@angular/compiler';
import { DestroyRef, Injector, runInInjectionContext } from '@angular/core';
import type { ChildChronicle } from '@memorywell/ts-lib-domain';
import { describe, expect, it } from 'vitest';
import { ChronicleCardComponent } from './chronicle-card.component';

const injector = Injector.create({
  providers: [{ provide: DestroyRef, useValue: { onDestroy: () => () => undefined } }],
});

function create(chronicle: ChildChronicle): ChronicleCardComponent {
  const component = runInInjectionContext(injector, () => new ChronicleCardComponent());
  Object.defineProperty(component, 'chronicle', { value: () => chronicle });
  return component;
}

describe('ChronicleCardComponent', () => {
  const chronicle: ChildChronicle = {
    id: 'c1',
    name: 'Mila',
    age: '3 years',
    avatar: '',
    memoryCount: 2,
    lastActivity: '2026-12-02',
  };

  it('derives initials, localized activity and plural memory count', () => {
    const component = create(chronicle);
    expect(component.initials()).toBe('MI');
    expect(component.memoryCountLabel()).toBe('2 memories');
    expect(component.lastActivityLabel()).toBe('Dec 2, 2026');
  });

  it('uses singular wording and empty-activity fallback', () => {
    const component = create({ ...chronicle, name: 'Child', memoryCount: 1, lastActivity: '' });
    expect(component.initials()).toBe('CH');
    expect(component.memoryCountLabel()).toBe('1 memory');
    expect(component.lastActivityLabel()).toBe('No memories yet');
  });

  it('allows role-gated Prompt action input and emits selection', () => {
    const component = create(chronicle);
    expect(component.canPrompt()).toBe(true);
    let selected = '';
    component.selectChronicle.subscribe((id) => (selected = id));
    component.selectChronicle.emit(chronicle.id);
    expect(selected).toBe('c1');
  });
});
