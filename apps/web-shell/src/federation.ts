import { initFederation } from '@angular-architects/native-federation';

let hostInitialization: Promise<void> | null = null;

/**
 * Initializes Native Federation for the host shell only (its local
 * remoteEntry) so Angular shared modules can bootstrap. Remotes are loaded
 * lazily with their own remoteEntry metadata when a remote route is visited.
 */
export function ensureHostFederation(): Promise<void> {
  if (!hostInitialization) {
    hostInitialization = initFederation().then(
      () => undefined,
      (error: unknown) => {
        hostInitialization = null;
        console.warn('Native Federation host initialization warning:', error);
        throw error;
      },
    );
  }
  return hostInitialization;
}
