/* eslint-disable @typescript-eslint/no-explicit-any */
declare module 'node:fs' {
  export function existsSync(...args: any[]): boolean;
  export function readFileSync(...args: any[]): string;
  export function mkdirSync(...args: any[]): void;
  export function mkdtempSync(...args: any[]): string;
  export function rmSync(...args: any[]): void;
  export function writeFileSync(...args: any[]): void;
}

declare module 'node:path' {
  export function join(...args: any[]): string;
}

declare module 'node:os' {
  export function tmpdir(): string;
}

declare module 'node:child_process' {
  export function spawn(...args: any[]): any;
}

declare const process: any;
