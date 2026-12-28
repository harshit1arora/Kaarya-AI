import type { LivePack, LiveTask } from "./live-api";

type Step = Pick<LivePack["steps"][number], "id" | "evidenceRequired">;
type Source = Pick<LiveTask["evidence"][number], "stepId" | "type" | "status" | "quality" | "supersededBy">;
const unusable = ["blurred", "dark", "glare", "unreadable"];

/** Workers photograph paper records, so file an upload under what the step still needs. */
export function evidenceType(mime: string, step: Step | undefined, evidence: Source[]) {
  const pdf = mime === "application/pdf";
  const kinds: Array<"photo" | "document" | "form"> = pdf ? ["document", "form"] : ["photo", "document", "form"];
  const missing = step?.evidenceRequired?.filter((need) =>
    evidence.filter((e) => e.stepId === step.id && e.type === need.type && e.status === "ready" &&
      !e.supersededBy && !unusable.includes(e.quality)).length < need.min) ?? [];
  return kinds.find((kind) => missing.some((need) => need.type === kind)) ?? kinds[0];
}
