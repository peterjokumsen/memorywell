import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import type { ChildChronicle } from '@memorywell/ts-lib-domain';
import { ChronicleCardComponent } from './chronicle-card.component';

describe('ChronicleCardComponent', () => {
  let fixture: ComponentFixture<ChronicleCardComponent>;
  let component: ChronicleCardComponent;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [ChronicleCardComponent],
      providers: [provideRouter([])],
    }).compileComponents();
    fixture = TestBed.createComponent(ChronicleCardComponent);
    component = fixture.componentInstance;
  });

  it('creates the component', () => {
    const chronicle = {
      id: 'c1',
      name: 'Child',
      age: '5',
      avatar: '',
      memoryCount: 3,
      lastActivity: 'today',
    } as ChildChronicle;
    fixture.componentRef.setInput('chronicle', chronicle);
    fixture.detectChanges();
    expect(component).toBeTruthy();
    expect(fixture.nativeElement.textContent).toContain('Child');
  });
});
