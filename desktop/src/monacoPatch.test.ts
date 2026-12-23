import { describe, expect, it } from "vitest";
import { mkdtempSync, mkdirSync, readFileSync, writeFileSync, rmSync } from "node:fs";
import { basename, dirname, join, resolve } from "node:path";
import { tmpdir } from "node:os";
import { fileURLToPath } from "node:url";
// @ts-expect-error Maintenance script is an independently executable Node module.
import { after, before, MONACO_PATCH_TARGET, patchMonaco, sha256 } from "../scripts/apply-monaco-patch.mjs";

const desktop = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const packagePath = "node_modules/monaco-editor", manifestName = "monaco-editor-0.57.0-suggest-hashes.json";
const manifestText = readFileSync(join(desktop, "patches", manifestName), "utf8"), manifest = JSON.parse(manifestText);
const installed = () => readFileSync(join(desktop, packagePath, MONACO_PATCH_TARGET), "utf8");

function fixture(test: (root: string, target: string) => void) {
  const root = mkdtempSync(join(tmpdir(), "datapyn-monaco-patch-")), target = join(root, packagePath, MONACO_PATCH_TARGET);
  try {
    mkdirSync(join(root, "patches")); mkdirSync(dirname(target), { recursive: true });
    writeFileSync(join(root, "patches", manifestName), manifestText);
    writeFileSync(join(root, packagePath, "package.json"), JSON.stringify({ version: "0.57.0" }));
    const original = installed().replace(after, before);
    expect(sha256(original)).toBe(manifest.files[MONACO_PATCH_TARGET].original);
    writeFileSync(target, original);
    test(root, target);
  } finally {
    if (dirname(root) !== resolve(tmpdir()) || !basename(root).startsWith("datapyn-monaco-patch-")) throw new Error("Unexpected temporary fixture path");
    rmSync(root, { recursive: true, force: true });
  }
}

/** Run Monaco's own method while a phrase inserted at once still has a pending change event. */
function insertPhrase(source: string) {
  const start = source.indexOf("    _onNewContext(ctx) {"), end = source.indexOf("\n    }\n", start) + "\n    }".length;
  const word = (startColumn: number) => ({ lineNumber: 1, column: startColumn + 4, leadingLineContent: "", leadingWord: { word: "cust", startColumn }, triggerOptions: { auto: true } });
  const next = word(20);
  const requests: unknown[] = [];
  let pendingEvents = 1;
  const shouldAutoTrigger = () => { if (pendingEvents-- > 0) onNewContext.call(suggest, next); return true; };
  const onNewContext = new Function("LineContext", "getLeadingWhitespace", `return ({${source.slice(start, end)}})._onNewContext;`)({ shouldAutoTrigger }, () => "") as (context: unknown) => void;
  const suggest: Record<string, unknown> = {
    _editor: {}, _context: word(1), _completionModel: { getItemsByProvider: () => new Map() },
    // The parts of SuggestModel.trigger() that matter: a new context, with results still to come.
    trigger(options: unknown) { requests.push(options); this._completionModel = undefined; this._context = next; },
    cancel() { throw new Error("The newer request must survive"); },
  };
  onNewContext.call(suggest, next);
  return requests;
}

describe("Monaco suggestions while text arrives in bulk", () => {
  it("keeps the newer request started by a pending change instead of throwing", () => {
    expect(insertPhrase(installed())).toHaveLength(1);
    // Drop the patch once an upgraded Monaco no longer fails here.
    expect(() => insertPhrase(installed().replace(after, before))).toThrow("getItemsByProvider");
  });

  it("is applied to the installed package and is idempotent", () => {
    expect(sha256(installed())).toBe(manifest.files[MONACO_PATCH_TARGET].patched);
    fixture((root, target) => {
      expect(patchMonaco(root)).toBe(1);
      expect(sha256(readFileSync(target))).toBe(manifest.files[MONACO_PATCH_TARGET].patched);
      expect(patchMonaco(root)).toBe(0);
    });
  });

  it("fails closed on unexpected content, a dependency upgrade or a changed patch definition", () => fixture((root, target) => {
    const original = readFileSync(target), metadata = join(root, packagePath, "package.json");
    writeFileSync(target, "unknown upstream code\n");
    expect(() => patchMonaco(root)).toThrow("unexpected installed content");
    expect(readFileSync(target, "utf8")).toBe("unknown upstream code\n");
    writeFileSync(target, original); writeFileSync(metadata, JSON.stringify({ version: "0.58.0" }));
    expect(() => patchMonaco(root)).toThrow("expected 0.57.0, found 0.58.0");
    writeFileSync(metadata, JSON.stringify({ version: "0.57.0" }));
    writeFileSync(join(root, "patches", manifestName), JSON.stringify({ ...manifest, patch_sha256: "modified" }));
    expect(() => patchMonaco(root)).toThrow("tracked patch digest mismatch");
    expect(readFileSync(target).equals(original)).toBe(true);
  }));
});
