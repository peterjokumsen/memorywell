const { createFederationConfig } = require('@memorywell/web-lib-federation');

module.exports = createFederationConfig({
  name: 'web-timeline',
  exposes: {
    './Routes': './src/app/remote.routes.ts',
  },
});
