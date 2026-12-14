// Parses every ```mermaid block in the given Markdown files with the real Mermaid parser,
// so a diagram that would show "Parse error" in Obsidian or a wiki fails here first.
// Read-only: writes nothing into the vault and touches no network.
//
// Dependencies: node 18 or newer, plus the npm packages `mermaid` (version 11) and `jsdom`.
// They are NOT installed by this script. It looks for them, in order, in:
//   1. the folder named by the VAULT_KIT_MERMAID_HOME environment variable
//   2. <home>/.cache/vault-kit/mermaid-check
// Each must hold node_modules/mermaid and node_modules/jsdom. To create the second one, once:
//   mkdir -p ~/.cache/vault-kit/mermaid-check && cd ~/.cache/vault-kit/mermaid-check
//   npm init -y && npm install mermaid@11 jsdom
//
// Usage: node check_mermaid.mjs <file.md> [more.md ...]
// Exit codes: 0 all parse, 1 at least one block fails, 2 bad usage or dependencies not found.
import { existsSync, readFileSync } from 'node:fs';
import { homedir } from 'node:os';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';

const files = process.argv.slice(2);
if (files.length === 0) {
  console.log('Usage: node check_mermaid.mjs <file.md> [more.md ...]');
  process.exit(2);
}

const candidates = [process.env.VAULT_KIT_MERMAID_HOME, join(homedir(), '.cache', 'vault-kit', 'mermaid-check')]
  .filter(Boolean);
const cacheRoot = candidates.find((dir) => existsSync(join(dir, 'node_modules', 'mermaid')));
if (!cacheRoot || !existsSync(join(cacheRoot, 'node_modules', 'jsdom'))) {
  console.log('The mermaid and jsdom packages were not found. Looked in:');
  for (const dir of candidates) console.log(`  ${dir}`);
  console.log('Install them once (see the top of this script), or set VAULT_KIT_MERMAID_HOME.');
  process.exit(2);
}
const fromCache = (pkg, entry) => import(pathToFileURL(join(cacheRoot, 'node_modules', pkg, entry)).href);

const { JSDOM } = await fromCache('jsdom', 'lib/api.js');
const dom = new JSDOM('<!doctype html><html><body></body></html>');
globalThis.window = dom.window;
globalThis.document = dom.window.document;
globalThis.DOMParser = dom.window.DOMParser;
globalThis.Element = dom.window.Element;
const mermaid = (await fromCache('mermaid', 'dist/mermaid.core.mjs')).default;
mermaid.initialize({ startOnLoad: false });

let failed = 0;
let total = 0;
for (const file of files) {
  const lines = readFileSync(file, 'utf8').split(/\r?\n/);
  let block = null;
  let firstLine = 0;
  for (let i = 0; i < lines.length; i++) {
    const text = lines[i].trim();
    if (block === null && text.startsWith('```mermaid')) {
      block = [];
      firstLine = i + 2;
    } else if (block !== null && text === '```') {
      total++;
      try {
        await mermaid.parse(block.join('\n'));
      } catch (err) {
        failed++;
        const detail = String(err?.message ?? err).split('\n').slice(0, 3).join('\n    ');
        console.log(`The diagram starting at ${file}:${firstLine} does not parse:\n    ${detail}`);
      }
      block = null;
    } else if (block !== null) {
      block.push(lines[i]);
    }
  }
}
console.log(`${total} Mermaid diagrams checked in ${files.length} file(s); ${failed} failed to parse.`);
process.exit(failed ? 1 : 0);
