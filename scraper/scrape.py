#!/usr/bin/env python3
"""WohnungsRadar Dortmund-Süd – täglicher Scraper.

Fragt Kleinanzeigen, ImmoScout24 und Immowelt im Umkreis der PLZ ab,
rechnet Kalt-, Neben- und Energiekosten auf und schreibt site/listings.json.
Bereits bekannte Anzeigen behalten ihr "firstSeen"-Datum, neue landen oben.

Der Scraper ist bewusst zurückhaltend: ein Lauf pro Tag, Pausen zwischen
Anfragen, ehrlicher User-Agent. Sperrt ein Portal den Zugriff (403/429,
Captcha), wird das im Quellenstatus vermerkt – es wird nichts umgangen.
"""
from __future__ import annotations

import json
import random
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent.parent
CFG = json.loads((ROOT / "scraper" / "config.json").read_text(encoding="utf-8"))
DB_PATH = ROOT / "data" / "listings.json"
OUT_PATH = ROOT / "site" / "listings.json"

S = CFG["suche"]
NOW = datetime.now(timezone.utc).isoformat(timespec="seconds")

session = requests.Session()
session.headers.update({
    "User-Agent": CFG["scraper"]["user_agent"],
    "Accept-Language": "de-DE,de;q=0.9",
})


# --------------------------------------------------------------- Hilfen
def pause():
    lo, hi = CFG["scraper"]["pause_sekunden"]
    time.sleep(random.uniform(lo, hi))


class Blocked(Exception):
    pass


def fetch(url: str) -> str:
    r = session.get(url, timeout=30)
    if r.status_code in (401, 403, 429) or "captcha" in r.text[:5000].lower():
        raise Blocked(f"HTTP {r.status_code}")
    r.raise_for_status()
    return r.text


def num(text) -> float | None:
    """'1.234,56 €' -> 1234.56 ; '4,5' -> 4.5"""
    if text is None:
        return None
    if isinstance(text, (int, float)):
        return float(text)
    m = re.search(r"\d[\d.]*(?:,\d+)?", str(text))
    if not m:
        return None
    s = m.group(0)
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"\d{1,3}(\.\d{3})+", s):
        s = s.replace(".", "")
    try:
        return float(s)
    except ValueError:
        return None


AUSSCHLUSS = re.compile(
    r"(WG[- ]?Zimmer|\bWG\b(?![- ]?(tauglich|geeignet))|Tausch|Gesuch|gesucht|\bsuche[n]?\b|möbliert|Zwischenmiete|auf Zeit|Zimmer in|Ferienwohnung|Gewerbe|Praxis|Büro|Schwimmbad)",
    re.I,
)

HEIZUNG = [
    ("fernwaerme", r"fernw[äa]rme|nahw[äa]rme"),
    ("waermepumpe", r"w[äa]rmepumpe"),
    ("pellets", r"pellet|holz"),
    ("oel", r"\b[öo]l(heizung)?\b|heiz[öo]l"),
    ("strom_direkt", r"nachtspeicher|elektroheizung|strom(heizung)?\b"),
    ("gas", r"\bgas|erdgas|gasheizung|gas-?zentral|gas-?etagen|brennwert"),
]


def erkenne_heizung(text: str) -> str | None:
    t = text.lower()
    for key, pat in HEIZUNG:
        if re.search(pat, t):
            return key
    return None


def erkenne_kennwert(text: str):
    """Liefert (kWh/m²a, Klasse) aus Freitext."""
    kwh = None
    m = re.search(r"(\d{2,3}(?:[.,]\d+)?)\s*kwh\s*/?\s*\(?\s*(?:m²|m2|qm)", text, re.I)
    if m:
        kwh = num(m.group(1))
    k = re.search(r"(?:effizienzklasse|energieklasse|klasse)\s*:?\s*([A-H]\+?)\b", text, re.I)
    return kwh, (k.group(1).upper() if k else None)


def erkenne_aussen(text: str) -> dict:
    t = text.lower()
    res = {}
    for key, pat in [("balkon", r"balkon|loggia"), ("terrasse", r"terrasse"), ("garten", r"garten|gartennutzung")]:
        if re.search(r"(kein|ohne)\w*\s+(\w+\s+)?" + pat, t):
            res[key] = False
        elif re.search(pat, t):
            res[key] = True
    return res


