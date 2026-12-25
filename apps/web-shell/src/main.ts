import { initFederation } from '@angular-architects/native-federation';

initFederation('/federation.manifest.json')
  .catch((err) => console.warn('Native Federation manifest load warning:', err))
  .then(() => import('./bootstrap'))
  .catch((err) => console.error(err));

// Temporary CI benchmark probe (web scope); close without merge.
