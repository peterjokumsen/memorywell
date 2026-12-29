import { ensureHostFederation } from './federation';

ensureHostFederation()
  .then(() => import('./bootstrap'))
  .catch((err) => console.error(err));
