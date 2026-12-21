import { fileURLToPath } from 'node:url';
import { defineConfig } from 'vitest/config';

export default defineConfig({
  resolve: {
    alias: {
      '@memorywell/ts-lib-domain': fileURLToPath(
        new URL('../ts-lib-domain/src/index.ts', import.meta.url),
      ),
      '@memorywell/ts-lib-api-client': fileURLToPath(
        new URL('../ts-lib-api-client/src/index.ts', import.meta.url),
      ),
    },
  },
});
