import type { Role } from '@memorywell/ts-lib-domain';

export const ROLE_OPTIONS: readonly Role[] = ['Owner', 'Full Contributor', 'Observer', 'Recipient'];

export const ADMIN_DIALOG_STYLES = `
  .full-width {
    width: 100%;
    min-width: min(320px, 75vw);
  }
  .dialog-form {
    display: flex;
    flex-direction: column;
  }
  .dialog-fields {
    display: flex;
    flex-direction: column;
    gap: 0.25rem;
  }
  .dialog-error {
    margin: 0.25rem 0 0;
    color: #c94a4a;
    font-size: 0.875rem;
  }
`;
