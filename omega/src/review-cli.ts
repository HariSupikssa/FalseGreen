import { isAbsolute } from "node:path";
import { engine, exclusive, runPath } from "./batch.js";
import { reviewGraph, type Case } from "./review.js";
import { DiagnosticError } from "./tools.js";

async function main() {
  const [id, mode, bin, ...extra] = process.argv.slice(2);
  const dir = runPath(id);
  const call = engine(id);
  const item = call<Case | null>("review-case");
  if (!item) return { status: "needs_human", reason: "No eligible R1 survivor" };
  if (!mode) return { status: "preflight-only", mutationId: item.record.mutation.key, providerCalls: 0 };
  const caps = { GEMINI: Number(process.env.FG_GEMINI_RUN_CAP_MICROS),
    TIRION: Number(process.env.FG_TIRION_RUN_CAP_MICROS) };
  if (mode !== "--approved-live" || !bin || !isAbsolute(bin) || extra.length ||
      Object.values(caps).some(cap => !Number.isSafeInteger(cap) || cap <= 0)) {
    throw new DiagnosticError("Live review requires explicit approval, positive caps and an absolute Tirion binary");
  }
  return exclusive(dir, () => reviewGraph(dir, call, item, bin, caps));
}
main().then(value => console.log(JSON.stringify(value, null, 2))).catch(error => {
  console.error(error instanceof DiagnosticError ? error.message : "Review blocked; inspect provider receipts");
  process.exitCode = 1;
});
