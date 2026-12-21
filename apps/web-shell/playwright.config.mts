import { createWebE2eConfig } from '@memorywell/web-lib-e2e';

export default createWebE2eConfig('web-shell', import.meta.dirname, { includeDashboard: true });
