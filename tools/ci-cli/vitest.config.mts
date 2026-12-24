import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { defineConfig } from 'vitest/config';

const projectRoot = dirname(fileURLToPath(import.meta.url));
const workspaceRoot = resolve(projectRoot, '../..');

export default defineConfig({
  root: workspaceRoot,
  test: {
    include: ['tools/ci-cli/tests/**/*.spec.ts'],
    coverage: {
      provider: 'v8',
      reporter: ['lcov', 'json-summary'],
      reportsDirectory: resolve(workspaceRoot, 'coverage/tools/ci-cli'),
      include: ['tools/ci-cli/memwell_ci/affected_graph_evaluator.ts'],
      exclude: [],
    },
  },
});
