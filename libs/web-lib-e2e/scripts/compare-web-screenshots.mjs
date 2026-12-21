#!/usr/bin/env node
import {
  copyFileSync,
  existsSync,
  mkdirSync,
  readFileSync,
  readdirSync,
  statSync,
  writeFileSync,
} from 'node:fs';
import { dirname, join, posix, relative, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import pixelmatch from 'pixelmatch';
import { PNG } from 'pngjs';

const workspaceRoot = resolve(dirname(fileURLToPath(import.meta.url)), '../../..');
const DEFAULT_CURRENT = join(workspaceRoot, 'dist/.playwright/screenshots');
const DEFAULT_OUTPUT = join(workspaceRoot, 'dist/.playwright/visual-diff');

function parseArgs(argv) {
  const args = {};
  for (let index = 0; index < argv.length; index += 1) {
    const value = argv[index];
    if (!value.startsWith('--')) continue;
    const key = value.slice(2);
    const next = argv[index + 1];
    if (!next || next.startsWith('--')) {
      args[key] = true;
    } else {
      args[key] = next;
      index += 1;
    }
  }
  return args;
}

function toPosix(path) {
  return path.split(sep).join('/');
}

function formatNumber(value) {
  return new Intl.NumberFormat('en-US').format(value);
}

function compareStrings(first, second) {
  return first.localeCompare(second);
}

function anchorFor(prefix, app, device, state) {
  return `${prefix}-${app}-${device}-${state}`.replace(/[^a-zA-Z0-9_-]+/g, '-');
}

function collectPngs(root) {
  const files = new Map();
  if (!root || !existsSync(root)) return files;
  const walk = (dir) => {
    for (const entry of readdirSync(dir, { withFileTypes: true })) {
      const fullPath = join(dir, entry.name);
      if (entry.isDirectory()) {
        walk(fullPath);
      } else if (entry.isFile() && entry.name.toLowerCase().endsWith('.png')) {
        const parts = toPosix(relative(root, fullPath)).split('/');
        if (parts.length !== 3) continue;
        const [app, device, file] = parts;
        const state = file.replace(/\.png$/i, '');
        files.set(`${app}/${device}/${state}`, { app, device, state, path: fullPath });
      }
    }
  };
  if (statSync(root).isDirectory()) walk(root);
  return files;
}

function compareSameSize(previous, current) {
  const diff = new PNG({ width: current.width, height: current.height });
  const diffPixels = pixelmatch(
    previous.data,
    current.data,
    diff.data,
    current.width,
    current.height,
    {
      threshold: 0.1,
      includeAA: false,
      diffColor: [220, 38, 38],
      alpha: 0.75,
    },
  );
  return {
    changed: diffPixels > 0,
    diffPixels,
    diff,
    comparisonPixels: current.width * current.height,
  };
}

function compareDifferentSizes(previous, current) {
  const width = Math.max(previous.width, current.width);
  const height = Math.max(previous.height, current.height);
  const diff = new PNG({ width, height });
  let diffPixels = 0;
  for (let y = 0; y < height; y += 1) {
    for (let x = 0; x < width; x += 1) {
      const outputIndex = (y * width + x) * 4;
      const previousInBounds = x < previous.width && y < previous.height;
      const currentInBounds = x < current.width && y < current.height;
      const previousIndex = (y * previous.width + x) * 4;
      const currentIndex = (y * current.width + x) * 4;
      const same =
        previousInBounds &&
        currentInBounds &&
        previous.data[previousIndex] === current.data[currentIndex] &&
        previous.data[previousIndex + 1] === current.data[currentIndex + 1] &&
        previous.data[previousIndex + 2] === current.data[currentIndex + 2] &&
        previous.data[previousIndex + 3] === current.data[currentIndex + 3];
      if (same) {
        diff.data[outputIndex] = 235;
        diff.data[outputIndex + 1] = 235;
        diff.data[outputIndex + 2] = 235;
        diff.data[outputIndex + 3] = 255;
      } else {
        diffPixels += 1;
        diff.data[outputIndex] = 220;
        diff.data[outputIndex + 1] = 38;
        diff.data[outputIndex + 2] = 38;
        diff.data[outputIndex + 3] = 255;
      }
    }
  }
  return { changed: true, diffPixels, diff, comparisonPixels: width * height };
}

function compareImages(previousPath, currentPath) {
  const previous = PNG.sync.read(readFileSync(previousPath));
  const current = PNG.sync.read(readFileSync(currentPath));
  const sameSize = previous.width === current.width && previous.height === current.height;
  const result = sameSize
    ? compareSameSize(previous, current)
    : compareDifferentSizes(previous, current);
  return {
    ...result,
    previous: { width: previous.width, height: previous.height },
    current: { width: current.width, height: current.height },
  };
}

function escapeHtml(value) {
  return String(value)
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;');
}

function renderReport(results) {
  const { baseline, summary, changed, newScreenshots, removed } = results;
  const changedHtml = changed
    .map(
      (entry) => `
      <section class="change" id="${escapeHtml(entry.anchor)}">
        <h2>${escapeHtml(entry.app)} / ${escapeHtml(entry.device)} / ${escapeHtml(entry.state)}</h2>
        <p>${formatNumber(entry.diffPixels)} changed pixels (${((entry.diffPixels / Math.max(entry.comparisonPixels, 1)) * 100).toFixed(2)}%) · previous ${entry.previous.width}×${entry.previous.height} · current ${entry.current.width}×${entry.current.height}</p>
        <div class="compare">
          <figure>
            <figcaption>Previous</figcaption>
            <img src="${escapeHtml(entry.assets.previous)}" alt="Previous ${escapeHtml(entry.key)}" loading="lazy" />
          </figure>
          <figure>
            <figcaption>Current</figcaption>
            <img src="${escapeHtml(entry.assets.current)}" alt="Current ${escapeHtml(entry.key)}" loading="lazy" />
          </figure>
          <figure>
            <figcaption>Pixel diff overlay</figcaption>
            <img src="${escapeHtml(entry.assets.diff)}" alt="Pixel diff ${escapeHtml(entry.key)}" loading="lazy" />
          </figure>
        </div>
      </section>`,
    )
    .join('\n');

  const newHtml = newScreenshots
    .map(
      (entry) => `
      <figure class="tile" id="${escapeHtml(entry.anchor)}">
        <figcaption>${escapeHtml(entry.app)} / ${escapeHtml(entry.device)} / ${escapeHtml(entry.state)} (new)</figcaption>
        <img src="${escapeHtml(entry.asset)}" alt="New ${escapeHtml(entry.key)}" loading="lazy" />
      </figure>`,
    )
    .join('\n');

  const removedHtml = removed
    .map(
      (entry) => `
      <figure class="tile" id="${escapeHtml(entry.anchor)}">
        <figcaption>${escapeHtml(entry.app)} / ${escapeHtml(entry.device)} / ${escapeHtml(entry.state)} (removed)</figcaption>
        <img src="${escapeHtml(entry.asset)}" alt="Removed ${escapeHtml(entry.key)}" loading="lazy" />
      </figure>`,
    )
    .join('\n');

  return `<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>MemoryWell visual screenshot diff</title>
    <style>
      :root { color-scheme: light; font-family: system-ui, sans-serif; }
      body { margin: 0 auto; max-width: 1600px; padding: 2rem; color: #1f2933; background: #f8fafc; }
      h1 { margin-top: 0; }
      .summary { display: flex; flex-wrap: wrap; gap: 1rem; margin: 1rem 0 2rem; }
      .summary span { background: #fff; border: 1px solid #d9e2ec; border-radius: 8px; padding: 0.75rem 1rem; }
      .change { background: #fff; border: 1px solid #d9e2ec; border-radius: 12px; margin-bottom: 2rem; padding: 1rem 1.25rem; }
      .change h2 { margin-top: 0; font-size: 1.15rem; }
      .compare { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 1rem; align-items: start; }
      figure { margin: 0; }
      figure img { display: block; width: 100%; height: auto; border: 1px solid #d9e2ec; background: #fff; }
      figcaption { font-size: 0.85rem; font-weight: 600; margin-bottom: 0.4rem; }
      .tiles { display: grid; grid-template-columns: repeat(auto-fill, minmax(280px, 1fr)); gap: 1rem; }
      .tile { background: #fff; border: 1px solid #d9e2ec; border-radius: 8px; padding: 0.75rem; }
      .empty { color: #52606d; }
      @media (max-width: 960px) { .compare { grid-template-columns: 1fr; } }
    </style>
  </head>
  <body>
    <h1>MemoryWell visual screenshot diff</h1>
    <p>Baseline: ${escapeHtml(baseline.label)}</p>
    <div class="summary">
      <span>Changed: <strong>${summary.changed}</strong></span>
      <span>New: <strong>${summary.new}</strong></span>
      <span>Removed: <strong>${summary.removed}</strong></span>
      <span>Unchanged omitted: <strong>${summary.unchanged}</strong></span>
    </div>
    ${changed.length ? `<h2>Changed screenshots</h2>${changedHtml}` : '<p class="empty">No changed screenshots.</p>'}
    ${newScreenshots.length ? `<h2>New screenshots (no baseline)</h2><div class="tiles">${newHtml}</div>` : ''}
    ${removed.length ? `<h2>Removed screenshots</h2><div class="tiles">${removedHtml}</div>` : ''}
  </body>
</html>
`;
}

function renderSummary(results, reportUrl = 'index.html') {
  const lines = [
    '### Visual screenshot comparison',
    '',
    `- Baseline: ${results.baseline.label}`,
    `- Changed: **${results.summary.changed}**`,
    `- New: **${results.summary.new}**`,
    `- Removed: **${results.summary.removed}**`,
    `- Unchanged (omitted): ${results.summary.unchanged}`,
    `- [Visual diff report](${reportUrl}) (\`web-screenshot-diff\` artifact → \`index.html\`)`,
    '',
  ];

  if (!results.changed.length && !results.newScreenshots.length && !results.removed.length) {
    lines.push('No visual screenshot changes detected.', '');
    return `${lines.join('\n')}\n`;
  }

  if (results.changed.length) {
    lines.push(
      '#### Changed screenshots',
      '',
      '| App | Device | State | Pixel diff | Details |',
      '| --- | --- | --- | --- | --- |',
    );
    for (const entry of results.changed) {
      const percent = ((entry.diffPixels / Math.max(entry.comparisonPixels, 1)) * 100).toFixed(2);
      lines.push(
        `| ${entry.app} | ${entry.device} | ${entry.state} | ${formatNumber(entry.diffPixels)} px (${percent}%) | [previous / current / diff](${reportUrl}) |`,
      );
    }
    lines.push('');
  }
  if (results.newScreenshots.length) {
    lines.push(
      '#### New screenshots',
      '',
      '| App | Device | State | Details |',
      '| --- | --- | --- | --- |',
    );
    for (const entry of results.newScreenshots) {
      lines.push(
        `| ${entry.app} | ${entry.device} | ${entry.state} | [screenshot](${reportUrl}) |`,
      );
    }
    lines.push('');
  }
  if (results.removed.length) {
    lines.push(
      '#### Removed screenshots',
      '',
      '| App | Device | State | Details |',
      '| --- | --- | --- | --- |',
    );
    for (const entry of results.removed) {
      lines.push(
        `| ${entry.app} | ${entry.device} | ${entry.state} | [previous screenshot](${reportUrl}) |`,
      );
    }
    lines.push('');
  }
  return `${lines.join('\n')}\n`;
}

function copyAsset(sourcePath, outputDir, asset) {
  const outputPath = join(outputDir, asset);
  mkdirSync(dirname(outputPath), { recursive: true });
  copyFileSync(sourcePath, outputPath);
}

function recordNewScreenshot(current, key, outputDir) {
  const asset = posix.join('new', current.app, current.device, `${current.state}.png`);
  copyAsset(current.path, outputDir, asset);
  return {
    ...keyParts(current),
    key,
    anchor: anchorFor('new', current.app, current.device, current.state),
    asset,
  };
}

function recordRemovedScreenshot(previous, key, outputDir) {
  const asset = posix.join('removed', previous.app, previous.device, `${previous.state}.png`);
  copyAsset(previous.path, outputDir, asset);
  return {
    ...keyParts(previous),
    key,
    anchor: anchorFor('removed', previous.app, previous.device, previous.state),
    asset,
  };
}

function recordChangedScreenshot(current, previous, comparison, key, outputDir) {
  const baseAsset = posix.join('changes', current.app, current.device, current.state);
  const previousAsset = posix.join(baseAsset, 'previous.png');
  const currentAsset = posix.join(baseAsset, 'current.png');
  const diffAsset = posix.join(baseAsset, 'diff.png');
  copyAsset(previous.path, outputDir, previousAsset);
  copyAsset(current.path, outputDir, currentAsset);
  writeFileSync(join(outputDir, diffAsset), PNG.sync.write(comparison.diff));
  return {
    ...keyParts(current),
    key,
    anchor: anchorFor('change', current.app, current.device, current.state),
    diffPixels: comparison.diffPixels,
    comparisonPixels: comparison.comparisonPixels,
    previous: comparison.previous,
    current: comparison.current,
    assets: { previous: previousAsset, current: currentAsset, diff: diffAsset },
  };
}

function compareEntry(key, currentFiles, baselineFiles, currentApps, outputDir) {
  const current = currentFiles.get(key);
  const previous = baselineFiles.get(key);
  if (current && !previous) {
    return { kind: 'new', entry: recordNewScreenshot(current, key, outputDir) };
  }
  if (!current && previous) {
    if (!currentApps.has(previous.app)) return null;
    return { kind: 'removed', entry: recordRemovedScreenshot(previous, key, outputDir) };
  }
  if (!current || !previous) return null;

  const comparison = compareImages(previous.path, current.path);
  if (!comparison.changed) return { kind: 'unchanged' };
  return {
    kind: 'changed',
    entry: recordChangedScreenshot(current, previous, comparison, key, outputDir),
  };
}

function collectComparison(currentFiles, baselineFiles, outputDir) {
  const currentApps = new Set([...currentFiles.values()].map((entry) => entry.app));
  const keys = [...new Set([...currentFiles.keys(), ...baselineFiles.keys()])].sort(compareStrings);
  const changed = [];
  const newScreenshots = [];
  const removed = [];
  let unchanged = 0;

  for (const key of keys) {
    const result = compareEntry(key, currentFiles, baselineFiles, currentApps, outputDir);
    if (!result) continue;
    if (result.kind === 'changed') {
      changed.push(result.entry);
    } else if (result.kind === 'new') {
      newScreenshots.push(result.entry);
    } else if (result.kind === 'removed') {
      removed.push(result.entry);
    } else {
      unchanged += 1;
    }
  }

  return { currentApps, changed, newScreenshots, removed, unchanged };
}

function runComparison(args) {
  const currentDir = resolve(args.current || DEFAULT_CURRENT);
  const baselineDir = args.baseline ? resolve(args.baseline) : '';
  const outputDir = resolve(args.output || DEFAULT_OUTPUT);
  const resultsFile = resolve(args.results || join(outputDir, 'results.json'));
  const baselineLabel = args['baseline-label'] || baselineDir || 'none (no baseline found)';

  const currentFiles = collectPngs(currentDir);
  const baselineFiles = collectPngs(baselineDir);
  mkdirSync(outputDir, { recursive: true });
  const { currentApps, changed, newScreenshots, removed, unchanged } = collectComparison(
    currentFiles,
    baselineFiles,
    outputDir,
  );

  const results = {
    baseline: {
      label: baselineLabel,
      directory: baselineDir || null,
      screenshotCount: baselineFiles.size,
    },
    current: { directory: currentDir, screenshotCount: currentFiles.size },
    scope: { apps: [...currentApps].sort(compareStrings) },
    summary: {
      changed: changed.length,
      new: newScreenshots.length,
      removed: removed.length,
      unchanged,
      current: currentFiles.size,
      baseline: baselineFiles.size,
    },
    changed,
    newScreenshots,
    removed,
  };

  writeFileSync(resultsFile, `${JSON.stringify(results, null, 2)}\n`);
  writeFileSync(join(outputDir, 'index.html'), renderReport(results));
  writeFileSync(join(outputDir, 'summary.md'), renderSummary(results));

  console.log(
    `Visual comparison complete: ${changed.length} changed, ${newScreenshots.length} new, ${removed.length} removed, ${unchanged} unchanged.`,
  );
  console.log(`Report: ${join(outputDir, 'index.html')}`);
  console.log(`Results: ${resultsFile}`);
}

function keyParts(entry) {
  return { app: entry.app, device: entry.device, state: entry.state };
}

function appendSummary(args) {
  const results = JSON.parse(readFileSync(resolve(args['append-summary']), 'utf8'));
  const markdown = renderSummary(results, args['report-url']);
  if (args['summary-file']) {
    writeFileSync(resolve(args['summary-file']), markdown, { flag: 'a' });
  } else {
    process.stdout.write(markdown);
  }
}

const args = parseArgs(process.argv.slice(2));
if (args['append-summary']) {
  appendSummary(args);
} else {
  runComparison(args);
}
