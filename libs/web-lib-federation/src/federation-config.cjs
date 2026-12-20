const path = require('node:path');
const { withNativeFederation, shareAll } = require('@angular-architects/native-federation/config');

const workspaceRoot = path.resolve(__dirname, '../../..');

const sharedWorkspaceLibs = [
  '@memorywell/ts-lib-domain',
  '@memorywell/web-lib-auth',
  '@memorywell/web-lib-ui',
];

/**
 * Builds a Native Federation config for an app.
 *
 * The web executor runs Angular CLI from the app folder, so its inferred project
 * path is the app rather than the workspace root. Passing the root explicitly and
 * keeping @angular/* secondaries ensures every app shares one Angular instance.
 */
function createFederationConfig({ name, exposes }) {
  const shared = shareAll(
    {
      singleton: true,
      strictVersion: true,
      requiredVersion: 'auto',
    },
    { projectPath: workspaceRoot },
  );

  for (const [pkg, config] of Object.entries(shared)) {
    if (pkg.startsWith('@angular/')) {
      shared[pkg] = { ...config, includeSecondaries: { keepAll: true } };
    }
  }

  return withNativeFederation({
    name,
    ...(exposes ? { exposes } : {}),
    shared,
    sharedMappings: sharedWorkspaceLibs,
    skip: ['rxjs/ajax', 'rxjs/fetch', 'rxjs/testing', 'rxjs/webSocket', '@angular/cdk/schematics'],
    features: { denseExternals: true },
  });
}

module.exports = { createFederationConfig };
