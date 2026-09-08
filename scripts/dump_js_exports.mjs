// Usage: node scripts/dump_js_exports.mjs <file.js> [<file.js> ...]
// Imports each ESM module and prints {"<file>": {"<exportName>": <value>}} as JSON to stdout.
import { pathToFileURL } from "node:url";
import { resolve } from "node:path";

const out = {};
for (const f of process.argv.slice(2)) {
  try {
    const mod = await import(pathToFileURL(resolve(f)).href);
    const obj = {};
    for (const [k, v] of Object.entries(mod)) {
      if (typeof v === "function") continue;
      obj[k] = v;
    }
    out[f] = obj;
  } catch (e) {
    out[f] = { __error: String(e && e.message || e) };
  }
}
process.stdout.write(JSON.stringify(out, null, 0));
