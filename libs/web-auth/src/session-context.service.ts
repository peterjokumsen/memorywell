import { Injectable, computed, signal } from "@angular/core";
import type { ChildChronicle, Household } from "@memorywell/domain";

export type ThemeMode = "light" | "dark";

@Injectable({ providedIn: "root" })
export class SessionContextService {
  private readonly _households = signal<Household[]>([]);
  private readonly _activeHouseholdId = signal<string | null>(null);
  private readonly _chronicles = signal<ChildChronicle[]>([]);
  private readonly _activeChronicleId = signal<string | null>(null);
  private readonly _theme = signal<ThemeMode>("light");

  readonly households = this._households.asReadonly();
  readonly activeHouseholdId = this._activeHouseholdId.asReadonly();
  readonly chronicles = this._chronicles.asReadonly();
  readonly activeChronicleId = this._activeChronicleId.asReadonly();
  readonly theme = this._theme.asReadonly();

  readonly activeHousehold = computed(
    () => this._households().find((h) => h.id === this._activeHouseholdId()) ?? null,
  );

  readonly activeChronicle = computed(
    () => this._chronicles().find((c) => c.id === this._activeChronicleId()) ?? null,
  );

  setHouseholds(households: Household[]): void {
    this._households.set(households);
    if (!this._activeHouseholdId() && households.length > 0) {
      this._activeHouseholdId.set(households[0].id);
    }
  }

  selectHousehold(householdId: string | null): void {
    this._activeHouseholdId.set(householdId);
  }

  setChronicles(chronicles: ChildChronicle[]): void {
    this._chronicles.set(chronicles);
    if (!this._activeChronicleId() && chronicles.length > 0) {
      this._activeChronicleId.set(chronicles[0].id);
    }
  }

  selectChronicle(chronicleId: string | null): void {
    this._activeChronicleId.set(chronicleId);
  }

  toggleTheme(): void {
    const next: ThemeMode = this._theme() === "light" ? "dark" : "light";
    this._theme.set(next);
    if (typeof document !== "undefined") {
      document.documentElement.setAttribute("data-theme", next);
    }
  }
}
