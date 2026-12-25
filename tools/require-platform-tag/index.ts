import type { ConformanceViolation } from '@nx/conformance';
import { createConformanceRule } from '@nx/conformance';

export default createConformanceRule({
  name: 'require-platform-tag',
  category: 'maintainability',
  description: 'Every project must have a platform:* tag',
  implementation: (context) => {
    const violations: ConformanceViolation[] = [];

    for (const projectName of Object.keys(context.projectGraph.nodes)) {
      const node = context.projectGraph.nodes[projectName];
      const tags = (node.data?.tags ?? []) as string[];
      const hasPlatformTag = tags.some((t) => t.startsWith('platform:'));
      if (!hasPlatformTag) {
        violations.push({
          sourceProject: projectName,
          message: `Project "${projectName}" is missing a platform:* tag (e.g. platform:angular, platform:python, platform:bicep, platform:agnostic, platform:tools).`,
        });
      }
      if ((node.data?.root ?? '').startsWith('tools/') && !tags.includes('platform:tools')) {
        violations.push({
          sourceProject: projectName,
          message: `Project "${projectName}" is under tools/ and must use the platform:tools tag.`,
        });
      }
      const root = node.data?.root ?? '';
      if ((root === 'infra' || root.startsWith('infra/')) && !tags.includes('platform:bicep')) {
        violations.push({
          sourceProject: projectName,
          message: `Project "${projectName}" is under infra/ and must use the platform:bicep tag.`,
        });
      }
    }

    return Promise.resolve({
      severity: 'high',
      details: {
        violations,
      },
    });
  },
});
