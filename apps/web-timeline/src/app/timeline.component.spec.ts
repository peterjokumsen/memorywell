import { TestBed } from "@angular/core/testing";
import { TimelineComponent } from "./timeline.component";

describe("TimelineComponent", () => {
  it("filters memories by query signal", () => {
    const fixture = TestBed.createComponent(TimelineComponent);
    const comp = fixture.componentInstance;
    comp.memories.set([
      {
        id: "1",
        chronicleId: "c1",
        authorName: "Alice",
        authorAlias: "Nana",
        authorRelation: "Grandmother",
        date: "2026-01-01",
        text: "First steps in the garden",
      },
      {
        id: "2",
        chronicleId: "c1",
        authorName: "Bob",
        authorAlias: "Pop",
        authorRelation: "Grandfather",
        date: "2026-01-02",
        text: "Bedtime story",
      },
    ]);
    comp.query.set("garden");
    expect(comp.filteredMemories().length).toBe(1);
    expect(comp.filteredMemories()[0].id).toBe("1");
  });
});
