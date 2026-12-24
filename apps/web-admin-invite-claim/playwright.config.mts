import { createWebE2eConfig } from '@memorywell/web-lib-e2e';

export default createWebE2eConfig('web-admin-invite-claim', import.meta.dirname, {
  includeDashboard: true,
});
