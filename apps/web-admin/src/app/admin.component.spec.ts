import { TestBed } from "@angular/core/testing";
import { AdminComponent } from "./admin.component";

describe("AdminComponent", () => {
  it("validates missing household/name on createChronicle", async () => {
    const fixture = TestBed.createComponent(AdminComponent);
    const comp = fixture.componentInstance;
    await comp.createChronicle();
    expect(comp.statusTone()).toBe("error");
  });
});
