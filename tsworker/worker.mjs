// One request on stdin, one reply on stdout. See docs/TSWORKER_PROTOCOL.md.
import { codemod } from "./lib/codemod.mjs";
import { contract } from "./lib/contract.mjs";
import { BadRequest, parseRequest, PROTOCOL } from "./lib/protocol.mjs";
import { scan } from "./lib/scan.mjs";
import { types } from "./lib/types.mjs";

const OPERATIONS = { scan, codemod, contract, types };

function answer(bytes) {
  let op = null;
  try {
    const request = parseRequest(bytes, (value) => {
      op = value;
    });
    return { protocol: PROTOCOL, ok: true, op, result: OPERATIONS[request.op](request) };
  } catch (error) {
    if (error instanceof BadRequest) {
      return { protocol: PROTOCOL, ok: false, op, error: { code: error.code, message: error.message } };
    }
    // The message of an unexpected error could quote source code, so only its type and place are logged.
    const place = String(error?.stack).split("\n").filter((line) => line.startsWith("    at ")).slice(0, 5);
    process.stderr.write(`${error?.name}\n${place.join("\n")}\n`);
    return { protocol: PROTOCOL, ok: false, op, error: { code: "internal", message: "Unexpected error" } };
  }
}

const chunks = [];
for await (const chunk of process.stdin) chunks.push(chunk);
process.stdout.write(`${JSON.stringify(answer(Buffer.concat(chunks)))}\n`);
