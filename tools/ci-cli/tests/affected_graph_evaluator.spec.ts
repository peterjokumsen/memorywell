import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { afterAll, describe, expect, it } from 'vitest';

import {
  applyExclude,
  evaluateOperations,
  isEntrypoint,
  nodeTags,
  parseArgs,
  projectsToRun,
  taskGraphSnapshot,
  writeResponse,
} from '../memwell_ci/affected_graph_evaluator';

const projectRoot = dirname(fileURLToPath(import.meta.url));
const workspaceRoot = resolve(projectRoot, '../../..');
const originalCwd = process.cwd();

afterAll(() => {
  process.chdir(originalCwd);
});

describe('affected graph evaluator helpers', () => {
  it('parses CLI arguments and writes JSON responses', () => {
    expect(parseArgs(['--input', 'request.json', '--output', 'response.json'])).toEqual({
      input: 'request.json',
      output: 'response.json',
    });
    expect(() => parseArgs([])).toThrow('Evaluator requires --input');
    expect(() => parseArgs(['--unexpected'])).toThrow('Unsupported evaluator argument');
    expect(isEntrypoint('')).toBe(false);
    expect(isEntrypoint(fileURLToPath(import.meta.url))).toBe(false);
    const directory = mkdtempSync(join(tmpdir(), 'graph-evaluator-test-'));
    try {
      const output = join(directory, 'response.json');
      writeResponse(output, { schemaVersion: 1, ok: true });
      expect(JSON.parse(readFileSync(output, 'utf8'))).toEqual({
        schemaVersion: 1,
        ok: true,
      });
    } finally {
      rmSync(directory, { recursive: true, force: true });
    }
  });

  it('normalizes node tags and snapshots task graphs and edges', () => {
    expect(nodeTags({ data: { tags: ['platform:angular', 'scope:web'] } })).toEqual([
      'platform:angular',
      'scope:web',
    ]);
    expect(nodeTags({ tags: ['platform:dotnet'] })).toEqual(['platform:dotnet']);
    expect(nodeTags({ data: { tags: 'invalid' } })).toEqual([]);
    expect(
      taskGraphSnapshot({
        tasks: {
          'web:build': {
            id: 'web:build',
            target: { project: 'web', target: 'build' },
          },
          'web:lint': {
            id: 'web:lint',
            target: { project: 'web', target: 'lint' },
          },
        },
        dependencies: {
          'web:lint': [{ id: 'web:build' }],
          'web:build': [],
        },
        continuousDependencies: {},
      }),
    ).toEqual({
      tasks: [
        { id: 'web:build', project: 'web', target: 'build' },
        { id: 'web:lint', project: 'web', target: 'lint' },
      ],
      dependencies: [{ source: 'web:lint', target: 'web:build', type: '' }],
      continuousDependencies: [],
    });
    expect(() => taskGraphSnapshot({ tasks: { bad: { id: 'bad', target: {} } } })).toThrow(
      'malformed-task-graph',
    );
  });

  it('applies exclude/project patterns and selects runnable targets', () => {
    const nodes = {
      'web-shell': { data: { tags: ['platform:angular'] } },
      'backends-bff': { data: { tags: ['platform:dotnet'] } },
    };
    const adapter = {
      findMatchingProjects: (patterns: string[]) => {
        if (patterns.includes('!tag:platform:dotnet')) {
          return ['backends-bff'];
        }
        if (patterns.includes('tag:platform:angular')) {
          return ['web-shell'];
        }
        return Object.keys(nodes);
      },
      runnableForTarget: () => new Set(['web-shell']),
    };
    expect(applyExclude(adapter as never, nodes)).toBe(nodes);
    expect(
      Object.keys(applyExclude(adapter as never, nodes, ['*', '!tag:platform:dotnet'])),
    ).toEqual(['web-shell']);
    expect(projectsToRun(adapter as never, { nodes }, ['lint'], undefined, [])).toEqual([
      'web-shell',
    ]);
    expect(
      projectsToRun(adapter as never, { nodes }, ['lint'], ['tag:platform:angular'], ['web-shell']),
    ).toEqual([]);
  });
});

describe('affected graph evaluator operations', () => {
  it('evaluates contracts and batched queries from one Nx graph', async () => {
    const response = await evaluateOperations({
      protocolVersion: 1,
      workspaceRoot,
      operations: [
        {
          kind: 'contracts',
          cases: [
            { id: 'docs', files: ['docs/NX_WORKSPACE.md'], targets: [] },
            {
              id: 'dashboard',
              files: ['apps/web-dashboard/src/main.ts'],
              targets: ['build'],
            },
          ],
        },
        {
          kind: 'queries',
          queries: [
            { id: 'full-projects', mode: 'full' },
            {
              id: 'affected-projects',
              mode: 'affected',
              files: ['apps/web-dashboard/src/main.ts'],
            },
            {
              id: 'affected-plan',
              mode: 'affected',
              files: ['apps/web-dashboard/src/main.ts'],
              targets: ['build', 'lint'],
            },
            {
              id: 'affected-excluded-e2e',
              mode: 'affected',
              files: ['apps/web-dashboard/src/main.ts'],
              targets: ['e2e'],
              exclude: ['*', '!tag:platform:angular'],
            },
            {
              id: 'full-pattern-e2e',
              mode: 'full',
              targets: ['e2e'],
              projects: ['tag:platform:angular'],
            },
          ],
        },
      ],
    });
    const metrics = response.metrics as Record<string, unknown>;
    expect(metrics.graphInitializationCount).toBe(1);
    expect(metrics.nxSubprocessCount).toBe(0);
    const operations = response.operations as Array<Record<string, unknown>>;
    expect(operations).toHaveLength(2);
    const contracts = operations[0].results as Array<Record<string, unknown>>;
    expect(contracts[0].projects).toEqual([]);
    expect(contracts[1].projects).toEqual(['web-dashboard']);
    const queries = operations[1].results as Array<Record<string, unknown>>;
    expect(queries.every((item) => item.error === null)).toBe(true);
    expect(queries[0].projects).toContain('web-dashboard');
    expect(queries[1].projects).toEqual(['web-dashboard']);
    const taskGraph = queries[2].taskGraph as {
      tasks: Array<{ id: string }>;
    };
    expect(taskGraph.tasks.some((task) => task.id === 'web-dashboard:build')).toBe(true);
  }, 30_000);

  it('rejects malformed protocol, empty operation lists and unsupported operations', async () => {
    await expect(
      evaluateOperations({ protocolVersion: 2, workspaceRoot, operations: [] }),
    ).rejects.toThrow('unsupported-protocol-version');
    await expect(
      evaluateOperations({ protocolVersion: 1, workspaceRoot, operations: [] }),
    ).rejects.toThrow('at least one operation');
    await expect(
      evaluateOperations({
        protocolVersion: 1,
        workspaceRoot,
        operations: [{ kind: 'unknown' } as never],
      }),
    ).rejects.toThrow('unsupported-operation-kind');
  });
});
