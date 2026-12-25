export const ADMIN_LIST_STYLES = `
  .admin-section {
    min-width: 0;
    padding: var(--mw-space-4);
    border: 1px solid var(--mw-border);
    border-radius: var(--mw-radius-card);
    background: var(--mw-surface);
    box-shadow: var(--mw-elevation-1);
  }
  .section-header {
    display: flex;
    flex-wrap: wrap;
    align-items: flex-end;
    justify-content: space-between;
    gap: var(--mw-space-3);
    margin-bottom: var(--mw-space-4);
  }
  .section-heading {
    min-width: 0;
  }
  .section-eyebrow {
    margin: 0 0 var(--mw-space-1);
    color: var(--mw-primary);
    font-size: var(--mw-font-size-xs);
    font-weight: var(--mw-font-weight-semibold);
    letter-spacing: var(--mw-letter-spacing-wide);
    text-transform: uppercase;
  }
  .section-title {
    margin: 0;
    font-family: var(--mw-font-display);
    font-size: var(--mw-font-size-xl);
    font-weight: var(--mw-font-weight-semibold);
    overflow-wrap: anywhere;
  }
  .section-description {
    margin: var(--mw-space-1) 0 0;
    color: var(--mw-text-muted);
    font-size: var(--mw-font-size-sm);
  }
  .title-context {
    color: var(--mw-text-muted);
    font-family: var(--mw-font-body);
    font-size: var(--mw-font-size-sm);
    font-weight: 400;
  }
  .admin-list {
    display: flex;
    flex-direction: column;
    gap: var(--mw-space-2);
    margin: 0;
    padding: 0;
    list-style: none;
  }
  .admin-list-item {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: var(--mw-space-3);
    min-width: 0;
    padding: var(--mw-space-3);
    border: 1px solid var(--mw-border);
    border-radius: var(--mw-radius-md);
    background: var(--mw-bg);
  }
  .item-details {
    display: flex;
    align-items: flex-start;
    gap: var(--mw-space-3);
    flex: 1 1 auto;
    min-width: 0;
  }
  .item-copy {
    display: flex;
    flex-direction: column;
    gap: var(--mw-space-1);
    min-width: 0;
  }
  .item-title {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: var(--mw-space-2);
    min-width: 0;
    overflow-wrap: anywhere;
  }
  .item-actions {
    display: flex;
    flex-wrap: wrap;
    justify-content: flex-end;
    gap: var(--mw-space-2);
    flex-shrink: 0;
  }
  .item-actions button {
    min-height: var(--mw-touch-target);
  }
  .muted {
    color: var(--mw-text-muted);
    font-size: var(--mw-font-size-sm);
    overflow-wrap: anywhere;
  }
  @media (max-width: 640px) {
    .admin-section {
      padding: var(--mw-space-3);
    }
    .admin-list-item {
      flex-direction: column;
    }
    .item-actions {
      width: 100%;
      justify-content: flex-start;
    }
  }
`;
