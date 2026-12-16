import type { Cadence } from "./models";

export interface CadenceOption {
  value: Cadence;
  label: string;
  description: string;
}

export const CADENCE_OPTIONS: readonly CadenceOption[] = [
  {
    value: "weekly",
    label: "Weekly",
    description: "A gentle prompt once a week",
  },
  {
    value: "monthly",
    label: "Monthly",
    description: "One thoughtful reflection each month",
  },
  {
    value: "special-occasions",
    label: "Special Occasions",
    description: "Birthdays, holidays, and key milestones",
  },
  {
    value: "none",
    label: "Paused",
    description: "No scheduled prompts (contribute anytime)",
  },
];

export function formatCadenceLabel(cadence: Cadence): string {
  return CADENCE_OPTIONS.find((opt) => opt.value === cadence)?.label ?? cadence;
}

export function isValidAlias(alias: string): boolean {
  const trimmed = alias.trim();
  return trimmed.length >= 1 && trimmed.length <= 60;
}
