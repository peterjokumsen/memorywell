import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ActivatedRoute, provideRouter } from '@angular/router';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { RemoteUnavailableComponent } from './remote-unavailable.component';

describe('RemoteUnavailableComponent', () => {
  let fixture: ComponentFixture<RemoteUnavailableComponent>;

  beforeEach(async () => {
    vi.spyOn(console, 'error').mockImplementation(() => undefined);
    await TestBed.configureTestingModule({
      imports: [RemoteUnavailableComponent],
      providers: [
        provideRouter([]),
        {
          provide: ActivatedRoute,
          useValue: { snapshot: { data: { remote: 'web-timeline' } } },
        },
      ],
    }).compileComponents();
    fixture = TestBed.createComponent(RemoteUnavailableComponent);
    fixture.detectChanges();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('renders a human-readable error without exposing the remote module name', () => {
    const element = fixture.nativeElement as HTMLElement;
    expect(element.querySelector('[role="alert"]')?.textContent).toContain(
      'This page could not load',
    );
    expect(element.textContent).not.toContain('web-timeline');
    expect(element.textContent).not.toMatch(/micro-frontend|module/i);
    expect(element.querySelector('a[href="/"]')?.textContent).toContain('Back to MemoryWell');
    expect(console.error).toHaveBeenCalledWith(
      '[remote-unavailable] Failed to load remote module',
      { remote: 'web-timeline' },
    );
  });

  it('offers a reload action', () => {
    const reload = vi
      .spyOn(fixture.componentInstance, 'reload')
      .mockImplementation(() => undefined);
    const buttons = Array.from(
      fixture.nativeElement.querySelectorAll('button') as NodeListOf<HTMLButtonElement>,
    );
    const button = buttons.find((candidate) => candidate.textContent?.includes('Reload page'));
    expect(button).toBeDefined();
    button?.click();
    expect(reload).toHaveBeenCalledTimes(1);
  });
});
