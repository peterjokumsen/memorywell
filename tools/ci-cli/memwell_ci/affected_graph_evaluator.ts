import { readFileSync, writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { resolve } from 'node:path';

interface EvaluatorRequest {
  protocolVersion: number;
  workspaceRoot?: string;
  operations: EvaluatorOperation[];
}

interface EvaluatorOperation {
  kind: 'contracts' | 'queries';
  cases?: ContractCaseInput[];
  queries?: QueryInput[];
}

interface ContractCaseInput {
  id: string;
  files: string[];
  targets?: string[];
}

interface QueryInput {
  id: string;
  mode: 'affected' | 'full';
  base?: string;
  head?: string;
  files?: string[];
  targets?: string[];
  exclude?: string[];
  projects?: string[];
}

interface CompactTask {
  id: string;
  project: string;
  target: string;
}

interface CompactEdge {
  source: string;
  target: string;
  type: string;
}

interface CompactTaskGraph {
  tasks: CompactTask[];
  dependencies: CompactEdge[];
  continuousDependencies: CompactEdge[];
}

interface NxAdapter {
  nxVersion: string;
  createProjectGraphAsync: () => Promise<any>;
  readNxJson: () => any;
  readPackageJson: () => any;
  filterAffected: (graph: any, touched: any[], nxJson: any, packageJson?: any) => Promise<any>;
  calculateFileChanges: (files: string[], nxArgs: any) => any[];
  parseFiles: (options: any) => Promise<{ files: string[] }>;
  selectsAffectedTasks: (nxJson: any) => boolean;
  selectTasksForProjects: (
    graph: any,
    projectNames: string[],
    nxArgs: any,
    overrides: Record<string, unknown>,
    extraTargetDependencies: Record<string, unknown>,
    excludeTaskDependencies: boolean,
  ) => { taskGraph: any };
  projectHasTarget: (node: any, target: string) => boolean;
  runnableForTarget: (nodes: Record<string, any>, targets: string[]) => Set<string>;
  findMatchingProjects: (patterns: string[], nodes: Record<string, any>) => string[];
}

interface LoadedEvaluatorState {
  adapter: NxAdapter;
  workspaceRoot: string;
  graph: any;
  nxJson: any;
  packageJson: any;
  graphInitializationMs: number;
}

function elapsed(started: number): number {
  return Math.round((performance.now() - started) * 1000) / 1000;
}

function parseArgs(argv: string[]): { input: string; output: string } {
  let input = '';
  let output = '';
  for (let index = 0; index < argv.length; index += 1) {
    const arg = argv[index];
    if (arg === '--input' && index + 1 < argv.length) {
      input = argv[index + 1];
      index += 1;
    } else if (arg === '--output' && index + 1 < argv.length) {
      output = argv[index + 1];
      index += 1;
    } else {
      throw new Error(`Unsupported evaluator argument: ${arg}`);
    }
  }
  if (!input || !output) {
    throw new Error('Evaluator requires --input <request.json> and --output <response.json>.');
  }
  return { input, output };
}

function writeResponse(outputPath: string, payload: Record<string, unknown>): void {
  writeFileSync(outputPath, `${JSON.stringify(payload, null, 2)}\n`, 'utf8');
}

function requireFunction(
  source: Record<string, unknown>,
  moduleName: string,
  symbol: string,
  missing: string[],
): any {
  const value = source?.[symbol];
  if (typeof value !== 'function') {
    missing.push(`${moduleName}.${symbol}`);
    return undefined;
  }
  return value;
}

function loadAdapter(workspaceRoot: string): NxAdapter {
  const requireFromWorkspace = createRequire(resolve(workspaceRoot, 'package.json'));
  const nxPackage = requireFromWorkspace('nx/package.json');
  const nxVersion = String(nxPackage?.version ?? 'unknown');
  const major = Number.parseInt(nxVersion.split('.')[0] ?? '', 10);
  if (major !== 24) {
    throw new Error(
      `unsupported-nx-major: graph evaluator adapter is pinned and parity-tested for Nx 24.x (found ${nxVersion}).`,
    );
  }

  let devkit: any;
  let configuration: any;
  let affectedProjectGraph: any;
  let affectedTasks: any;
  let fileUtils: any;
  let commandLineUtils: any;
  let runCommand: any;
  let projectGraphUtils: any;
  let findMatching: any;
  try {
    devkit = requireFromWorkspace('@nx/devkit');
    configuration = requireFromWorkspace('nx/src/config/configuration');
    affectedProjectGraph = requireFromWorkspace(
      'nx/src/project-graph/affected/affected-project-graph',
    );
    affectedTasks = requireFromWorkspace('nx/src/project-graph/affected/affected-tasks');
    fileUtils = requireFromWorkspace('nx/src/project-graph/file-utils');
    commandLineUtils = requireFromWorkspace('nx/src/utils/command-line-utils');
    runCommand = requireFromWorkspace('nx/src/tasks-runner/run-command');
    projectGraphUtils = requireFromWorkspace('nx/src/utils/project-graph-utils');
    findMatching = requireFromWorkspace('nx/src/utils/find-matching-projects');
  } catch (error) {
    throw new Error(
      `incompatible-nx-api: could not load required Nx 24 modules: ${
        error instanceof Error ? error.message : String(error)
      }`,
    );
  }

  const missing: string[] = [];
  const required: Record<string, any> = {
    createProjectGraphAsync: requireFunction(
      devkit,
      '@nx/devkit',
      'createProjectGraphAsync',
      missing,
    ),
    readNxJson: requireFunction(
      configuration,
      'nx/src/config/configuration',
      'readNxJson',
      missing,
    ),
    readPackageJson: requireFunction(
      fileUtils,
      'nx/src/project-graph/file-utils',
      'readPackageJson',
      missing,
    ),
    filterAffected: requireFunction(
      affectedProjectGraph,
      'nx/src/project-graph/affected/affected-project-graph',
      'filterAffected',
      missing,
    ),
    calculateFileChanges: requireFunction(
      fileUtils,
      'nx/src/project-graph/file-utils',
      'calculateFileChanges',
      missing,
    ),
    parseFiles: requireFunction(
      commandLineUtils,
      'nx/src/utils/command-line-utils',
      'parseFiles',
      missing,
    ),
    selectsAffectedTasks: requireFunction(
      affectedTasks,
      'nx/src/project-graph/affected/affected-tasks',
      'selectsAffectedTasks',
      missing,
    ),
    selectTasksForProjects: requireFunction(
      runCommand,
      'nx/src/tasks-runner/run-command',
      'selectTasksForProjects',
      missing,
    ),
    projectHasTarget: requireFunction(
      projectGraphUtils,
      'nx/src/utils/project-graph-utils',
      'projectHasTarget',
      missing,
    ),
    runnableForTarget: requireFunction(
      projectGraphUtils,
      'nx/src/utils/project-graph-utils',
      'runnableForTarget',
      missing,
    ),
    findMatchingProjects: requireFunction(
      findMatching,
      'nx/src/utils/find-matching-projects',
      'findMatchingProjects',
      missing,
    ),
  };
  if (missing.length > 0) {
    throw new Error(
      `incompatible-nx-api: missing required Nx 24 graph/affected symbols: ${missing.join(', ')}. ` +
        'Review the evaluator adapter and run the CLI reference parity suite before upgrading Nx.',
    );
  }
  return { nxVersion, ...required } as NxAdapter;
}

function nodeTags(node: any): string[] {
  const data = node?.data && typeof node.data === 'object' ? node.data : {};
  const tags = Array.isArray(data.tags) ? data.tags : Array.isArray(node?.tags) ? node.tags : [];
  return [...new Set((tags as unknown[]).map((tag) => String(tag)))].sort();
}

function taskGraphSnapshot(taskGraph: any): CompactTaskGraph {
  const tasks = Object.values(taskGraph?.tasks ?? {})
    .filter((task: any) => task && typeof task === 'object')
    .map((task: any) => {
      const target = task.target && typeof task.target === 'object' ? task.target : {};
      const id = String(task.id ?? '');
      const project = String(target.project ?? '');
      const targetName = String(target.target ?? '');
      if (!id || !project || !targetName) {
        throw new Error('malformed-task-graph: task without id/project/target identity.');
      }
      return { id, project, target: targetName };
    })
    .sort((left, right) => left.id.localeCompare(right.id));
  const collectEdges = (raw: any): CompactEdge[] => {
    if (!raw || typeof raw !== 'object') {
      return [];
    }
    const edges: CompactEdge[] = [];
    for (const [source, entries] of Object.entries(raw)) {
      if (!Array.isArray(entries)) {
        continue;
      }
      for (const entry of entries) {
        if (!entry || typeof entry !== 'object') {
          continue;
        }
        const target = String((entry as any).target ?? (entry as any).id ?? '');
        if (!target) {
          continue;
        }
        edges.push({
          source: String(source),
          target,
          type: String((entry as any).type ?? ''),
        });
      }
    }
    return edges.sort(
      (left, right) =>
        left.source.localeCompare(right.source) ||
        left.target.localeCompare(right.target) ||
        left.type.localeCompare(right.type),
    );
  };
  return {
    tasks,
    dependencies: collectEdges(taskGraph?.dependencies),
    continuousDependencies: collectEdges(taskGraph?.continuousDependencies),
  };
}

function taskNodeTags(graph: any, taskGraph: CompactTaskGraph): Record<string, string[]> {
  const result: Record<string, string[]> = {};
  for (const task of taskGraph.tasks) {
    result[task.project] = nodeTags(graph.nodes?.[task.project]);
  }
  return Object.fromEntries(
    Object.entries(result).sort(([left], [right]) => left.localeCompare(right)),
  );
}

function ensureLegacyAffectedAdapter(adapter: NxAdapter, nxJson: any): void {
  if (adapter.selectsAffectedTasks(nxJson)) {
    throw new Error(
      'unsupported-affected-mode: this adapter is parity-tested for nx.json affected.legacy=true; ' +
        'run the reference CLI suite and update the adapter before enabling task-granularity affected mode.',
    );
  }
}

async function touchedFiles(
  adapter: NxAdapter,
  query: Pick<QueryInput, 'mode' | 'base' | 'head' | 'files'>,
): Promise<any[]> {
  if (Array.isArray(query.files)) {
    const files = query.files.map((file) => String(file));
    return adapter.calculateFileChanges(files, { files });
  }
  if (query.mode !== 'affected') {
    return [];
  }
  if (!query.base || !query.head) {
    throw new Error('affected query requires either files or resolved base and head.');
  }
  const parsed = await adapter.parseFiles({
    base: query.base,
    head: query.head,
  });
  return adapter.calculateFileChanges(parsed.files, {
    base: query.base,
    head: query.head,
  });
}

function affectedNodes(
  adapter: NxAdapter,
  graph: any,
  nxJson: any,
  packageJson: any,
  touched: any[],
  exclude?: string[],
): Record<string, any> {
  const affectedGraph = adapter.filterAffected(graph, touched, nxJson, packageJson);
  return affectedGraph;
}

function applyExclude(
  adapter: NxAdapter,
  nodes: Record<string, any>,
  exclude?: string[],
): Record<string, any> {
  if (!Array.isArray(exclude) || exclude.length === 0) {
    return nodes;
  }
  const excluded = new Set(adapter.findMatchingProjects(exclude, nodes));
  return Object.fromEntries(Object.entries(nodes).filter(([name]) => !excluded.has(name)));
}

function fullProjectNames(graph: any): string[] {
  return Object.keys(graph.nodes ?? {}).sort();
}

function projectsToRun(
  adapter: NxAdapter,
  graph: any,
  targets: string[],
  projectPatterns?: string[],
  exclude?: string[],
): string[] {
  const validProjects = adapter.runnableForTarget(graph.nodes ?? {}, targets);
  const selected: Record<string, any> = {};
  const patterns = Array.isArray(projectPatterns) ? projectPatterns : [];
  if (patterns.length === 0) {
    for (const projectName of validProjects) {
      selected[projectName] = graph.nodes[projectName];
    }
  } else {
    const matches = adapter.findMatchingProjects(patterns, graph.nodes);
    for (const projectName of matches) {
      if (validProjects.has(projectName)) {
        selected[projectName] = graph.nodes[projectName];
      }
    }
  }
  if (Array.isArray(exclude) && exclude.length > 0) {
    const excluded = new Set(adapter.findMatchingProjects(exclude, selected));
    for (const projectName of excluded) {
      delete selected[projectName];
    }
  }
  return Object.keys(selected).sort();
}

async function evaluateProjectQuery(
  state: LoadedEvaluatorState,
  query: QueryInput,
): Promise<Record<string, unknown>> {
  const { adapter, graph, nxJson, packageJson } = state;
  if (query.mode === 'full') {
    return {
      projects: fullProjectNames(graph),
      affectedProjects: fullProjectNames(graph),
      nodeTags: {},
      taskGraph: null,
    };
  }
  if (query.mode !== 'affected') {
    throw new Error(`unsupported-query-mode: ${String(query.mode)}`);
  }
  ensureLegacyAffectedAdapter(adapter, nxJson);
  const touched = await touchedFiles(adapter, query);
  const affectedGraph = await affectedNodes(adapter, graph, nxJson, packageJson, touched);
  const nodes = applyExclude(adapter, affectedGraph.nodes ?? {}, query.exclude);
  const projects = Object.keys(nodes).sort();
  return {
    projects,
    affectedProjects: projects,
    nodeTags: {},
    taskGraph: null,
  };
}

async function evaluateTaskQuery(
  state: LoadedEvaluatorState,
  query: QueryInput,
): Promise<Record<string, unknown>> {
  const { adapter, graph, nxJson, packageJson } = state;
  const targets = Array.isArray(query.targets)
    ? [...new Set(query.targets.map((target) => String(target)).filter(Boolean))]
    : [];
  if (targets.length === 0) {
    return evaluateProjectQuery(state, query);
  }
  let selectedProjects: string[];
  let affectedProjects: string[];
  if (query.mode === 'full') {
    selectedProjects = projectsToRun(adapter, graph, targets, query.projects, query.exclude);
    affectedProjects = fullProjectNames(graph);
  } else if (query.mode === 'affected') {
    ensureLegacyAffectedAdapter(adapter, nxJson);
    const touched = await touchedFiles(adapter, query);
    const affectedGraph = await affectedNodes(adapter, graph, nxJson, packageJson, touched);
    const nodes = applyExclude(adapter, affectedGraph.nodes ?? {}, query.exclude);
    affectedProjects = Object.keys(nodes).sort();
    const nodeList = Object.values(nodes);
    selectedProjects = nodeList
      .filter((node: any) => targets.some((target) => adapter.projectHasTarget(node, target)))
      .map((node: any) => String(node.name))
      .sort();
  } else {
    throw new Error(`unsupported-query-mode: ${String(query.mode)}`);
  }
  const selection = adapter.selectTasksForProjects(
    graph,
    selectedProjects,
    { targets, configuration: undefined },
    {},
    {},
    false,
  );
  const taskGraph = taskGraphSnapshot(selection.taskGraph);
  return {
    projects: selectedProjects,
    affectedProjects,
    nodeTags: taskNodeTags(graph, taskGraph),
    taskGraph,
  };
}

async function evaluateQuery(
  state: LoadedEvaluatorState,
  query: QueryInput,
): Promise<Record<string, unknown>> {
  const hasTargets = Array.isArray(query.targets) && query.targets.length > 0;
  if (hasTargets && query.targets) {
    return evaluateTaskQuery(state, query);
  }
  return evaluateProjectQuery(state, query);
}

async function evaluateContractCase(
  state: LoadedEvaluatorState,
  input: ContractCaseInput,
): Promise<Record<string, unknown>> {
  const started = performance.now();
  try {
    if (!Array.isArray(input.files)) {
      throw new Error('contract case files must be a list.');
    }
    const projectResult = await evaluateProjectQuery(state, {
      id: input.id,
      mode: 'affected',
      files: input.files,
    });
    const targets = Array.isArray(input.targets)
      ? input.targets.map((target) => String(target)).filter(Boolean)
      : [];
    let taskGraph: CompactTaskGraph | null = null;
    if (targets.length > 0) {
      const taskResult = await evaluateTaskQuery(state, {
        id: input.id,
        mode: 'affected',
        files: input.files,
        targets,
      });
      taskGraph = taskResult.taskGraph as CompactTaskGraph;
    }
    return {
      id: input.id,
      projects: projectResult.projects,
      taskGraph,
      durationMs: elapsed(started),
      error: null,
    };
  } catch (error) {
    return {
      id: input.id,
      projects: null,
      taskGraph: null,
      durationMs: elapsed(started),
      error: error instanceof Error ? error.message : String(error),
    };
  }
}

async function evaluateOperations(request: EvaluatorRequest): Promise<Record<string, unknown>> {
  if (request.protocolVersion !== 1) {
    throw new Error(
      `unsupported-protocol-version: expected 1, got ${String(request.protocolVersion)}`,
    );
  }
  if (!Array.isArray(request.operations) || request.operations.length === 0) {
    throw new Error('evaluator request requires at least one operation.');
  }
  const workspaceRoot = resolve(request.workspaceRoot || process.cwd());
  process.chdir(workspaceRoot);
  process.env.NX_DAEMON = 'false';
  process.env.NX_NO_CLOUD = 'true';

  const started = performance.now();
  const adapter = loadAdapter(workspaceRoot);
  const graphStarted = performance.now();
  const graph = await adapter.createProjectGraphAsync();
  const graphInitializationMs = elapsed(graphStarted);
  const nxJson = adapter.readNxJson();
  const packageJson = adapter.readPackageJson();
  const state: LoadedEvaluatorState = {
    adapter,
    workspaceRoot,
    graph,
    nxJson,
    packageJson,
    graphInitializationMs,
  };
  const operations: Record<string, unknown>[] = [];
  for (const operation of request.operations) {
    const operationStarted = performance.now();
    if (operation.kind === 'contracts') {
      const cases = Array.isArray(operation.cases) ? operation.cases : [];
      const results: Record<string, unknown>[] = [];
      for (const input of cases) {
        results.push(await evaluateContractCase(state, input));
      }
      operations.push({
        kind: 'contracts',
        results,
        durationMs: elapsed(operationStarted),
      });
    } else if (operation.kind === 'queries') {
      const queries = Array.isArray(operation.queries) ? operation.queries : [];
      const results: Record<string, unknown>[] = [];
      for (const query of queries) {
        const queryStarted = performance.now();
        try {
          const result = await evaluateQuery(state, query);
          results.push({
            id: query.id,
            ...result,
            durationMs: elapsed(queryStarted),
            error: null,
          });
        } catch (error) {
          results.push({
            id: query.id,
            projects: null,
            affectedProjects: null,
            nodeTags: {},
            taskGraph: null,
            durationMs: elapsed(queryStarted),
            error: error instanceof Error ? error.message : String(error),
          });
        }
      }
      operations.push({
        kind: 'queries',
        results,
        durationMs: elapsed(operationStarted),
      });
    } else {
      throw new Error(`unsupported-operation-kind: ${String((operation as any).kind)}`);
    }
  }
  const workspaceProjects: Record<string, string[]> = {};
  for (const projectName of Object.keys(graph.nodes ?? {}).sort()) {
    const targets = Object.keys(graph.nodes[projectName]?.data?.targets ?? {}).sort();
    workspaceProjects[projectName] = targets;
  }
  return {
    schemaVersion: 1,
    evaluator: {
      name: 'memwell-ci-nx-graph-evaluator',
      version: 1,
      nxVersion: adapter.nxVersion,
    },
    metrics: {
      graphInitializationCount: 1,
      nxSubprocessCount: 0,
      graphInitializationMs,
      totalDurationMs: elapsed(started),
      workspaceRoot,
    },
    workspace: {
      projects: Object.keys(workspaceProjects).sort(),
      targetsByProject: workspaceProjects,
    },
    operations,
  };
}

async function main(): Promise<number> {
  let args: { input: string; output: string };
  try {
    args = parseArgs(process.argv.slice(2));
  } catch (error) {
    process.stderr.write(`${error instanceof Error ? error.message : String(error)}\n`);
    return 2;
  }
  let request: EvaluatorRequest;
  try {
    request = JSON.parse(readFileSync(args.input, 'utf8')) as EvaluatorRequest;
  } catch (error) {
    writeResponse(args.output, {
      schemaVersion: 1,
      fatalError: `invalid-request: ${error instanceof Error ? error.message : String(error)}`,
      metrics: {
        graphInitializationCount: 0,
        nxSubprocessCount: 0,
      },
    });
    return 2;
  }
  try {
    const response = await evaluateOperations(request);
    writeResponse(args.output, response);
    return 0;
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    writeResponse(args.output, {
      schemaVersion: 1,
      fatalError: message,
      metrics: {
        graphInitializationCount: message.startsWith('invalid-request') ? 0 : 1,
        nxSubprocessCount: 0,
      },
    });
    process.stderr.write(`${message}\n`);
    return 1;
  }
}

main().then(
  (code) => {
    process.exitCode = code;
  },
  (error) => {
    process.stderr.write(
      `${error instanceof Error ? (error.stack ?? error.message) : String(error)}\n`,
    );
    process.exitCode = 1;
  },
);
