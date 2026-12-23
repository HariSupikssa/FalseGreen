import { command } from "./batch.js";
import { DiagnosticError } from "./tools.js";

const [mode, run, target] = process.argv.slice(2);
command(mode, run, target).then(info => console.log(JSON.stringify(info, null, 2))).catch(error => {
  console.error(error instanceof DiagnosticError ? error.message : "Batch unavailable: check ID, inputs and ledger");
  process.exitCode = 1;
});
