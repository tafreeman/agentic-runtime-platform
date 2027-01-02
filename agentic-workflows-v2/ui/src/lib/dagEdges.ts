import type { DAGEdgeModel } from "../api/types";

const isReviewOrTest = (name: string) => /(review|test)/i.test(name);
const isDevRework = (name: string) =>
  /(rework|developer|generate|fix)/i.test(name);

/**
 * Ids (`source->target`) of edges that loop review/test work back into a
 * developer/rework step. The live DAG draws these as kickbacks.
 */
export function kickbackEdgeIds(
  edges: ReadonlyArray<Pick<DAGEdgeModel, "source" | "target">>
): Set<string> {
  return new Set(
    edges
      .filter((edge) => isReviewOrTest(edge.source) && isDevRework(edge.target))
      .map((edge) => `${edge.source}->${edge.target}`)
  );
}
