import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  HostListener,
  OnDestroy,
  afterNextRender,
  computed,
  effect,
  input,
  output,
  signal,
  viewChild,
} from '@angular/core';
import type { ScreenshotManifestEntry } from './manifest';
import { downloadName, imageCaption, statusIcon } from './report-display';
import { VIEWER_MODES, type ViewerMode } from './report-url';
import {
  BLINK_INTERVAL_MS,
  defaultViewerMode,
  disabledModeReasons,
  imageKey,
  isViewerModeAvailable,
  modeUnavailableReason,
  overlayClipPath,
  viewerModeLabel,
  viewerTransform,
  type ImageDimensions,
  type ImageKind,
} from './report-viewer';

@Component({
  selector: 'mw-comparison-viewer',
  standalone: true,
  templateUrl: './comparison-viewer.component.html',
  styleUrl: './comparison-viewer.component.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ComparisonViewerComponent implements OnDestroy {
  readonly entry = input.required<ScreenshotManifestEntry>();
  readonly entries = input.required<readonly ScreenshotManifestEntry[]>();
  readonly viewerIndex = input.required<number>();
  readonly mode = input.required<ViewerMode>();
  readonly reducedMotion = input.required<boolean>();
  readonly copyStatus = input<string | null>(null);
  readonly copyFallbackUrl = input<string | null>(null);
  readonly runContextLabel = input.required<string>();

  readonly modeChange = output<ViewerMode>();
  readonly viewerClose = output<void>();
  readonly step = output<number>();
  readonly copyScreenshotLink = output<void>();

  private readonly viewerDialog = viewChild<ElementRef<HTMLElement>>('viewerDialog');
  private readonly viewerContent = viewChild<ElementRef<HTMLElement>>('viewerContent');

  readonly viewerModes = VIEWER_MODES;
  readonly statusIcon = statusIcon;
  readonly overlayPosition = signal(50);
  readonly zoom = signal(1);
  readonly pan = signal({ x: 0, y: 0 });
  readonly actualSize = signal(false);
  readonly blinkOn = signal(false);
  readonly blinkShowCurrent = signal(false);
  readonly failedImages = signal<ReadonlySet<string>>(new Set());
  readonly imageDimensions = signal<Readonly<Record<string, ImageDimensions>>>({});

  readonly canNavigate = computed(() => this.entries().length > 1);
  readonly viewerTransform = computed(() => viewerTransform(this.zoom(), this.pan()));
  readonly overlayClipPath = computed(() => overlayClipPath(this.overlayPosition()));

  private blinkTimer: ReturnType<typeof setInterval> | null = null;
  private panPointerId: number | null = null;
  private panOrigin = { x: 0, y: 0, panX: 0, panY: 0 };

  constructor() {
    effect(() => {
      this.entry();
      this.resetEntryState();
      queueMicrotask(() => this.viewerDialog()?.nativeElement.focus());
    });
    effect(() => {
      if (this.mode() !== 'blink') {
        this.stopBlink();
      }
    });
    afterNextRender(() => {
      queueMicrotask(() => this.viewerDialog()?.nativeElement.focus());
    });
  }

  ngOnDestroy(): void {
    this.stopBlink();
  }

  @HostListener('document:keydown.escape')
  onEscape(): void {
    this.viewerClose.emit();
  }

  closeViewer(): void {
    this.viewerClose.emit();
  }

  stepViewer(delta: number): void {
    if (!this.canNavigate()) return;
    this.step.emit(delta);
  }

  setViewerMode(mode: ViewerMode): void {
    const entry = this.entry();
    if (!this.isModeAvailable(entry, mode)) return;
    if (mode !== 'blink') this.stopBlink();
    this.modeChange.emit(mode);
  }

  toggleBlink(): void {
    const entry = this.entry();
    if (!this.isModeAvailable(entry, 'blink') || this.reducedMotion()) return;
    if (this.blinkOn()) {
      this.stopBlink();
      return;
    }
    this.modeChange.emit('blink');
    this.blinkOn.set(true);
    this.blinkShowCurrent.set(false);
    this.blinkTimer = setInterval(() => {
      this.blinkShowCurrent.update((value) => !value);
    }, BLINK_INTERVAL_MS);
  }

  stopBlink(): void {
    if (this.blinkTimer !== null) {
      clearInterval(this.blinkTimer);
      this.blinkTimer = null;
    }
    this.blinkOn.set(false);
    this.blinkShowCurrent.set(false);
  }

  setOverlayPosition(value: string | number): void {
    const parsed = Number(value);
    if (!Number.isFinite(parsed)) return;
    this.overlayPosition.set(Math.min(100, Math.max(0, parsed)));
  }

  zoomIn(): void {
    this.actualSize.set(false);
    this.zoom.update((value) => Math.min(4, Math.round((value + 0.25) * 100) / 100));
  }

  zoomOut(): void {
    this.actualSize.set(false);
    this.zoom.update((value) => Math.max(0.25, Math.round((value - 0.25) * 100) / 100));
  }

  resetZoom(): void {
    this.actualSize.set(false);
    this.zoom.set(1);
    this.pan.set({ x: 0, y: 0 });
  }

  toggleActualSize(): void {
    this.actualSize.update((value) => !value);
    this.zoom.set(1);
    this.pan.set({ x: 0, y: 0 });
  }

  requestFullScreen(): void {
    // Dialog elements are not valid fullscreen targets; use the viewer content
    // element so the pinned controls and scrolling image region stay usable.
    const element = this.viewerContent()?.nativeElement;
    if (element?.requestFullscreen) {
      void element.requestFullscreen().catch(() => undefined);
    }
  }

  startPan(event: PointerEvent): void {
    if (event.button !== 0 || this.zoom() <= 1) return;
    this.panPointerId = event.pointerId;
    this.panOrigin = {
      x: event.clientX,
      y: event.clientY,
      panX: this.pan().x,
      panY: this.pan().y,
    };
    (event.currentTarget as HTMLElement | null)?.setPointerCapture?.(event.pointerId);
  }

  movePan(event: PointerEvent): void {
    if (this.panPointerId !== event.pointerId) return;
    this.pan.set({
      x: this.panOrigin.panX + event.clientX - this.panOrigin.x,
      y: this.panOrigin.panY + event.clientY - this.panOrigin.y,
    });
  }

  endPan(event: PointerEvent): void {
    if (this.panPointerId !== event.pointerId) return;
    this.panPointerId = null;
  }

  onImageLoad(entry: ScreenshotManifestEntry, kind: ImageKind, event: Event): void {
    const img = event.target as HTMLImageElement | null;
    if (!img) return;
    const key = imageKey(entry, kind);
    if (img.naturalWidth > 0 && img.naturalHeight > 0) {
      this.imageDimensions.update((dimensions) => ({
        ...dimensions,
        [key]: { width: img.naturalWidth, height: img.naturalHeight },
      }));
    }
    this.clearImageFailure(key);
  }

  onImageError(entry: ScreenshotManifestEntry, kind: ImageKind): void {
    this.markImageFailure(imageKey(entry, kind));
  }

  isImageFailed(entry: ScreenshotManifestEntry, kind: ImageKind): boolean {
    return this.failedImages().has(imageKey(entry, kind));
  }

  effectiveViewerMode(entry: ScreenshotManifestEntry): ViewerMode {
    const mode = this.mode();
    if (this.isModeAvailable(entry, mode)) return mode;
    return defaultViewerMode(entry);
  }

  isModeAvailable(entry: ScreenshotManifestEntry, mode: ViewerMode): boolean {
    return isViewerModeAvailable(entry, mode, this.reducedMotion());
  }

  modeUnavailableReason(entry: ScreenshotManifestEntry, mode: ViewerMode): string | null {
    return modeUnavailableReason(entry, mode, this.reducedMotion());
  }

  disabledModeReasons(entry: ScreenshotManifestEntry): string[] {
    return disabledModeReasons(entry, VIEWER_MODES, this.reducedMotion());
  }

  modeLabel(mode: ViewerMode): string {
    return viewerModeLabel(mode);
  }

  dimensionMismatch(entry: ScreenshotManifestEntry): string | null {
    const previous = this.imageDimensions()[imageKey(entry, 'previous')];
    const current = this.imageDimensions()[imageKey(entry, 'current')];
    if (!previous || !current) return null;
    if (previous.width === current.width && previous.height === current.height) return null;
    return `Previous ${previous.width}×${previous.height}px · Current ${current.width}×${current.height}px`;
  }

  onViewerKeydown(event: KeyboardEvent): void {
    const target = event.target;
    const isFormControl =
      target instanceof HTMLElement &&
      (target.tagName === 'INPUT' || target.tagName === 'SELECT' || target.tagName === 'TEXTAREA');
    if (!isFormControl && (event.key === 'ArrowLeft' || event.key === 'ArrowRight')) {
      event.preventDefault();
      this.stepViewer(event.key === 'ArrowRight' ? 1 : -1);
      return;
    }
    if (event.key === 'Tab') {
      this.trapFocus(event);
    }
  }

  downloadName(entry: ScreenshotManifestEntry, kind: ImageKind): string {
    return downloadName(entry, kind);
  }

  imageCaption(entry: ScreenshotManifestEntry, kind: string): string {
    return imageCaption(entry, kind);
  }

  private resetEntryState(): void {
    this.stopBlink();
    this.failedImages.set(new Set());
    this.imageDimensions.set({});
    this.overlayPosition.set(50);
    this.zoom.set(1);
    this.pan.set({ x: 0, y: 0 });
    this.actualSize.set(false);
  }

  private trapFocus(event: KeyboardEvent): void {
    const dialog = this.viewerDialog()?.nativeElement;
    if (!dialog) return;
    const focusables = Array.from(
      dialog.querySelectorAll<HTMLElement>(
        'button:not([disabled]), a[href], input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])',
      ),
    );
    if (focusables.length === 0) {
      event.preventDefault();
      dialog.focus();
      return;
    }
    const first = focusables[0];
    const last = focusables.at(-1) ?? first;
    const active = document.activeElement;
    if (event.shiftKey && (active === first || active === dialog)) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && active === last) {
      event.preventDefault();
      first.focus();
    }
  }

  private markImageFailure(key: string): void {
    this.failedImages.update((failed) => {
      const next = new Set(failed);
      next.add(key);
      return next;
    });
  }

  private clearImageFailure(key: string): void {
    if (!this.failedImages().has(key)) return;
    this.failedImages.update((failed) => {
      const next = new Set(failed);
      next.delete(key);
      return next;
    });
  }
}
