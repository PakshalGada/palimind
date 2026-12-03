#!/usr/bin/env node
// Fail the build when the production bundle outgrows its budget.
// Run after `npm run build --prefix packages/frontend`.

import { readdirSync, readFileSync, statSync } from 'node:fs';
import { gzipSync } from 'node:zlib';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const assets = join(root, 'packages', 'frontend', 'dist', 'assets');
const dist = join(root, 'packages', 'frontend', 'dist');

const BUDGETS = {
  mainJsGzip: 250 * 1024,
  mainCssGzip: 60 * 1024,
  distBytes: 12 * 1024 * 1024,
};

function findMain(ext) {
  const file = readdirSync(assets).find(
    (name) => name.startsWith('main-') && name.endsWith(ext),
  );
  if (!file) throw new Error(`No main${ext} found in ${assets}`);
  return join(assets, file);
}

function gzipSize(file) {
  return gzipSync(readFileSync(file)).byteLength;
}

function dirSize(path) {
  let total = 0;
  for (const entry of readdirSync(path)) {
    const full = join(path, entry);
    const stat = statSync(full);
    total += stat.isDirectory() ? dirSize(full) : stat.size;
  }
  return total;
}

const rows = [
  ['main JS (gzip)', gzipSize(findMain('.js')), BUDGETS.mainJsGzip],
  ['main CSS (gzip)', gzipSize(findMain('.css')), BUDGETS.mainCssGzip],
  ['dist total', dirSize(dist), BUDGETS.distBytes],
];

let failed = false;
for (const [label, value, budget] of rows) {
  const ok = value <= budget;
  if (!ok) failed = true;
  const pct = ((value / budget) * 100).toFixed(0);
  console.log(
    `${ok ? 'ok  ' : 'FAIL'} ${label.padEnd(18)} ${(value / 1024).toFixed(1)} KB / ` +
      `${(budget / 1024).toFixed(0)} KB (${pct}%)`,
  );
}

if (failed) {
  console.error('\nBundle budget exceeded. See docs/engineering/performance.md.');
  process.exit(1);
}
