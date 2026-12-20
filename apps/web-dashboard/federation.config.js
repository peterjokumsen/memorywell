const { createFederationConfig } = require('@memorywell/web-lib-federation');

module.exports = createFederationConfig({
  name: 'web-dashboard',
  exposes: {
    './Routes': './src/app/remote.routes.ts',
  },
});
