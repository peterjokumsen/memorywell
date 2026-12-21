import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { SessionContextService } from '@memorywell/web-lib-auth';
import { beforeEach, describe, expect, it } from 'vitest';
import { LockedRecipientComponent } from './locked-recipient.component';

describe('LockedRecipientComponent', () => {
  let fixture: ComponentFixture<LockedRecipientComponent>;
  let session: SessionContextService;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [LockedRecipientComponent],
      providers: [provideRouter([])],
    }).compileComponents();
    session = TestBed.inject(SessionContextService);
    session.setChronicles([]);
    fixture = TestBed.createComponent(LockedRecipientComponent);
  });

  it('shows the generic locked subtitle without an active chronicle', () => {
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain(
      'This chronicle is reserved for a future milestone.',
    );
  });

  it('names the active chronicle in the locked subtitle', () => {
    session.setChronicles([
      {
        id: 'c1',
        name: 'Mila',
        age: '3 years',
        avatar: '',
        memoryCount: 2,
        lastActivity: 'today',
      },
    ]);
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Mila is reserved for a future milestone.');
  });
});
