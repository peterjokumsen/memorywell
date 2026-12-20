const { createFederationConfig } = require('../../tools/web-plugin/federation-config.cjs');

module.exports = createFederationConfig({
  name: 'web-dashboard',
  exposes: {
    './Routes': './src/app/remote.routes.ts',
  },
});
