import { createWebE2eConfig } from '@memorywell/web-lib-e2e';

export default createWebE2eConfig('web-integrations', import.meta.dirname, {
  includeDashboard: true,
});
