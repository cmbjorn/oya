#!/usr/bin/env node
// Krypterer en ferdig bygget kalender.html til kalender.enc.json i roten av nettstedet,
// som innloggingssiden låser opp i nettleseren.
//
//   node verktoy/bygg_nettsted.mjs [sti/til/kalender.html]
//
// Brukernavn og passord leses fra LAGOYA_BRUKER / LAGOYA_PASSORD, ellers spør skriptet.
// De lagres ingen steder: bare det krypterte innholdet skrives til disk.

import { readFileSync, writeFileSync, existsSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createInterface } from 'node:readline';

const ITERASJONER = 600_000;
const her = dirname(fileURLToPath(import.meta.url));
const kilde = resolve(process.argv[2] ?? 'kalender.html');
const utfil = join(her, '..', 'kalender.enc.json');

const b64 = u => Buffer.from(u).toString('base64');
const fraB64 = s => new Uint8Array(Buffer.from(s, 'base64'));

function spor(tekst, skjult = false) {
  return new Promise(ferdig => {
    const rl = createInterface({ input: process.stdin, output: process.stdout, terminal: true });
    if (skjult) rl._writeToOutput = s => { if (s.includes(tekst)) process.stdout.write(tekst); };
    rl.question(tekst, svar => { rl.close(); if (skjult) process.stdout.write('\n'); ferdig(svar); });
  });
}

// Må være identisk med utledNokkel() i nettsted/index.html.
async function utledNokkel(bruker, passord, salt, iter) {
  const hemmelig = new TextEncoder().encode(bruker.trim().toLowerCase().normalize('NFC') + '\n' + passord.normalize('NFC'));
  const materiale = await crypto.subtle.importKey('raw', hemmelig, 'PBKDF2', false, ['deriveBits']);
  const raa = await crypto.subtle.deriveBits({ name: 'PBKDF2', hash: 'SHA-256', salt, iterations: iter }, materiale, 256);
  return crypto.subtle.importKey('raw', raa, 'AES-GCM', false, ['encrypt', 'decrypt']);
}

if (!existsSync(kilde)) {
  console.error(`Fant ikke ${kilde} – bygg kalenderen med lagoya.py først.`);
  process.exit(1);
}

const bruker = process.env.LAGOYA_BRUKER ?? await spor('Brukernavn: ');
const passord = process.env.LAGOYA_PASSORD ?? await spor('Passord: ', true);
if (!bruker.trim() || !passord) {
  console.error('Brukernavn og passord kan ikke være tomme.');
  process.exit(1);
}

// Det som bare skal med i den publiserte utgaven: ingen indeksering, ingen referrer til lagoya.no, og en logg ut-lenke.
const TILLEGG_HODE = '<meta name="robots" content="noindex, nofollow"><meta name="referrer" content="no-referrer">';
const TILLEGG_BUNN =
  '<a href="#" id="logg-ut" style="position:fixed;right:14px;bottom:12px;z-index:60;padding:5px 12px;border-radius:999px;' +
  'background:var(--surface);border:1px solid var(--line);color:var(--text-2);font-size:12.5px;text-decoration:none">Logg ut</a>' +
  '<script>document.getElementById("logg-ut").addEventListener("click",function(e){e.preventDefault();' +
  'try{localStorage.removeItem("oy.nokkel")}catch(_){}location.reload()})</script>';

let html = readFileSync(kilde, 'utf8');
if (!html.includes('<meta charset="utf-8">') || !html.includes('</body>')) {
  console.error('kalender.html ser ikke ut som forventet.');
  process.exit(1);
}
html = html.replace('<meta charset="utf-8">', '<meta charset="utf-8">' + TILLEGG_HODE).replace('</body>', TILLEGG_BUNN + '</body>');

// Samme salt som sist, slik at de som allerede er logget inn slipper å gjøre det på nytt
// (så lenge brukernavn og passord er uendret). IV er alltid ny.
let salt = crypto.getRandomValues(new Uint8Array(16));
if (existsSync(utfil)) {
  try {
    const forrige = JSON.parse(readFileSync(utfil, 'utf8'));
    if (forrige.iter === ITERASJONER && forrige.salt) salt = fraB64(forrige.salt);
  } catch { /* ny salt */ }
}
const iv = crypto.getRandomValues(new Uint8Array(12));
const nokkel = await utledNokkel(bruker, passord, salt, ITERASJONER);
const ct = new Uint8Array(await crypto.subtle.encrypt({ name: 'AES-GCM', iv }, nokkel, new TextEncoder().encode(html)));

const pakke = { v: 1, kdf: 'PBKDF2-SHA256', iter: ITERASJONER, salt: b64(salt), iv: b64(iv), ct: b64(ct) };
writeFileSync(utfil, JSON.stringify(pakke));

// Kontroll: det som ble skrevet lar seg låse opp igjen.
const lest = JSON.parse(readFileSync(utfil, 'utf8'));
const tilbake = await crypto.subtle.decrypt({ name: 'AES-GCM', iv: fraB64(lest.iv) }, nokkel, fraB64(lest.ct));
if (new TextDecoder().decode(tilbake) !== html) {
  console.error('Kontrollen feilet: dekryptert innhold avviker.');
  process.exit(1);
}
console.log(`Skrev ${resolve(utfil)} (${Math.round(JSON.stringify(pakke).length / 1024)} kB kryptert).`);
