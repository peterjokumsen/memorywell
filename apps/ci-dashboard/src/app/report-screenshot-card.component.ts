import { ChangeDetectionStrategy, Component, input, output } from '@angular/core';
import type { ScreenshotManifestEntry } from './manifest';
import { imageCaption, statusIcon } from './report-display';
import { metricLabel } from './report-metrics';
import type { ViewerMode } from './report-url';

export interface CardOpenEvent {
  entry: ScreenshotManifestEntry;
  mode?: ViewerMode;
}

@Component({
  selector: 'mw-report-screenshot-card',
  standalone: true,
  templateUrl: './report-screenshot-card.component.html',
  styleUrl: './report-screenshot-card.component.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ReportScreenshotCardComponent {
  readonly entry = input.required<ScreenshotManifestEntry>();
  readonly open = output<CardOpenEvent>();

  readonly statusIcon = statusIcon;
  readonly imageCaption = imageCaption;

  metricText(entry: ScreenshotManifestEntry): string {
    return metricLabel(entry);
  }
}
