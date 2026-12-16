import { describe, expect, it } from "vitest";
import {
  canContribute,
  canManageCircle,
  canReviewFlags,
  formatCadenceLabel,
  isOwnerRole,
  isValidAlias,
} from "./index";

describe("domain permissions", () => {
  it("grants review and circle management only to Owner", () => {
    expect(isOwnerRole("Owner")).toBe(true);
    expect(canReviewFlags("Owner")).toBe(true);
    expect(canManageCircle("Owner")).toBe(true);

    expect(canReviewFlags("Full Contributor")).toBe(false);
    expect(canManageCircle("Observer")).toBe(false);
  });

  it("allows contribution for Owner and Full Contributor", () => {
    expect(canContribute("Owner")).toBe(true);
    expect(canContribute("Full Contributor")).toBe(true);
    expect(canContribute("Observer")).toBe(false);
    expect(canContribute("Recipient")).toBe(false);
  });
});

describe("cadence and alias helpers", () => {
  it("formats cadence labels", () => {
    expect(formatCadenceLabel("special-occasions")).toBe("Special Occasions");
    expect(formatCadenceLabel("none")).toBe("Paused");
  });

  it("validates display aliases", () => {
    expect(isValidAlias("Nana")).toBe(true);
    expect(isValidAlias("   ")).toBe(false);
    expect(isValidAlias("a".repeat(61))).toBe(false);
  });
});
