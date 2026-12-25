import type { ScreenshotManifestEntry } from './manifest';
import type { ViewerMode } from './report-url';

export type ImageKind = 'previous' | 'current' | 'diff';

export interface ImageDimensions {
  width: number;
  height: number;
}

export const BLINK_INTERVAL_MS = 700;

export function imageKey(entry: ScreenshotManifestEntry, kind: ImageKind): string {
  return `${entry.platform}/${entry.app}/${entry.device}/${entry.state}/${kind}`;
}

export function isViewerModeAvailable(
  entry: ScreenshotManifestEntry,
  mode: ViewerMode,
  reducedMotion: boolean,
): boolean {
  const images = entry.images;
  switch (mode) {
    case 'side-by-side':
    case 'overlay':
      return Boolean(images.previous && images.current);
    case 'blink':
      return Boolean(images.previous && images.current) && !reducedMotion;
    case 'diff':
      return Boolean(images.diff);
    case 'current':
      return Boolean(images.current);
    case 'baseline':
      return Boolean(images.previous);
  }
}

export function modeUnavailableReason(
  entry: ScreenshotManifestEntry,
  mode: ViewerMode,
  reducedMotion: boolean,
): string | null {
  if (isViewerModeAvailable(entry, mode, reducedMotion)) return null;
  if (mode === 'blink' && entry.images.previous && entry.images.current && reducedMotion) {
    return 'Blink is disabled because reduced motion is preferred.';
  }
  if (mode === 'diff') return 'Pixel-diff image is unavailable for this entry.';
  if (mode === 'current') return 'Current image is unavailable for this entry.';
  if (mode === 'baseline') return 'Baseline image is unavailable for this entry.';
  return 'Both baseline and current images are required for this comparison mode.';
}

export function disabledModeReasons(
  entry: ScreenshotManifestEntry,
  modes: readonly ViewerMode[],
  reducedMotion: boolean,
): string[] {
  return modes
    .filter((mode) => !isViewerModeAvailable(entry, mode, reducedMotion))
    .map((mode) => modeUnavailableReason(entry, mode, reducedMotion))
    .filter((reason): reason is string => Boolean(reason));
}

export function defaultViewerMode(entry: ScreenshotManifestEntry): ViewerMode {
  if (entry.status === 'changed') {
    if (entry.images.previous && entry.images.current) return 'side-by-side';
    if (entry.images.diff) return 'diff';
  }
  if (entry.images.current) return 'current';
  if (entry.images.previous) return 'baseline';
  return 'diff';
}

export function viewerModeLabel(mode: ViewerMode): string {
  switch (mode) {
    case 'side-by-side':
      return 'Side by side';
    case 'overlay':
      return 'Overlay slider';
    case 'diff':
      return 'Pixel diff';
    case 'blink':
      return 'Blink';
    case 'current':
      return 'Current only';
    case 'baseline':
      return 'Baseline only';
  }
}

export function viewerTransform(zoom: number, pan: { x: number; y: number }): string {
  return `translate(${pan.x}px, ${pan.y}px) scale(${zoom})`;
}

export function overlayClipPath(position: number): string {
  return `inset(0 0 0 ${Math.min(100, Math.max(0, position))}%)`;
}
