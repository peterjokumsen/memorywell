import '@angular/compiler';
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';
import {
  ChronicleCardComponent,
  ContributorAvatarComponent,
  EmptyStateComponent,
  ErrorStateComponent,
  JourneyStepsComponent,
  LoadingStateComponent,
  MemoryCardComponent,
  PageHeaderComponent,
  StatusBadgeComponent,
  StatusBannerComponent,
  avatarTone,
  contributorInitials,
  formatReadableDate,
} from './index';

describe('web-lib-ui exports', () => {
  it('defines the shared primitives', () => {
    expect(PageHeaderComponent).toBeDefined();
    expect(StatusBannerComponent).toBeDefined();
    expect(EmptyStateComponent).toBeDefined();
    expect(LoadingStateComponent).toBeDefined();
    expect(ErrorStateComponent).toBeDefined();
    expect(JourneyStepsComponent).toBeDefined();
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

  it('formats ISO calendar dates as readable labels without timezone drift', () => {
    expect(formatReadableDate('2026-12-01')).toBe('Dec 1, 2026');
    expect(formatReadableDate('2026-01-02T10:00:00.000Z')).toBe('Jan 2, 2026');
    expect(formatReadableDate('today')).toBe('today');
    expect(formatReadableDate('2026-13-40')).toBe('2026-13-40');
    expect(formatReadableDate(null)).toBe('');
    expect(formatReadableDate(undefined)).toBe('');
    expect(formatReadableDate('')).toBe('');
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

  it('loads self-hosted Roboto through the shared global styles', () => {
    expect(theme).toContain("@use '@fontsource-variable/roboto/wght.css';");
    expect(theme).toContain("--mw-font-body: 'Roboto Variable', Roboto");
    expect(theme).not.toMatch(/fonts\.(googleapis|gstatic)\.com|https?:\/\//);
    expect(theme).toMatch(/plain-family:\s*\(\s*'Roboto Variable'/);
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

describe('theme contrast and shared consumption', () => {
  const theme = readFileSync(new URL('./styles/_theme.scss', import.meta.url), 'utf8');
  const repoRoot = new URL('../../../', import.meta.url);

  function hex(value: string): [number, number, number] {
    const normalized = value.replace('#', '');
    const full =
      normalized.length === 3
        ? normalized
            .split('')
            .map((char) => char + char)
            .join('')
        : normalized;
    return [
      parseInt(full.slice(0, 2), 16),
      parseInt(full.slice(2, 4), 16),
      parseInt(full.slice(4, 6), 16),
    ];
  }

  function luminance(value: string): number {
    const [r, g, b] = hex(value).map((channel) => {
      const scaled = channel / 255;
      return scaled <= 0.03928 ? scaled / 12.92 : ((scaled + 0.055) / 1.055) ** 2.4;
    });
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  }

  function contrast(foreground: string, background: string): number {
    const lighter = Math.max(luminance(foreground), luminance(background));
    const darker = Math.min(luminance(foreground), luminance(background));
    return (lighter + 0.05) / (darker + 0.05);
  }

  it('meets WCAG AA contrast for core text and action token pairs', () => {
    const pairs: Array<[string, string, number]> = [
      ['#292f2b', '#f7f4ed', 4.5],
      ['#59625b', '#f7f4ed', 4.5],
      ['#ffffff', '#315b46', 4.5],
      ['#eef1ec', '#121413', 4.5],
      ['#b8c1b8', '#121413', 4.5],
      ['#0e1f16', '#9cc7a9', 4.5],
      ['#1c231f', '#bc795f', 4.5],
      ['#24150f', '#d99a7f', 4.5],
    ];
    for (const [foreground, background, minimum] of pairs) {
      expect(contrast(foreground, background)).toBeGreaterThanOrEqual(minimum);
    }
    expect(theme).toContain('--mw-focus-ring');
    expect(theme).toContain(':focus-visible');
  });

  it('has host and every remote consume the shared theme without competing palettes', () => {
    const appDir = new URL('../../../apps/', import.meta.url);
    const apps = readdirSync(appDir).filter(
      (name) => name.startsWith('web-') && name !== 'web-perf',
    );
    expect(apps.length).toBeGreaterThanOrEqual(8);
    for (const app of apps) {
      const stylePath = join(appDir.pathname, app, 'src', 'styles.scss');
      const content = readFileSync(stylePath, 'utf8');
      expect(content, app).toContain("@use '../../../libs/web-lib-ui/src/styles/theme';");
      expect(content, app).not.toMatch(/--mw-(parchment|forest|sage|terracotta|charcoal)\s*:/);
      expect(statSync(stylePath).isFile()).toBe(true);
    }
  });
});