def erkenne_eg(text: str) -> bool:
    return bool(re.search(r"erdgeschoss|\bEG\b|hochparterre|etage\s*:?\s*0\b", text, re.I))


# -------------------------------------------------------- Kleinanzeigen
def ka_list_url(page: int) -> str:
    seite = f"seite:{page}/" if page > 1 else ""
    # c203 = Mietwohnungen, l1089 = 44269 Dortmund-Schüren, r10 = 10 km
    return (
        f"https://www.kleinanzeigen.de/s-wohnung-mieten/{S['plz']}/{seite}"
        f"preis::{S['max_gesamt_warm_eur']}/c203l1089r{S['radius_km']}"
        f"+wohnung_mieten.qm_d:{S['min_flaeche_m2']}%2C+wohnung_mieten.zimmer_d:{S['min_zimmer']}%2C"
    )


def scrape_kleinanzeigen(db: dict, budget: list[int]) -> list[dict]:
    out = []
    for page in range(1, CFG["scraper"]["max_seiten_pro_quelle"] + 1):
        html = fetch(ka_list_url(page))
        soup = BeautifulSoup(html, "html.parser")
        arts = soup.select("article[data-adid]")
        if not arts:
            break
        for a in arts:
            adid = a["data-adid"]
            href = urljoin("https://www.kleinanzeigen.de", a.get("data-href", ""))
            lines = [x.strip() for x in a.get_text("\n").split("\n") if x.strip()]
            text = " ".join(lines)
            title_el = a.select_one("h2, h3") or a.select_one("a[href*='/s-anzeige/']")
            title = (title_el.get_text(" ", strip=True) if title_el else "") or next(
                (l for l in lines if len(l) > 25), "")
            ort = next((l for l in lines if re.match(r"^\d{5}\s", l)), "")
            dist = next((l.strip("()") for l in lines if re.search(r"\(.*km\)", l)), "")
            m2 = re.search(r"([\d.,]+)\s*m²\s*·", text)
            zi = re.search(r"·\s*([\d,]+)\s*Zi", text)
            preise = [num(l) for l in lines if re.fullmatch(r"(VB\s*)?[\d.]+\s*€(\s*VB)?", l)]
            img = a.select_one("img")
            out.append({
                "id": f"ka:{adid}",
                "quelle": "Kleinanzeigen",
                "url": href,
                "titel": title,
                "ort": ort,
                "entfernung": dist,
                "flaeche": num(m2.group(1)) if m2 else None,
                "zimmer": num(zi.group(1)) if zi else None,
                "kalt": preise[0] if preise else None,
                "bild": img.get("src") if img else None,
                "anbieter": lines[-1] if lines and "€" not in lines[-1] and len(lines[-1]) < 60 else "",
                "aussen": erkenne_aussen(title),
                "eg": erkenne_eg(title),
                "_detail": True,
            })
        if not soup.select_one('a[aria-label="Nächste"]'):
            break
        pause()

    # Detailseiten nur für neue oder unvollständige Anzeigen
    for item in out:
        old = db.get(item["id"])
        if old and old.get("detail_geladen"):
            for k in ("nebenkosten", "heizkosten", "warm_anzeige", "etage", "kennwert",
                      "klasse", "heizung", "aussen", "eg", "beschreibung", "verfuegbar"):
                if k in old:
                    item[k] = old[k]
            item["detail_geladen"] = True
            continue
        if budget[0] <= 0:
            continue
        budget[0] -= 1
        pause()
        try:
            d = BeautifulSoup(fetch(item["url"]), "html.parser")
        except Blocked:
            raise
        except Exception as e:  # einzelne Detailseite kaputt -> weiter
            print("  Detail-Fehler", item["url"], e, file=sys.stderr)
            continue
        details = {}
        for li in d.select("#viewad-details li, .addetailslist--detail"):
            txt = li.get_text(" ", strip=True)
            val_el = li.select_one(".addetailslist--detail--value")
            if val_el:
                val = val_el.get_text(" ", strip=True)
                lab = txt.replace(val, "").strip()
            else:
                parts = txt.split(" ", 1)
                lab, val = (parts + [""])[:2]
            details[lab.lower()] = val
        feats = [x.get_text(" ", strip=True) for x in d.select("#viewad-configuration li, .checktag")]
        desc_el = d.select_one("#viewad-description-text")
        desc = desc_el.get_text(" ", strip=True) if desc_el else ""
        blob = " ".join([item["titel"], desc, " ".join(feats), " ".join(f"{k} {v}" for k, v in details.items())])

        def dget(*keys):
            for k in keys:
                for dk, v in details.items():
                    if dk.startswith(k):
                        return v
            return None

        item["nebenkosten"] = num(dget("nebenkosten"))
        item["heizkosten"] = num(dget("heizkosten"))
        item["warm_anzeige"] = num(dget("warmmiete"))
        item["etage"] = dget("etage")
        item["verfuegbar"] = dget("verfügbar")
        item["kennwert"], item["klasse"] = erkenne_kennwert(blob)
        item["heizung"] = erkenne_heizung(blob)
        aussen = erkenne_aussen(" ".join(feats) + " " + item["titel"] + " " + desc)
        item["aussen"] = aussen
        item["eg"] = erkenne_eg(blob) or (item["etage"] in ("0", "EG"))
        item["beschreibung"] = desc[:400]
        item["detail_geladen"] = True
    return out


