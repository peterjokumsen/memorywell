import { describe, expect, it, vi } from "vitest";
import { AuthService } from "./auth.service";
import { SessionContextService } from "./session-context.service";

describe("AuthService", () => {
  it("loads principal from /.auth/me", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValue(
        new Response(
          JSON.stringify({ clientPrincipal: { userId: "u1", userDetails: "alice@example.com" } }),
          { status: 200 },
        ),
      );

    const service = new AuthService();
    await service.loadSession(fetchMock);

    expect(service.isAuthenticated()).toBe(true);
    expect(service.principal()?.userDetails).toBe("alice@example.com");
    expect(service.loading()).toBe(false);
  });

  it("supports dev identity override", () => {
    const service = new AuthService();
    service.setDevIdentity("dev-1", "Dev Parent", "Owner");
    expect(service.isAuthenticated()).toBe(true);
    expect(service.currentRole()).toBe("Owner");
  });
});

describe("SessionContextService", () => {
  it("auto-selects first household and chronicle", () => {
    const ctx = new SessionContextService();
    ctx.setHouseholds([{ id: "h1", name: "Family" }]);
    ctx.setChronicles([
      { id: "c1", name: "Leo", age: "3", avatar: "", memoryCount: 5, lastActivity: "Today" },
    ]);

    expect(ctx.activeHousehold()?.id).toBe("h1");
    expect(ctx.activeChronicle()?.id).toBe("c1");
  });
});
