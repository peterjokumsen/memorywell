import { TestBed } from "@angular/core/testing";
import { InviteClaimComponent } from "./invite-claim.component";

describe("InviteClaimComponent", () => {
  it("validates invite code and alias before claiming", async () => {
    const fixture = TestBed.createComponent(InviteClaimComponent);
    const comp = fixture.componentInstance;
    await comp.claim();
    expect(comp.statusTone()).toBe("error");
  });
});
