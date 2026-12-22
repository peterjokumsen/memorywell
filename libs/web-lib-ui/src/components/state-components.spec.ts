import '@angular/compiler';
import { DestroyRef, Injector, runInInjectionContext } from '@angular/core';
import { describe, expect, it } from 'vitest';
import { EmptyStateComponent } from './empty-state.component';
import { ErrorStateComponent } from './error-state.component';
import { LoadingStateComponent } from './loading-state.component';

const injector = Injector.create({
  providers: [
    {
      provide: DestroyRef,
      useValue: { onDestroy: () => () => undefined },
    },
  ],
});

function create<T>(factory: () => T): T {
  return runInInjectionContext(injector, factory);
}

describe('shared state components', () => {
  it('creates empty, loading and error state components with accessible defaults', () => {
    const empty = create(() => new EmptyStateComponent());
    expect(empty.description()).toBe('');
    expect(empty.compact()).toBe(false);

    const loading = create(() => new LoadingStateComponent());
    expect(loading.title()).toBe('Loading…');
    expect(loading.description()).toBe('');

    const error = create(() => new ErrorStateComponent());
    expect(error.title()).toBe('Something went wrong');
    expect(error.description()).toBe('');
    expect(error.retryable()).toBe(false);
    expect(error.retryLabel()).toBe('Try again');
  });

  it('allows error retry emission for action buttons', () => {
    const error = create(() => new ErrorStateComponent());
    let emitted = 0;
    error.retry.subscribe(() => emitted++);
    error.retry.emit();
    expect(emitted).toBe(1);
  });
});
