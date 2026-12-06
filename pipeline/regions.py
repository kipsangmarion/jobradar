"""Which region labels a candidate in a given country falls under.

Used to decide whether "Remote (EMEA)" or "Remote — Africa only" includes the user.
"""
from __future__ import annotations

import re

AFRICA = set("DZ AO BJ BW BF BI CV CM CF TD KM CG CD CI DJ EG GQ ER SZ ET GA GM GH GN GW KE LS LR LY MG MW ML MR "
             "MU MA MZ NA NE NG RW ST SN SC SL SO ZA SS SD TZ TG TN UG ZM ZW".split())
EAST_AFRICA = set("KE UG TZ RW BI ET SO SS DJ ER".split())
NORTH_AFRICA = set("DZ EG LY MA TN SD".split())
EUROPE = set("AL AD AT BY BE BA BG HR CY CZ DK EE FI FR DE GR HU IS IE IT XK LV LI LT LU MT MD MC ME NL MK NO PL "
             "PT RO RU SM RS SK SI ES SE CH UA GB VA".split())
EU = set("AT BE BG HR CY CZ DK EE FI FR DE GR HU IE IT LV LT LU MT NL PL PT RO SK SI ES SE".split())
MIDDLE_EAST = set("AE BH IL IQ IR JO KW LB OM PS QA SA SY TR YE".split())
NORTH_AMERICA = set("US CA MX".split())
LATAM = set("AR BO BR CL CO CR CU DO EC SV GT HN MX NI PA PY PE PR UY VE".split())
APAC = set("AU BD BN KH CN FJ HK IN ID JP LA MY MN MM NP NZ PK PG PH SG KR LK TW TH TL VN".split())

COUNTRY_NAMES = {
    "kenya": "KE", "nigeria": "NG", "south africa": "ZA", "ghana": "GH", "rwanda": "RW", "uganda": "UG",
    "tanzania": "TZ", "ethiopia": "ET", "egypt": "EG", "morocco": "MA", "senegal": "SN",
    "united states": "US", "usa": "US", "u.s.": "US", "canada": "CA", "mexico": "MX", "brazil": "BR",
    "united kingdom": "GB", "uk": "GB", "england": "GB", "ireland": "IE", "germany": "DE", "france": "FR",
    "netherlands": "NL", "spain": "ES", "portugal": "PT", "italy": "IT", "switzerland": "CH", "sweden": "SE",
    "poland": "PL", "denmark": "DK", "norway": "NO", "finland": "FI", "belgium": "BE", "austria": "AT",
    "united arab emirates": "AE", "uae": "AE", "dubai": "AE", "saudi arabia": "SA", "qatar": "QA", "israel": "IL",
    "india": "IN", "singapore": "SG", "japan": "JP", "australia": "AU", "new zealand": "NZ", "china": "CN",
    "south korea": "KR", "korea": "KR", "philippines": "PH", "indonesia": "ID", "vietnam": "VN",
}
CITY_COUNTRY = {
    "nairobi": "KE", "mombasa": "KE", "lagos": "NG", "abuja": "NG", "cape town": "ZA", "johannesburg": "ZA",
    "accra": "GH", "kigali": "RW", "kampala": "UG", "addis ababa": "ET", "cairo": "EG",
    "london": "GB", "cambridge, uk": "GB", "dublin": "IE", "berlin": "DE", "munich": "DE", "paris": "FR",
    "amsterdam": "NL", "zurich": "CH", "zürich": "CH", "stockholm": "SE", "madrid": "ES", "barcelona": "ES",
    "lisbon": "PT", "warsaw": "PL", "toronto": "CA", "montreal": "CA", "vancouver": "CA",
    "san francisco": "US", "new york": "US", "seattle": "US", "boston": "US", "austin": "US",
    "mountain view": "US", "palo alto": "US", "los angeles": "US", "chicago": "US", "pittsburgh": "US",
    "dubai": "AE", "abu dhabi": "AE", "riyadh": "SA", "doha": "QA", "tel aviv": "IL",
    "bangalore": "IN", "bengaluru": "IN", "singapore": "SG", "tokyo": "JP", "sydney": "AU",
}


def labels_for(country: str) -> set[str]:
    """All the region labels a person living in `country` (ISO alpha-2) could satisfy."""
    c = country.upper()
    labels = {c, "WORLDWIDE", "GLOBAL", "ANYWHERE"}
    labels |= {name.upper() for name, code in COUNTRY_NAMES.items() if code == c}
    groups = [
        (AFRICA, ["AFRICA", "SUB-SAHARAN AFRICA" if c not in NORTH_AFRICA else "NORTH AFRICA", "EMEA", "MEA"]),
        (EAST_AFRICA, ["EAST AFRICA"]),
        (EUROPE, ["EUROPE", "EMEA"]),
        (EU, ["EU", "EUROPEAN UNION", "EEA"]),
        (MIDDLE_EAST, ["MIDDLE EAST", "EMEA", "MENA", "MEA"]),
        (NORTH_AFRICA, ["MENA"]),
        (NORTH_AMERICA, ["NORTH AMERICA", "AMERICAS"]),
        (LATAM, ["LATAM", "LATIN AMERICA", "AMERICAS", "SOUTH AMERICA"]),
        (APAC, ["APAC", "ASIA", "ASIA PACIFIC"]),
    ]
    for members, names in groups:
        if c in members:
            labels |= set(names)
    return labels


def region_includes(regions: list[str] | None, country: str) -> bool:
    if not regions:
        return False
    mine = labels_for(country)
    return any(r.strip().upper() in mine for r in regions)


def country_in_text(text: str) -> str | None:
    t = (text or "").lower()
    for city, code in CITY_COUNTRY.items():
        if city in t:
            return code
    for name, code in sorted(COUNTRY_NAMES.items(), key=lambda kv: -len(kv[0])):
        if len(name) <= 3:  # short names like "uk", "usa" need word boundaries

            if re.search(rf"(?<![a-z]){re.escape(name)}(?![a-z])", t):
                return code
        elif name in t:
            return code
    # Bare "US" only counts in capitals, so "join us" doesn't become the United States.
    if re.search(r"(?<![A-Za-z])US(?![A-Za-z])", text or ""):
        return "US"
    return None
