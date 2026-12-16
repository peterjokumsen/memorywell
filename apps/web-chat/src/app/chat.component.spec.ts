import { TestBed } from '@angular/core/testing';
import { ChatComponent } from './chat.component';

describe('ChatComponent', () => {
  it('starts with a Prompter greeting', () => {
    const fixture = TestBed.createComponent(ChatComponent);
    expect(fixture.componentInstance.messages().length).toBe(1);
    expect(fixture.componentInstance.messages()[0].sender).toBe('prompter');
  });
});
