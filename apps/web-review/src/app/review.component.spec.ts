import { TestBed } from '@angular/core/testing';
import { ReviewComponent } from './review.component';

describe('ReviewComponent', () => {
  it('renders empty review queue initially', () => {
    const fixture = TestBed.createComponent(ReviewComponent);
    expect(fixture.componentInstance.flags()).toEqual([]);
  });
});
