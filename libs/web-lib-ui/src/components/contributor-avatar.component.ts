import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

export type AvatarSize = 'sm' | 'md' | 'lg';

export function contributorInitials(name: string): string {
  const words = name
    .trim()
    .split(/\s+/)
    .filter((word) => word.length > 0);
  if (words.length === 0) return '?';
  if (words.length === 1) return words[0].slice(0, 2).toUpperCase();
  return `${words[0][0]}${words.at(-1)?.[0] ?? ''}`.toUpperCase();
}

export function avatarTone(name: string): 'forest' | 'sage' | 'terracotta' {
  let hash = 0;
  for (const char of name) {
    hash = (hash * 31 + (char.codePointAt(0) ?? 0)) % 3;
  }
  return (['forest', 'sage', 'terracotta'] as const)[Math.abs(hash) % 3];
}

@Component({
  selector: 'mw-contributor-avatar',
  standalone: true,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <span
      [class]="'mw-avatar mw-avatar--' + size() + ' mw-avatar--' + tone()"
      [attr.role]="label() ? 'img' : null"
      [attr.aria-label]="label() || null"
      [attr.aria-hidden]="label() ? null : 'true'"
    >
      {{ initials() }}
    </span>
  `,
  styles: [
    `
      .mw-avatar {
        display: inline-flex;
        align-items: center;
        justify-content: center;
        flex: 0 0 auto;
        border-radius: var(--mw-radius-pill);
        font-family: var(--mw-font-body);
        font-weight: var(--mw-font-weight-semibold);
        line-height: 1;
        letter-spacing: 0.02em;
        user-select: none;
      }
      .mw-avatar--sm {
        width: 2rem;
        height: 2rem;
        font-size: var(--mw-font-size-xs);
      }
      .mw-avatar--md {
        width: 2.5rem;
        height: 2.5rem;
        font-size: var(--mw-font-size-sm);
      }
      .mw-avatar--lg {
        width: 3rem;
        height: 3rem;
        font-size: var(--mw-font-size-md);
      }
      .mw-avatar--forest {
        background: var(--mw-primary);
        color: var(--mw-on-primary);
      }
      .mw-avatar--sage {
        background: var(--mw-surface-variant);
        color: var(--mw-text);
      }
      .mw-avatar--terracotta {
        background: var(--mw-accent);
        color: var(--mw-on-accent);
      }
    `,
  ],
})
export class ContributorAvatarComponent {
  readonly name = input.required<string>();
  readonly size = input<AvatarSize>('md');
  readonly label = input<string>('');

  readonly initials = computed(() => contributorInitials(this.name()));
  readonly tone = computed(() => avatarTone(this.name()));
}
