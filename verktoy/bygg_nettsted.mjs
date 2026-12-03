#!/usr/bin/env node
// Lager den publiserte siden index.html: kalenderen fra lagoya.py med øya-introen lagt foran.
//
//   node verktoy/bygg_nettsted.mjs [sti/til/kalender.html]

import { readFileSync, writeFileSync, existsSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const her = dirname(fileURLToPath(import.meta.url));
const kilde = resolve(process.argv[2] ?? 'kalender.html');
const utfil = join(her, '..', 'index.html');

if (!existsSync(kilde)) {
  console.error(`Fant ikke ${kilde} – bygg kalenderen med lagoya.py først.`);
  process.exit(1);
}

let html = readFileSync(kilde, 'utf8');
const intro = readFileSync(join(her, 'intro.html'), 'utf8');
if (!html.includes('<meta charset="utf-8">') || !html.includes('<body>')) {
  console.error('kalender.html ser ikke ut som forventet.');
  process.exit(1);
}

html = html
  .replace('<meta charset="utf-8">',
    '<meta charset="utf-8"><meta name="robots" content="noindex, nofollow"><meta name="referrer" content="no-referrer">')
  .replace('<body>', '<body>\n' + intro);

writeFileSync(utfil, html);
console.log(`Skrev ${resolve(utfil)} (${Math.round(html.length / 1024)} kB).`);
