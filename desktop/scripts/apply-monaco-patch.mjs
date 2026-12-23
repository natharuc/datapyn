import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const version = "0.57.0";
export const MONACO_PATCH_TARGET = "esm/vs/editor/contrib/suggest/browser/suggestModel.js";
const fail = message => { throw new Error(`Monaco suggest patch: ${message}`); };
export const sha256 = content => createHash("sha256").update(content).digest("hex");

// A phrase inserted in one input event (automation, text expanders) still changes
// the model once per character. shouldAutoTrigger() flushes the remaining changes,
// and one of them can start a newer request: it sets _context again but leaves
// _completionModel empty, which upstream then reads unconditionally.
export const before = "            if (shouldAutoTrigger && this._context) {";
export const after = "            if (shouldAutoTrigger && this._context && this._completionModel) {";
export const patchDefinitionHash = () => sha256(JSON.stringify({ before, after }));

export function patchMonaco(desktopRoot) {
  const packageRoot = resolve(desktopRoot, "node_modules/monaco-editor");
  const installed = JSON.parse(readFileSync(resolve(packageRoot, "package.json"), "utf8"));
  const manifest = JSON.parse(readFileSync(resolve(desktopRoot, "patches/monaco-editor-0.57.0-suggest-hashes.json"), "utf8"));
  if (installed.version !== version || manifest.version !== version) fail(`expected ${version}, found ${installed.version}`);
  if (manifest.patch_sha256 !== patchDefinitionHash()) fail("tracked patch digest mismatch");
  const expected = manifest.files[MONACO_PATCH_TARGET];
  if (!expected || Object.keys(manifest.files).length !== 1) fail("patch/manifest targets differ");
  const target = resolve(packageRoot, MONACO_PATCH_TARGET), current = readFileSync(target), currentHash = sha256(current);
  if (currentHash === expected.patched) return 0;
  if (currentHash !== expected.original) fail(`unexpected installed content: ${MONACO_PATCH_TARGET}`);
  const source = current.toString("utf8");
  if (source.split(before).length !== 2) fail("the exact upstream guard must occur once");
  const patched = source.replace(before, after);
  if (sha256(patched) !== expected.patched) fail(`patched digest mismatch: ${MONACO_PATCH_TARGET}`);
  writeFileSync(target, patched, "utf8");
  return 1;
}

const desktopRoot = resolve(dirname(fileURLToPath(import.meta.url)), "..");
if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const count = patchMonaco(desktopRoot);
  console.log(`Monaco ${version} suggest patch: ${count ? `${count} verified file patched` : "already applied"}.`);
}
