import '@angular/compiler';
import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import {
  ChronicleCardComponent,
  ContributorAvatarComponent,
  EmptyStateComponent,
  MemoryCardComponent,
  PageHeaderComponent,
  StatusBadgeComponent,
  StatusBannerComponent,
  avatarTone,
  contributorInitials,
} from './index';

describe('web-lib-ui exports', () => {
  it('defines the shared primitives', () => {
    expect(PageHeaderComponent).toBeDefined();
    expect(StatusBannerComponent).toBeDefined();
    expect(EmptyStateComponent).toBeDefined();
    expect(MemoryCardComponent).toBeDefined();
    expect(ChronicleCardComponent).toBeDefined();
    expect(ContributorAvatarComponent).toBeDefined();
    expect(StatusBadgeComponent).toBeDefined();
  });

  it('derives contributor avatar initials', () => {
    expect(contributorInitials('June Hansen')).toBe('JH');
    expect(contributorInitials('  Grandma   June  ')).toBe('GJ');
    expect(contributorInitials('Nana')).toBe('NA');
    expect(contributorInitials('')).toBe('?');
  });

  it('derives deterministic avatar tones', () => {
    expect(avatarTone('A')).toBe('terracotta');
    expect(avatarTone('B')).toBe('forest');
    expect(avatarTone('C')).toBe('sage');
    expect(avatarTone('😀')).toBe('sage');
  });
});

describe('shared design tokens', () => {
  const theme = readFileSync(new URL('./styles/_theme.scss', import.meta.url), 'utf8');

  it('defines the approved family-keepsake palette', () => {
    expect(theme).toContain('--mw-parchment: #f7f4ed');
    expect(theme).toContain('--mw-forest: #315b46');
    expect(theme).toContain('--mw-sage: #dde7d9');
    expect(theme).toContain('--mw-terracotta: #bc795f');
    expect(theme).toContain('--mw-charcoal: #292f2b');
  });

  it('defines semantic typography, spacing, surfaces, shape, elevation, actions and breakpoints', () => {
    for (const token of [
      '--mw-font-display',
      '--mw-font-body',
      '--mw-space-4',
      '--mw-surface:',
      '--mw-radius-card',
      '--mw-elevation-1',
      '--mw-action-height-md',
      '--mw-touch-target',
      '--mw-breakpoint-md: 768px',
      '--mw-breakpoint-lg: 1024px',
      '--mw-focus-ring',
      '--mw-success-bg',
      '--mw-error-bg',
    ]) {
      expect(theme).toContain(token);
    }
  });

  it('provides dark theme overrides and reduced-motion support', () => {
    expect(theme).toContain("[data-theme='dark']");
    expect(theme).toContain('prefers-reduced-motion');
    expect(theme).toContain(':focus-visible');
  });
});
