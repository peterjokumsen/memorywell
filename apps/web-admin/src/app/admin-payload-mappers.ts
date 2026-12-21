import type { ChronicleFormPayload } from './chronicle-form.dialog';

export interface ChronicleCreateDetails {
  age?: string;
}

export interface ChronicleUpdatePayload {
  name: string;
  age: string;
}

export function toChronicleCreateDetails(payload: ChronicleFormPayload): ChronicleCreateDetails {
  return payload.age ? { age: payload.age } : {};
}

export function toChronicleUpdatePayload(payload: ChronicleFormPayload): ChronicleUpdatePayload {
  return { name: payload.name, age: payload.age };
}
