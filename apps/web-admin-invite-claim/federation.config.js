const { createFederationConfig } = require('@memorywell/web-lib-federation');

module.exports = createFederationConfig({
  name: 'web-admin-invite-claim',
  exposes: {
    './Routes': './src/app/remote.routes.ts',
  },
});
