import { join } from 'node:path';
import { afterEach, describe, expect, it } from 'vitest';
import { dotnetLocations } from './dotnet-command.js';

const originalRoot = process.env.DOTNET_ROOT;
const originalX64Root = process.env.DOTNET_ROOT_X64;

afterEach(() => {
  if (originalRoot === undefined) {
    delete process.env.DOTNET_ROOT;
  } else {
    process.env.DOTNET_ROOT = originalRoot;
  }
  if (originalX64Root === undefined) {
    delete process.env.DOTNET_ROOT_X64;
  } else {
    process.env.DOTNET_ROOT_X64 = originalX64Root;
  }
});

describe('dotnetLocations', () => {
  it('prefers configured DOTNET_ROOT locations before system fallbacks', () => {
    process.env.DOTNET_ROOT = '/custom/dotnet';
    process.env.DOTNET_ROOT_X64 = '/custom/dotnet-x64';

    const locations = dotnetLocations();

    expect(locations[0]).toBe(join('/custom/dotnet', 'dotnet'));
    expect(locations[1]).toBe(join('/custom/dotnet-x64', 'dotnet'));
    expect(locations).toContain('/usr/bin/dotnet');
  });
});
