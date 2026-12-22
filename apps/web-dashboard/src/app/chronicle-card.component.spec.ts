import { Component } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import type { ChildChronicle } from '@memorywell/ts-lib-domain';
import { ChronicleCardComponent } from './chronicle-card.component';

@Component({ selector: 'mw-test-page', standalone: true, template: '' })
class TestPageComponent {}

describe('ChronicleCardComponent', () => {
  let fixture: ComponentFixture<ChronicleCardComponent>;
  let component: ChronicleCardComponent;

  const chronicle = {
    id: 'c1',
    name: 'Child',
    age: '5',
    avatar: '',
    memoryCount: 3,
    lastActivity: 'today',
  } as ChildChronicle;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [ChronicleCardComponent],
      providers: [
        provideRouter([
          { path: 'timeline', component: TestPageComponent },
          { path: 'chat', component: TestPageComponent },
        ]),
      ],
    }).compileComponents();
    fixture = TestBed.createComponent(ChronicleCardComponent);
    component = fixture.componentInstance;
    fixture.componentRef.setInput('chronicle', chronicle);
  });

  describe('component', () => {
    it('creates the component', () => {
      fixture.detectChanges();
      expect(component).toBeTruthy();
    });
  });

  describe('template', () => {
    beforeEach(() => {
      fixture.detectChanges();
    });

    it('renders the chronicle name, age, memory count, and last activity', () => {
      const text = fixture.nativeElement.textContent;
      expect(text).toContain('Child');
      expect(text).toContain('5');
      expect(text).toContain('3 memories');
      expect(text).toContain('Last activity: today');
    });

    it('uses singular memory wording for a single memory', () => {
      fixture.componentRef.setInput('chronicle', { ...chronicle, memoryCount: 1 });
      fixture.detectChanges();
      expect(fixture.nativeElement.textContent).toContain('1 memory');
      expect(fixture.nativeElement.textContent).not.toContain('1 memories');
    });

    it('emits selectChronicle when View Timeline is clicked', () => {
      const emitted: string[] = [];
      component.selectChronicle.subscribe((id) => emitted.push(id));
      const [timelineLink] = fixture.nativeElement.querySelectorAll('a');
      timelineLink.click();
      expect(emitted).toEqual(['c1']);
    });

    it('emits selectChronicle when Ask Prompter is clicked', () => {
      const emitted: string[] = [];
      component.selectChronicle.subscribe((id) => emitted.push(id));
      const links = fixture.nativeElement.querySelectorAll('a');
      links[1].click();
      expect(emitted).toEqual(['c1']);
    });

    it('hides the Ask Prompter action when the role cannot use Prompter', () => {
      fixture.componentRef.setInput('canPrompt', false);
      fixture.detectChanges();
      expect(fixture.nativeElement.textContent).not.toContain('Ask Prompter');
      expect(fixture.nativeElement.textContent).toContain('View Timeline');
    });
  });
});
