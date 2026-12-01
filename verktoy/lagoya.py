#!/usr/bin/env python3
"""Samlet ledighetskalender for hyttene på Lågøya.

Henter ledighet natt for natt fra søket på lagoya.no (det samme oppslaget som
«Ankomst / Avreise / Søk» på nettsiden gjør) og bygger kalender.html.

    python3 lagoya.py                 # hent ledighet, bygg kalender.html og åpne den
    python3 lagoya.py --bare-bygg     # bygg kalenderen på nytt fra sist hentede data
    python3 lagoya.py --fra 2027-06-01 --til 2027-08-31

Bare standardbiblioteket brukes. Ett oppslag per natt, med pause mellom hvert.
"""

from __future__ import annotations

import argparse
import json
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from datetime import date, datetime, timedelta
from pathlib import Path

NETTSTED = "https://www.lagoya.no"
BRUKERAGENT = "lagoya-ledighetskalender/1.0 (privat oversikt, ett oppslag per natt)"

# Bookbar sesong per år (første ankomstdag, siste avreisedag), fra hyttesidene på lagoya.no.
# År som ikke står her får 1. april – 15. oktober.
SESONGER = {
    2027: (date(2027, 4, 16), date(2027, 10, 10)),
}

# Hyttene slik de står på lagoya.no. Ukjente hytter i svaret legges til automatisk.
HYTTER = [
    ("dompa", "Dompa", 6),
    ("enern", "Enern", 10),
    ("fjellheim", "Fjellheim", 8),
    ("fjordglott", "Fjordgløtt", 6),
    ("furulund", "Furulund", 12),
    ("hylla", "Hylla", 5),
    ("hogda", "Høgda", 9),
    ("knausen", "Knausen", 6),
    ("makeskjaer", "Måkeskjær", 6),
    ("nordnes", "Nordnes", 6),
    ("skrenten", "Skrenten", 5),
    ("sletta", "Sletta", 6),
    ("solhoy", "Solhøy", 5),
    ("steinroys", "Steinrøys", 6),
    ("sydnes", "Sydnes", 10),
    ("toppas", "Toppås", 8),
    ("utsikten", "Utsikten", 6),
    ("varden", "Varden", 7),
    ("vesthytta", "Vesthytta", 5),
]


# ---------- kalenderregler ----------

