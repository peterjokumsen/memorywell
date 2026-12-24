/* eslint-disable @typescript-eslint/no-explicit-any */
declare module 'node:fs' {
  export function existsSync(...args: any[]): boolean;
  export function readdirSync(...args: any[]): any[];
  export function readFileSync(...args: any[]): string;
  export function statSync(...args: any[]): { isFile(): boolean };
  export function mkdirSync(...args: any[]): void;
  export function mkdtempSync(...args: any[]): string;
  export function rmSync(...args: any[]): void;
  export function writeFileSync(...args: any[]): void;
}

declare module 'node:path' {
  export function extname(...args: any[]): string;
  export function isAbsolute(...args: any[]): boolean;
  export function join(...args: any[]): string;
  export function relative(...args: any[]): string;
  export function resolve(...args: any[]): string;
  export const sep: string;
}

declare module 'node:os' {
  export function tmpdir(): string;
}

declare module 'node:child_process' {
  export function spawn(...args: any[]): any;
}

declare const process: any;
