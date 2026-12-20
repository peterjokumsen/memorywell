const { createFederationConfig } = require('../../tools/web-plugin/federation-config.cjs');

module.exports = createFederationConfig({
  name: 'web-admin-invite-claim',
  exposes: {
    './Routes': './src/app/remote.routes.ts',
  },
});
