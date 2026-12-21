import type { Type } from '@angular/core';
import type { MatDialogConfig } from '@angular/material/dialog';
import { MatDialog } from '@angular/material/dialog';
import { firstValueFrom } from 'rxjs';

export async function openDialog<TComponent, TData, TResult>(
  dialog: MatDialog,
  component: Type<TComponent>,
  data?: TData,
  config: MatDialogConfig<TData> = {},
): Promise<TResult | null> {
  const ref = dialog.open<TComponent, TData, TResult | null>(component, {
    autoFocus: 'first-tabbable',
    ...config,
    data,
  });
  return (await firstValueFrom(ref.afterClosed())) ?? null;
}
