import { describe, it, expect, vi } from "vitest";
import { ApiError, BffClient } from "./index";

describe("BffClient", () => {
  it("lists households with credentials included", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify([{ id: "h1", name: "Smith Family" }]), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );

    const client = new BffClient({ fetchImpl: fetchMock });
    const households = await client.listHouseholds();

    expect(households).toEqual([{ id: "h1", name: "Smith Family" }]);
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/households",
      expect.objectContaining({ credentials: "include" }),
    );
  });

  it("throws ApiError on non-OK response", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ error: "Unauthorized" }), {
        status: 401,
        headers: { "Content-Type": "application/json" },
      }),
    );

    const client = new BffClient({ fetchImpl: fetchMock });
    await expect(client.listHouseholds()).rejects.toBeInstanceOf(ApiError);
  });
});
