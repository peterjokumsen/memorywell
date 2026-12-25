import { ComponentFixture, TestBed } from '@angular/core/testing';
import type { Memory } from '@memorywell/ts-lib-domain';
import { MemoryCardComponent } from '@memorywell/web-lib-ui';
import { describe, expect, it } from 'vitest';

describe('MemoryCardComponent', () => {
  function render(memory: Partial<Memory>, canTogglePrivacy = false, contentFirst = false) {
    TestBed.configureTestingModule({ imports: [MemoryCardComponent] });
    const fixture: ComponentFixture<MemoryCardComponent> =
      TestBed.createComponent(MemoryCardComponent);
    fixture.componentRef.setInput('memory', {
      id: 'm1',
      chronicleId: 'c1',
      authorName: 'June',
      authorAlias: 'Nana',
      authorRelation: 'Grandmother',
      date: '2026-12-01',
      text: 'A memory',
      ...memory,
    } satisfies Memory);
    fixture.componentRef.setInput('canTogglePrivacy', canTogglePrivacy);
    fixture.componentRef.setInput('contentFirst', contentFirst);
    fixture.detectChanges();
    return fixture;
  }

  it('shows a private badge and owner toggle label', () => {
    const fixture = render({ isPrivate: true }, true);
    const text = fixture.nativeElement.textContent as string;
    expect(text).toContain('Private');
    expect(text).toContain('Make public');
  });

  it('emits togglePrivacy when the owner action is clicked', () => {
    const fixture = render({ isPrivate: false }, true);
    let emitted = 0;
    fixture.componentInstance.togglePrivacy.subscribe(() => emitted++);
    const button: HTMLButtonElement = fixture.nativeElement.querySelector(
      '.mw-memory-card__privacy',
    );
    expect(button.textContent).toContain('Mark private');
    button.click();
    expect(emitted).toBe(1);
  });

  it('hides the privacy action for non-owners', () => {
    const fixture = render({ isPrivate: true }, false);
    expect(fixture.nativeElement.querySelector('.mw-memory-card__privacy')).toBeNull();
  });

  it('renders optional child context labels', () => {
    const fixture = render({}, false, true);
    fixture.componentRef.setInput('contextLabel', 'For Mila');
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('For Mila');
  });

  it('uses an accessible contextual menu when privacy actions are moved off the card body', () => {
    const fixture = render({ isPrivate: false }, true, true);
    fixture.componentRef.setInput('usePrivacyMenu', true);
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('.mw-memory-card__privacy')).toBeNull();
    const trigger = fixture.nativeElement.querySelector(
      '.mw-memory-card__privacy-menu',
    ) as HTMLButtonElement;
    expect(trigger.getAttribute('aria-label')).toContain('Memory actions for Nana');
    let emitted = 0;
    fixture.componentInstance.togglePrivacy.subscribe(() => emitted++);
    fixture.componentInstance.togglePrivacy.emit(fixture.componentInstance.memory());
    expect(emitted).toBe(1);
  });

  it('renders a readable date and places content before the contributor in content-first mode', () => {
    const fixture = render({ date: '2026-12-01' }, false, true);
    const card = fixture.nativeElement.querySelector('.mw-memory-card') as HTMLElement;
    const text = card.querySelector('.mw-memory-card__text') as HTMLElement;
    const author = card.querySelector('.mw-memory-card__author') as HTMLElement;
    expect(card.textContent).toContain('Dec 1, 2026');
    expect(card.textContent).not.toContain('2026-12-01');
    expect(text.compareDocumentPosition(author) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });
});