def forste_paskedag(aar: int) -> date:
    """Første påskedag (gregoriansk, Meeus/Jones/Butcher)."""
    a = aar % 19
    b, c = divmod(aar, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    maaned, dag = divmod(h + l - 7 * m + 114, 31)
    return date(aar, maaned, dag + 1)


def helligdager(aar: int) -> dict[date, str]:
    """Offentlige fridager i Norge."""
    p = forste_paskedag(aar)
    dager: dict[date, list[str]] = {}

    def legg_til(d: date, navn: str) -> None:
        dager.setdefault(d, []).append(navn)

    legg_til(date(aar, 1, 1), "1. nyttårsdag")
    legg_til(p - timedelta(days=3), "Skjærtorsdag")
    legg_til(p - timedelta(days=2), "Langfredag")
    legg_til(p, "1. påskedag")
    legg_til(p + timedelta(days=1), "2. påskedag")
    legg_til(date(aar, 5, 1), "Arbeidernes dag")
    legg_til(date(aar, 5, 17), "Grunnlovsdag")
    legg_til(p + timedelta(days=39), "Kr. himmelfartsdag")
    legg_til(p + timedelta(days=49), "1. pinsedag")
    legg_til(p + timedelta(days=50), "2. pinsedag")
    legg_til(date(aar, 12, 25), "1. juledag")
    legg_til(date(aar, 12, 26), "2. juledag")
    return {d: " / ".join(navn) for d, navn in dager.items()}


def baaten_gaar(d: date) -> bool:
    """Rutebåten (Ruter B21) etter hovedregelen på lagoya.no/adkomst:

    - hver dag 1. juni – 31. august
    - fredag–søndag fra påske til og med uke 40
    - i tillegg 1. mai, Kristi himmelfartsdag og 2. pinsedag
    """
    aar = d.year
    paske = forste_paskedag(aar)
    if date(aar, 6, 1) <= d <= date(aar, 8, 31):
        return True
    langfredag = paske - timedelta(days=2)
    sondag_uke_40 = date.fromisocalendar(aar, 40, 7)
    if langfredag <= d <= sondag_uke_40 and d.weekday() >= 4:
        return True
    return d in (date(aar, 5, 1), paske + timedelta(days=39), paske + timedelta(days=50))


def standardperiode(i_dag: date) -> tuple[date, date]:
    for aar in (i_dag.year, i_dag.year + 1):
        start, slutt = SESONGER.get(aar, (date(aar, 4, 1), date(aar, 10, 15)))
        if i_dag < slutt:
            return max(start, i_dag), slutt
    raise AssertionError("uoppnåelig")


# ---------- henting ----------

class HentFeil(Exception):
    pass


def ssl_kontekst() -> ssl.SSLContext:
    """Vanlig sertifikatkontroll. Python fra python.org på Mac mangler ofte rotsertifikater,
    så da brukes certifi eller systemets egen samling i stedet."""
    kontekst = ssl.create_default_context()
    if kontekst.cert_store_stats()["x509_ca"] == 0:
        try:
            import certifi
            kontekst.load_verify_locations(certifi.where())
        except ImportError:
            for sti in ("/etc/ssl/cert.pem", "/etc/ssl/certs/ca-certificates.crt"):
                if Path(sti).exists():
                    kontekst.load_verify_locations(sti)
                    break
    return kontekst


SSL_KONTEKST = ssl_kontekst()


def hent_natt(base_url: str, natt: date, forsok: int = 3) -> dict[str, object]:
    """Returnerer {hytte-slug: pris} for hyttene som er ledige natten som starter `natt`."""
    sporring = urllib.parse.urlencode(
        {"startDate": natt.isoformat(), "endDate": (natt + timedelta(days=1)).isoformat()}
    )
    url = f"{base_url}/api/kart-sok?{sporring}"
    foresporsel = urllib.request.Request(
        url, headers={"User-Agent": BRUKERAGENT, "Accept": "application/json"}
    )
    siste_feil = ""
    for nummer in range(forsok):
        if nummer:
            time.sleep(5 * nummer)
        try:
            with urllib.request.urlopen(foresporsel, timeout=30, context=SSL_KONTEKST) as svar:
                raa = svar.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as feil:
            kropp = " ".join(feil.read(300).decode("utf-8", errors="replace").split())
            siste_feil = f"HTTP {feil.code} fra {url} – {kropp[:160]}"
            if feil.code in (429, 500, 502, 503, 504):
                continue
            raise HentFeil(siste_feil) from feil
        except (urllib.error.URLError, TimeoutError) as feil:
            siste_feil = str(feil)
            continue
        try:
            data = json.loads(raa)
        except json.JSONDecodeError as feil:
            raise HentFeil(f"Svaret er ikke JSON: {raa[:300]!r}") from feil
        priser = data.get("prices") if isinstance(data, dict) else None
        if not isinstance(priser, dict):
            raise HentFeil(f"Uventet svarformat (mangler «prices»): {raa[:300]!r}")
        return {slug: pris for slug, pris in priser.items() if pris is not None and pris is not False}
    raise HentFeil(siste_feil or "ukjent feil")


def hent_alle(base_url: str, fra: date, til: date, pause: float, stille: bool = False) -> dict[str, dict | None]:
    """Henter alle netter i [fra, til). Netter som feilet får verdien None."""
    netter: dict[str, dict | None] = {}
    antall = (til - fra).days
    feil_paa_rad = 0
    try:
        for i in range(antall):
            natt = fra + timedelta(days=i)
            try:
                ledige = hent_natt(base_url, natt)
                feil_paa_rad = 0
            except HentFeil as feil:
                if not any(v is not None for v in netter.values()):
                    # Ingenting har virket ennå: da er det oppsettet som er feil, ikke én natt.
                    sys.exit(f"\nKunne ikke hente ledighet for {natt}: {feil}")
                ledige = None
                feil_paa_rad += 1
                print(f"\n  {natt}: feilet ({feil})")
                if feil_paa_rad >= 5:
                    print("Fem feil på rad – avbryter hentingen.")
                    break
            netter[natt.isoformat()] = ledige
            if not stille:
                merke = "?" if ledige is None else str(len(ledige))
                print(f"\r  {i + 1}/{antall}  {natt}  ledige hytter: {merke:<3}", end="", flush=True)
            if i + 1 < antall:
                time.sleep(pause)
    except KeyboardInterrupt:
        print("\nAvbrutt – bygger kalender av det som er hentet.")
    print()
    return netter


# ---------- bygging ----------

def bygg_kalenderdata(raa: dict) -> dict:
    fra = date.fromisoformat(raa["fra"])
    til = date.fromisoformat(raa["til"])
    netter: dict[str, dict | None] = raa["netter"]

    hytter = [{"slug": s, "navn": n, "senger": b} for s, n, b in HYTTER]
    kjente = {h["slug"] for h in hytter}
    for ledige in netter.values():
        for slug in ledige or ():
            if slug not in kjente:
                kjente.add(slug)
                hytter.append({"slug": slug, "navn": slug.replace("-", " ").title(), "senger": None})

    fridager: dict[date, str] = {}
    for aar in range(fra.year, til.year + 1):
        fridager.update(helligdager(aar))

    dager = []
    for i in range((til - fra).days + 1):
        d = fra + timedelta(days=i)
        if d == til:
            ledig: list[str] | None = []  # siste rad er bare avreisedag
        elif netter.get(d.isoformat()) is None:
            ledig = None  # ikke hentet / feilet
        else:
            ledig = sorted(netter[d.isoformat()])
        dager.append({"d": d.isoformat(), "fri": fridager.get(d), "baat": baaten_gaar(d), "ledig": ledig})

    return {"hentet": raa["hentet"], "nettsted": NETTSTED, "hytter": hytter, "dager": dager}


def bygg_html(mappe: Path, raa: dict) -> Path:
    mal = (Path(__file__).resolve().parent / "kalender_mal.html").read_text(encoding="utf-8")
    innhold = json.dumps(bygg_kalenderdata(raa), ensure_ascii=False, separators=(",", ":"))
    ut = mappe / "kalender.html"
    ut.write_text(mal.replace("__LAGOYA_DATA__", innhold.replace("</", "<\\/")), encoding="utf-8")
    return ut


def main() -> None:
    p = argparse.ArgumentParser(description="Samlet ledighetskalender for hyttene på Lågøya.")
    p.add_argument("--fra", type=date.fromisoformat, help="første ankomstdag (ÅÅÅÅ-MM-DD)")
    p.add_argument("--til", type=date.fromisoformat, help="siste avreisedag (ÅÅÅÅ-MM-DD)")
    p.add_argument("--pause", type=float, default=0.5, help="sekunder mellom hvert oppslag (standard 0.5)")
    p.add_argument("--bare-bygg", action="store_true", help="ikke hent, bygg fra data/ledighet.json")
    p.add_argument("--ikke-apne", action="store_true", help="ikke åpne kalenderen i nettleseren")
    p.add_argument("--stille", action="store_true", help="ikke skriv ut ledighet underveis (for åpne logger)")
    p.add_argument("--mappe", type=Path, default=Path(__file__).parent, help="hvor data og kalender lagres")
    p.add_argument("--base-url", default=NETTSTED, help=argparse.SUPPRESS)  # for testing mot lokal server
    a = p.parse_args()

    datafil = a.mappe / "data" / "ledighet.json"

    if a.bare_bygg:
        if not datafil.exists():
            sys.exit(f"Fant ikke {datafil} – kjør uten --bare-bygg først.")
        raa = json.loads(datafil.read_text(encoding="utf-8"))
    else:
        start, slutt = standardperiode(date.today())
        fra, til = a.fra or start, a.til or slutt
        if til <= fra:
            sys.exit("--til må være etter --fra.")
        antall = (til - fra).days
        print(f"Henter ledighet for {antall} netter, {fra} – {til} (ca. {antall * (a.pause + 0.5) / 60:.0f} min).")
        netter = hent_alle(a.base_url.rstrip("/"), fra, til, a.pause, a.stille)
        if not any(v is not None for v in netter.values()):
            sys.exit("Ingen netter ble hentet.")
        raa = {
            "hentet": datetime.now().astimezone().isoformat(timespec="seconds"),
            "fra": fra.isoformat(),
            "til": til.isoformat(),
            "netter": netter,
        }
        datafil.parent.mkdir(parents=True, exist_ok=True)
        datafil.write_text(json.dumps(raa, ensure_ascii=False, indent=1), encoding="utf-8")

    ut = bygg_html(a.mappe, raa)
    if a.stille:
        hentet = sum(v is not None for v in raa["netter"].values())
        print(f"Hentet {hentet} av {len(raa['netter'])} netter. Kalender bygget.")
    else:
        ledige_netter = sum(len(v) for v in raa["netter"].values() if v)
        print(f"{ledige_netter} ledige hyttenetter. Kalender: {ut}")
    if not a.ikke_apne:
        webbrowser.open(ut.resolve().as_uri())


if __name__ == "__main__":
    main()