# ---------------------------------------------------------- ImmoScout24
def is24_url(page: int) -> str:
    base = (
        "https://www.immobilienscout24.de/Suche/radius/wohnung-mieten?"
        f"centerofsearchaddress=Dortmund;{S['plz']};;;;&geocoordinates=51.4778;7.5236;{S['radius_km']}.0"
        f"&price=-{S['max_gesamt_warm_eur']}.0&livingspace={S['min_flaeche_m2']}.0-"
        f"&numberofrooms={S['min_zimmer']}.0-&sorting=2"
    )
    return base + (f"&pagenumber={page}" if page > 1 else "")


def scrape_immoscout(db: dict, budget: list[int]) -> list[dict]:
    out = []
    pages = 1
    page = 1
    while page <= min(pages, CFG["scraper"]["max_seiten_pro_quelle"]):
        html = fetch(is24_url(page))
        i = html.find("resultListModel:")
        if i < 0:
            raise Blocked("Ergebnisdaten nicht gefunden (vermutlich Bot-Schutz)")
        model, _ = json.JSONDecoder().raw_decode(html[i + len("resultListModel:"):].lstrip())
        rl = model["searchResponseModel"]["resultlist.resultlist"]
        pages = int(rl["paging"].get("numberOfPages", 1))
        entries = []
        for block in rl.get("resultlistEntries", []):
            e = block.get("resultlistEntry", [])
            entries += e if isinstance(e, list) else [e]
        for e in entries:
            re_ = e.get("resultlist.realEstate", {})
            attrs = {}
            for ab in e.get("attributes", []) or []:
                for a in ab.get("attribute", []):
                    attrs[a.get("key")] = a.get("value")
            rid = str(e.get("realEstateId") or re_.get("@id"))
            title = re_.get("title", "")
            pic = None
            tp = re_.get("titlePicture") or {}
            try:
                pic = tp["urls"][0]["url"]["@href"].replace("%WIDTH%", "400").replace("%HEIGHT%", "300")
            except Exception:
                try:
                    pic = re_["galleryAttachments"]["attachment"][0]["urls"][0]["url"]["@href"].replace(
                        "%WIDTH%", "400").replace("%HEIGHT%", "300")
                except Exception:
                    pass
            kl = re_.get("energyEfficiencyClass")
            out.append({
                "id": f"is24:{rid}",
                "quelle": "ImmoScout24",
                "url": f"https://www.immobilienscout24.de/expose/{rid}",
                "titel": title,
                "ort": (re_.get("address", {}).get("description", {}) or {}).get("text", ""),
                "entfernung": f"{float(e['distance']):.1f} km".replace(".", ",") if e.get("distance") else "",
                "flaeche": num(attrs.get("livingSpace")),
                "zimmer": num(attrs.get("rooms")),
                "kalt": num(attrs.get("baseRent")),
                "bild": pic,
                "anbieter": "Privat" if re_.get("privateOffer") == "true" else "Anbieter/Makler",
                "klasse": kl.replace("_PLUS", "+") if kl else None,
                "aussen": erkenne_aussen(title),
                "eg": erkenne_eg(title),
                "heizung": erkenne_heizung(title),
                "hinweis": "Nur für Plus-Mitglieder sichtbar" if (re_.get("paywallListing") or {}).get("active") == "true" else "",
            })
        page += 1
        if page <= pages:
            pause()
    return out


