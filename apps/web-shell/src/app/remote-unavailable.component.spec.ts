import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ActivatedRoute } from '@angular/router';
import { describe, expect, it, vi } from 'vitest';
import { RemoteUnavailableComponent } from './remote-unavailable.component';

describe('RemoteUnavailableComponent', () => {
  let fixture: ComponentFixture<RemoteUnavailableComponent>;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [RemoteUnavailableComponent],
      providers: [
        {
          provide: ActivatedRoute,
          useValue: { snapshot: { data: { remote: 'web-timeline' } } },
        },
      ],
    }).compileComponents();
    fixture = TestBed.createComponent(RemoteUnavailableComponent);
    fixture.detectChanges();
  });

  it('renders an accessible error state with a safe reload action', () => {
    const element = fixture.nativeElement as HTMLElement;
    expect(element.querySelector('[role="alert"]')?.textContent).toContain(
      'temporarily unavailable',
    );
    expect(element.textContent).toContain('web-timeline');
    const reload = vi
      .spyOn(fixture.componentInstance, 'reload')
      .mockImplementation(() => undefined);
    (element.querySelector('button') as HTMLButtonElement).click();
    expect(reload).toHaveBeenCalledTimes(1);
  });
});
