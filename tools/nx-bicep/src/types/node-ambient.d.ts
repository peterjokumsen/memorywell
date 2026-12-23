/* eslint-disable @typescript-eslint/no-explicit-any */
declare module 'node:fs' {
  export function existsSync(...args: any[]): boolean;
  export function readFileSync(...args: any[]): string;
  export function readdirSync(...args: any[]): any[];
  export function statSync(...args: any[]): any;
  export function mkdirSync(...args: any[]): void;
  export function mkdtempSync(...args: any[]): string;
  export function rmSync(...args: any[]): void;
  export function writeFileSync(...args: any[]): void;
}

declare module 'node:path' {
  export function join(...args: any[]): string;
  export function dirname(...args: any[]): string;
  export function relative(...args: any[]): string;
  export function resolve(...args: any[]): string;
  export function basename(...args: any[]): string;
  export const posix: {
    dirname(path: string): string;
    join(...parts: string[]): string;
    normalize(path: string): string;
    isAbsolute(path: string): boolean;
  };
}

declare module 'node:url' {
  export function fileURLToPath(url: any): string;
}

declare module 'node:os' {
  export function tmpdir(): string;
}

declare module 'node:child_process' {
  export function spawn(...args: any[]): any;
}

declare const process: any;