# ------------------------------------------------------------- Immowelt
def iw_url(page: int) -> str:
    return (
        f"https://www.immowelt.de/suche/{S['plz']}/wohnungen/mieten?r={S['radius_km']}"
        f"&ami={S['min_flaeche_m2']}&rmi={S['min_zimmer']}&pma={S['max_gesamt_warm_eur']}&order=DateDesc"
        + (f"&cp={page}" if page > 1 else "")
    )


def scrape_immowelt(db: dict, budget: list[int]) -> list[dict]:
    out, seen = [], set()
    for page in range(1, 4):
        soup = BeautifulSoup(fetch(iw_url(page)), "html.parser")
        links = soup.select("a[href*='/expose/']")
        neu = 0
        for a in links:
            href = urljoin("https://www.immowelt.de", a["href"].split("?")[0])
            eid = href.rstrip("/").split("/")[-1]
            if eid in seen:
                continue
            card = a
            for _ in range(8):
                if card.parent is None:
                    break
                card = card.parent
                t = card.get_text("\n", strip=True)
                if "€" in t and "m²" in t:
                    break
            lines = [l for l in card.get_text("\n", strip=True).split("\n") if l]
            text = " ".join(lines)
            seen.add(eid)
            neu += 1
            preis = next((num(l) for l in lines if re.fullmatch(r"[\d.]+(,\d+)?\s*€", l)), None)
            m2 = re.search(r"([\d.,]+)\s*m²", text)
            zi = re.search(r"([\d,]+)\s*Zi", text)
            title = max(lines, key=len) if lines else ""
            img = card.select_one("img")
            out.append({
                "id": f"iw:{eid}",
                "quelle": "Immowelt",
                "url": href,
                "titel": title,
                "ort": next((l for l in lines if "Dortmund" in l or re.match(r"^\d{5}", l)), ""),
                "entfernung": "",
                "flaeche": num(m2.group(1)) if m2 else None,
                "zimmer": num(zi.group(1)) if zi else None,
                "kalt": preis,
                "bild": img.get("src") if img else None,
                "anbieter": lines[0] if lines and "€" not in lines[0] else "",
                "aussen": erkenne_aussen(text),
                "eg": erkenne_eg(text),
                "heizung": erkenne_heizung(text),
            })
        if not neu:
            break
        pause()
    return out


# ------------------------------------------------------ Kostenrechnung
def kosten(item: dict) -> dict:
    p = CFG["energiepreise_ct_kwh"]
    an = CFG["annahmen"]
    fl = item.get("flaeche") or 0
    notes = []

    kennwert = item.get("kennwert")
    if not kennwert and item.get("klasse") in an["kennwert_je_klasse"]:
        kennwert = an["kennwert_je_klasse"][item["klasse"]]
        notes.append(f"Energiekennwert aus Klasse {item['klasse']} geschätzt")
    if not kennwert:
        kennwert = an["kennwert_unbekannt_kwh_m2a"]
        notes.append("Energiekennwert unbekannt – Annahme %d kWh/m²a" % kennwert)
    heizung = item.get("heizung") or "unbekannt"
    if heizung == "unbekannt":
        notes.append("Energieträger unbekannt – Gaspreis angenommen")
    preis = p.get(heizung, p["unbekannt"])
    energie = round(kennwert * fl * preis / 100 / 12) if fl else None

    nk = item.get("nebenkosten")
    if nk is None and item.get("warm_anzeige") and item.get("kalt"):
        nk = item["warm_anzeige"] - item["kalt"] - (item.get("heizkosten") or 0)
        if not item.get("heizkosten"):
            nk = None  # Warmmiete enthält Heizung in unbekannter Höhe
    if nk is None or nk <= 0:
        nk = round(an["kalte_betriebskosten_eur_m2"] * fl) if fl else None
        notes.append("Betriebskosten geschätzt (%.2f €/m²)" % an["kalte_betriebskosten_eur_m2"])

    kalt = item.get("kalt")
    gesamt = round(kalt + nk + energie) if None not in (kalt, nk, energie) else None
    warm_anz = item.get("warm_anzeige")
    if warm_anz is None and kalt and item.get("nebenkosten") is not None:
        warm_anz = kalt + item["nebenkosten"] + (item.get("heizkosten") or 0)
    return {
        "kalt": kalt,
        "betriebskosten": nk,
        "energie_monat": energie,
        "energie_kwh_m2a": kennwert,
        "energietraeger": heizung,
        "energiepreis_ct": preis,
        "warm_laut_anzeige": warm_anz,
        "heizkosten_laut_anzeige": item.get("heizkosten"),
        "gesamt_warm_berechnet": gesamt,
        "annahmen": notes,
    }


