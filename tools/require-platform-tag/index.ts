import { createConformanceRule } from "@nx/conformance";
import type { ConformanceViolation } from "@nx/conformance";

export default createConformanceRule({
  name: "require-platform-tag",
  category: "maintainability",
  description: "Every project must have a platform:* tag",
  implementation: async (context) => {
    const violations: ConformanceViolation[] = [];

    for (const projectName of Object.keys(context.projectGraph.nodes)) {
      const node = context.projectGraph.nodes[projectName];
      const tags = (node.data?.tags ?? []) as string[];
      const hasPlatformTag = tags.some((t) => t.startsWith("platform:"));
      if (!hasPlatformTag) {
        violations.push({
          sourceProject: projectName,
          message: `Project "${projectName}" is missing a platform:* tag (e.g. platform:angular, platform:dotnet, platform:agnostic).`,
        });
      }
    }

    return {
      severity: "high",
      details: {
        violations,
      },
    };
  },
});
