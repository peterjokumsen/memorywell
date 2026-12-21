import { MatDialog } from '@angular/material/dialog';
import { of } from 'rxjs';
import { describe, expect, it, vi } from 'vitest';
import { openDialog } from './open-dialog';

class TestDialogComponent {}
class OtherDialogComponent {}

describe('openDialog', () => {
  function setup(result: unknown): { dialog: MatDialog; open: ReturnType<typeof vi.fn> } {
    const open = vi.fn().mockReturnValue({ afterClosed: () => of(result) });
    return { dialog: { open } as unknown as MatDialog, open };
  }

  it('opens the component with data and first-tabbable autofocus', async () => {
    const { dialog, open } = setup('value');

    const result = await openDialog(dialog, TestDialogComponent, { name: 'Family' });

    expect(open).toHaveBeenCalledWith(TestDialogComponent, {
      autoFocus: 'first-tabbable',
      data: { name: 'Family' },
    });
    expect(result).toBe('value');
  });

  it('allows config overrides', async () => {
    const { dialog, open } = setup(null);

    await openDialog(dialog, OtherDialogComponent, undefined, { autoFocus: 'dialog' });

    expect(open).toHaveBeenCalledWith(OtherDialogComponent, {
      autoFocus: 'dialog',
      data: undefined,
    });
  });

  it('normalizes undefined and null close results to null', async () => {
    const { dialog } = setup(undefined);
    expect(await openDialog(dialog, TestDialogComponent)).toBeNull();

    const nullSetup = setup(null);
    expect(await openDialog(nullSetup.dialog, TestDialogComponent)).toBeNull();
  });
});
