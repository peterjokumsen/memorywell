import { afterEach, describe, expect, it, vi } from 'vitest';

const initFederation = vi.fn();

vi.mock('@angular-architects/native-federation', () => ({
  initFederation: (...args: unknown[]) => initFederation(...args),
}));

afterEach(() => {
  vi.restoreAllMocks();
});

describe('ensureHostFederation', () => {
  it('initializes only the host federation once and retries after failure', async () => {
    vi.resetModules();
    initFederation.mockReset();
    initFederation.mockRejectedValueOnce(new Error('host metadata down')).mockResolvedValueOnce({});
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => undefined);
    const { ensureHostFederation } = await import('./federation');

    await expect(ensureHostFederation()).rejects.toThrow('host metadata down');
    await expect(ensureHostFederation()).resolves.toBeUndefined();
    await ensureHostFederation();

    expect(initFederation).toHaveBeenCalledTimes(2);
    expect(initFederation).toHaveBeenNthCalledWith(1);
    expect(warn).toHaveBeenCalledWith(
      'Native Federation host initialization warning:',
      expect.any(Error),
    );
  });
});