def passt(item: dict) -> bool:
    if AUSSCHLUSS.search(item.get("titel") or ""):
        return False
    if item.get("zimmer") is not None and item["zimmer"] < S["min_zimmer"]:
        return False
    if item.get("flaeche") is not None and item["flaeche"] < S["min_flaeche_m2"]:
        return False
    if item.get("kalt") is not None and item["kalt"] < 300:
        return False
    g = item.get("kosten", {}).get("gesamt_warm_berechnet")
    # großzügig speichern (Schätzungen!), die Seite filtert standardmäßig auf das Budget
    if g is not None and g > S["max_gesamt_warm_eur"] + 250:
        return False
    return True


# ------------------------------------------------------------------ Main
QUELLEN = [
    ("Kleinanzeigen", scrape_kleinanzeigen, lambda: ka_list_url(1)),
    ("ImmoScout24", scrape_immoscout, lambda: is24_url(1)),
    ("Immowelt", scrape_immowelt, lambda: iw_url(1)),
]


def main():
    db_raw = json.loads(DB_PATH.read_text(encoding="utf-8")) if DB_PATH.exists() else {}
    db: dict = {x["id"]: x for x in db_raw.get("anzeigen", [])}
    status = []
    budget = [CFG["scraper"]["max_detailseiten_pro_lauf"]]
    gesehen = set()

    for name, fn, link in QUELLEN:
        t0 = time.time()
        st = {"name": name, "suchlink": link(), "status": "ok", "anzahl": 0, "meldung": ""}
        try:
            items = fn(db, budget)
            for it in items:
                it.pop("_detail", None)
                it["kosten"] = kosten(it)
                if not passt(it):
                    continue
                old = db.get(it["id"])
                it["firstSeen"] = old["firstSeen"] if old else NOW
                it["lastSeen"] = NOW
                it["aktiv"] = True
                if old and old.get("kalt") and it.get("kalt") and old["kalt"] != it["kalt"]:
                    it["preisAenderung"] = {"vorher": old["kalt"], "am": NOW}
                elif old and old.get("preisAenderung"):
                    it["preisAenderung"] = old["preisAenderung"]
                db[it["id"]] = {**(old or {}), **it}
                gesehen.add(it["id"])
                st["anzahl"] += 1
        except Blocked as e:
            st["status"] = "blockiert"
            st["meldung"] = f"Portal hat den automatischen Abruf abgelehnt ({e}). Bitte Suchlink manuell öffnen."
        except Exception as e:  # noqa: BLE001
            st["status"] = "fehler"
            st["meldung"] = f"{type(e).__name__}: {e}"[:300]
        st["dauer_s"] = round(time.time() - t0, 1)
        status.append(st)
        print(f"{name}: {st['status']} – {st['anzahl']} Treffer {st['meldung']}")

    # Was in einer erfolgreich abgefragten Quelle nicht mehr auftaucht, ist offline
    ok_quellen = {s["name"] for s in status if s["status"] == "ok"}
    for k, v in db.items():
        if k not in gesehen and v.get("quelle") in ok_quellen and v.get("aktiv"):
            v["aktiv"] = False
            v["offlineSeit"] = NOW

    # Alte Offline-Einträge nach 30 Tagen entfernen
    def alt(v):
        try:
            return (datetime.now(timezone.utc) - datetime.fromisoformat(v.get("offlineSeit"))).days > 30
        except Exception:
            return False
    anzeigen = sorted((v for v in db.values() if not (not v.get("aktiv") and alt(v))),
                      key=lambda x: x.get("firstSeen", ""), reverse=True)

    result = {
        "aktualisiert": NOW,
        "suche": S,
        "energiepreise": CFG["energiepreise_ct_kwh"],
        "annahmen": CFG["annahmen"],
        "quellen": status,
        "anzeigen": anzeigen,
    }
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    txt = json.dumps(result, ensure_ascii=False, indent=1)
    DB_PATH.write_text(txt, encoding="utf-8")
    OUT_PATH.write_text(txt, encoding="utf-8")
    print(f"{sum(1 for a in anzeigen if a.get('aktiv'))} aktive Anzeigen gespeichert.")


if __name__ == "__main__":
    main()
