const { createFederationConfig } = require('@memorywell/web-lib-federation');

module.exports = createFederationConfig({
  name: 'web-capture',
  exposes: {
    './Routes': './src/app/remote.routes.ts',
  },
});
