import { TestBed } from "@angular/core/testing";
import { CaptureComponent } from "./capture.component";

describe("CaptureComponent", () => {
  it("validates empty memory submission", async () => {
    const fixture = TestBed.createComponent(CaptureComponent);
    const comp = fixture.componentInstance;
    comp.text = "   ";
    await comp.saveMemory();
    expect(comp.statusTone()).toBe("error");
  });
});
