import { createWebE2eConfig } from '@memorywell/web-lib-e2e';

export default createWebE2eConfig('web-admin', import.meta.dirname, {
  includeDashboard: true,
});
