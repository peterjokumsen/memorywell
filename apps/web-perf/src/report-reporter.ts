import type { FullConfig, FullResult, Reporter, Suite } from '@playwright/test/reporter';
import { mkdirSync, rmSync } from 'node:fs';
import { join } from 'node:path';
import { loadPerfConfig } from './config';
import { generateReports } from './generate';

export default class PerfReportReporter implements Reporter {
  private readonly outputDir: string;

  constructor(options: { outputDir?: string } = {}) {
    this.outputDir = options.outputDir ?? loadPerfConfig(process.env).outputDir;
  }

  onBegin(_config: FullConfig, _suite: Suite): void {
    const samplesDir = join(this.outputDir, 'samples');
    rmSync(samplesDir, { recursive: true, force: true });
    mkdirSync(samplesDir, { recursive: true });
  }

  onEnd(result: FullResult): void {
    const config = loadPerfConfig(process.env);
    const { report, paths } = generateReports({ outputDir: this.outputDir, config });
    console.log(
      `Performance report (${result.status ?? 'unknown'}): ${paths.htmlPath}, ${paths.markdownPath}, ${paths.jsonPath} (${report.summary.sampleCount} samples)`,
    );
  }
}
