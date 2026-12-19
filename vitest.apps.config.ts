import { dirname, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { defineConfig } from 'vitest/config';

const workspaceRoot = dirname(fileURLToPath(import.meta.url));
const projectRoot = process.cwd();

export default defineConfig({
  test: {
    coverage: {
      reportsDirectory: resolve(workspaceRoot, 'coverage', relative(workspaceRoot, projectRoot)),
    },
  },
});
