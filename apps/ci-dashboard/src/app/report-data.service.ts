import { Injectable } from '@angular/core';
import { validateManifest, type ScreenshotManifest } from './manifest';

@Injectable({ providedIn: 'root' })
export class ReportDataService {
  async load(): Promise<ScreenshotManifest> {
    const manifestUrl = new URL('./manifest.json', document.baseURI).toString();
    const response = await fetch(manifestUrl, { cache: 'no-store' });
    if (!response.ok) {
      throw new Error(`Could not load screenshot manifest (${response.status}).`);
    }
    const value: unknown = await response.json();
    const result = validateManifest(value);
    if (!result.valid || !result.manifest) {
      throw new Error(`Invalid screenshot manifest: ${result.errors.join('; ')}`);
    }
    return result.manifest;
  }
}
