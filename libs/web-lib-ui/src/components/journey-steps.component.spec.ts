import '@angular/compiler';
import { DestroyRef, Injector, runInInjectionContext } from '@angular/core';
import { describe, expect, it } from 'vitest';
import { JourneyStepsComponent } from './journey-steps.component';

const injector = Injector.create({
  providers: [{ provide: DestroyRef, useValue: { onDestroy: () => () => undefined } }],
});

describe('JourneyStepsComponent', () => {
  it('creates with a default accessible label and accepts step data elsewhere', () => {
    const component = runInInjectionContext(injector, () => new JourneyStepsComponent());
    expect(component).toBeTruthy();
    expect(component.label()).toBe('Getting started');
  });
});
