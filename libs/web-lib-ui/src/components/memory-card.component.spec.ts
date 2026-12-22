import '@angular/compiler';
import { DestroyRef, Injector, runInInjectionContext } from '@angular/core';
import { describe, expect, it } from 'vitest';
import { MemoryCardComponent } from './memory-card.component';

const injector = Injector.create({
  providers: [{ provide: DestroyRef, useValue: { onDestroy: () => () => undefined } }],
});

describe('MemoryCardComponent', () => {
  it('creates the component with privacy inputs and output', () => {
    const component = runInInjectionContext(injector, () => new MemoryCardComponent());
    expect(component).toBeTruthy();
    let emitted = 0;
    component.togglePrivacy.subscribe(() => emitted++);
    component.togglePrivacy.emit({
      id: 'm1',
      chronicleId: 'c1',
      authorName: 'June',
      authorAlias: 'Nana',
      authorRelation: 'Grandmother',
      date: '2026-12-01',
      text: 'A memory',
    });
    expect(emitted).toBe(1);
  });
});
