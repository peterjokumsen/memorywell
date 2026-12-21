export const ADMIN_LIST_STYLES = `
  .admin-card {
    border-radius: var(--mw-radius-card);
  }
  .card-toolbar {
    display: flex;
    justify-content: flex-end;
    margin-bottom: 0.75rem;
  }
  .admin-list {
    display: flex;
    flex-direction: column;
    gap: 0.75rem;
    margin: 0;
    padding: 0;
    list-style: none;
  }
  .admin-list-item {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 0.75rem;
    padding: 0.75rem;
    border: 1px solid var(--mw-border);
    border-radius: 12px;
  }
  .item-details {
    display: flex;
    flex-direction: column;
    gap: 0.25rem;
    min-width: 0;
  }
  .item-title {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 0.5rem;
  }
  .item-actions {
    display: flex;
    gap: 0.25rem;
    flex-shrink: 0;
  }
  .title-context {
    color: var(--mw-text-muted);
    font-weight: 400;
  }
  .muted {
    color: var(--mw-text-muted);
  }
  @media (max-width: 640px) {
    .admin-list-item {
      flex-direction: column;
    }
    .item-actions {
      width: 100%;
      justify-content: flex-end;
    }
  }
`;
