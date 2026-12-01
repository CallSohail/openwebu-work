// Excalidraw falls back to esm.sh for its fonts. Point that fallback at the folder the files are
// served from, so a self-hosted editor never contacts esm.sh (and passes the page's CSP).
import { readdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";

const out = process.argv[2];
const fallback = /`https:\/\/esm\.sh\/\$\{[^`]*`[^`]*`[^}]*\}\/dist\/prod\/`/g;
let replaced = 0;
for (const name of readdirSync(out).filter((f) => f.endsWith(".js"))) {
  const path = join(out, name);
  const text = readFileSync(path, "utf8");
  const next = text.replace(fallback, () => { replaced++; return 'new URL("./",import.meta.url).href'; });
  if (next !== text) writeFileSync(path, next);
}
const left = readdirSync(out).filter((f) => f.endsWith(".js") && readFileSync(join(out, f), "utf8").includes("esm.sh"));
if (replaced !== 1 || left.length) {
  console.error(`expected to replace the one esm.sh fallback, replaced ${replaced}; still mentioning esm.sh: ${left.join(", ")}`);
  process.exit(1);
}
