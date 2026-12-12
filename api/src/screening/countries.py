"""
Country codes and names for comparing a counterparty's country with the
countries on a list entry (ADR 0008).

ISO 3166-1 alpha-2/alpha-3 codes and English names were generated from the
Debian iso-codes data (iso_3166-1.json); ISO 3166 codes and names are public
reference data. Romanian names and the extra English variants were added by
hand. An input this table does not recognise resolves to None, which evidence
treats as "cannot compare" — never as a mismatch.
"""

import re
import unicodedata
from dataclasses import dataclass, field
from functools import cache

from rapidfuzz import process
from rapidfuzz.distance import OSA

from src.screening.demonyms import AMBIGUOUS_DEMONYMS, DEMONYMS_EN, DEMONYMS_RO

# alpha-2|alpha-3|name|other names...
_ISO = """
AD|AND|Andorra|Principality of Andorra
AE|ARE|United Arab Emirates
AF|AFG|Afghanistan|Islamic Republic of Afghanistan
AG|ATG|Antigua and Barbuda
AI|AIA|Anguilla
AL|ALB|Albania|Republic of Albania
AM|ARM|Armenia|Republic of Armenia
AO|AGO|Angola|Republic of Angola
AQ|ATA|Antarctica
AR|ARG|Argentina|Argentine Republic
AS|ASM|American Samoa
AT|AUT|Austria|Republic of Austria
AU|AUS|Australia
AW|ABW|Aruba
AX|ALA|Åland Islands
AZ|AZE|Azerbaijan|Republic of Azerbaijan
BA|BIH|Bosnia and Herzegovina|Republic of Bosnia and Herzegovina
BB|BRB|Barbados
BD|BGD|Bangladesh|People's Republic of Bangladesh
BE|BEL|Belgium|Kingdom of Belgium
BF|BFA|Burkina Faso
BG|BGR|Bulgaria|Republic of Bulgaria
BH|BHR|Bahrain|Kingdom of Bahrain
BI|BDI|Burundi|Republic of Burundi
BJ|BEN|Benin|Republic of Benin
BL|BLM|Saint Barthélemy
BM|BMU|Bermuda
BN|BRN|Brunei Darussalam
BO|BOL|Bolivia, Plurinational State of|Plurinational State of Bolivia|Bolivia
BQ|BES|Bonaire, Sint Eustatius and Saba
BR|BRA|Brazil|Federative Republic of Brazil
BS|BHS|Bahamas|Commonwealth of the Bahamas
BT|BTN|Bhutan|Kingdom of Bhutan
BV|BVT|Bouvet Island
BW|BWA|Botswana|Republic of Botswana
BY|BLR|Belarus|Republic of Belarus
BZ|BLZ|Belize
CA|CAN|Canada
CC|CCK|Cocos (Keeling) Islands
CD|COD|Congo, The Democratic Republic of the
CF|CAF|Central African Republic
CG|COG|Congo|Republic of the Congo
CH|CHE|Switzerland|Swiss Confederation
CI|CIV|Côte d'Ivoire|Republic of Côte d'Ivoire
CK|COK|Cook Islands
CL|CHL|Chile|Republic of Chile
CM|CMR|Cameroon|Republic of Cameroon
CN|CHN|China|People's Republic of China
CO|COL|Colombia|Republic of Colombia
CR|CRI|Costa Rica|Republic of Costa Rica
CU|CUB|Cuba|Republic of Cuba
CV|CPV|Cabo Verde|Republic of Cabo Verde
CW|CUW|Curaçao
CX|CXR|Christmas Island
CY|CYP|Cyprus|Republic of Cyprus
CZ|CZE|Czechia|Czech Republic
DE|DEU|Germany|Federal Republic of Germany
DJ|DJI|Djibouti|Republic of Djibouti
DK|DNK|Denmark|Kingdom of Denmark
DM|DMA|Dominica|Commonwealth of Dominica
DO|DOM|Dominican Republic
DZ|DZA|Algeria|People's Democratic Republic of Algeria
EC|ECU|Ecuador|Republic of Ecuador
EE|EST|Estonia|Republic of Estonia
EG|EGY|Egypt|Arab Republic of Egypt
EH|ESH|Western Sahara
ER|ERI|Eritrea|State of Eritrea
ES|ESP|Spain|Kingdom of Spain
ET|ETH|Ethiopia|Federal Democratic Republic of Ethiopia
FI|FIN|Finland|Republic of Finland
FJ|FJI|Fiji|Republic of Fiji
FK|FLK|Falkland Islands (Malvinas)
FM|FSM|Micronesia, Federated States of|Federated States of Micronesia
FO|FRO|Faroe Islands
FR|FRA|France|French Republic
GA|GAB|Gabon|Gabonese Republic
GB|GBR|United Kingdom|United Kingdom of Great Britain and Northern Ireland
GD|GRD|Grenada
GE|GEO|Georgia
GF|GUF|French Guiana
GG|GGY|Guernsey
GH|GHA|Ghana|Republic of Ghana
GI|GIB|Gibraltar
GL|GRL|Greenland
GM|GMB|Gambia|Republic of the Gambia
GN|GIN|Guinea|Republic of Guinea
GP|GLP|Guadeloupe
GQ|GNQ|Equatorial Guinea|Republic of Equatorial Guinea
GR|GRC|Greece|Hellenic Republic
GS|SGS|South Georgia and the South Sandwich Islands
GT|GTM|Guatemala|Republic of Guatemala
GU|GUM|Guam
GW|GNB|Guinea-Bissau|Republic of Guinea-Bissau
GY|GUY|Guyana|Republic of Guyana
HK|HKG|Hong Kong|Hong Kong Special Administrative Region of China
HM|HMD|Heard Island and McDonald Islands
HN|HND|Honduras|Republic of Honduras
HR|HRV|Croatia|Republic of Croatia
HT|HTI|Haiti|Republic of Haiti
HU|HUN|Hungary
ID|IDN|Indonesia|Republic of Indonesia
IE|IRL|Ireland
IL|ISR|Israel|State of Israel
IM|IMN|Isle of Man
IN|IND|India|Republic of India
IO|IOT|British Indian Ocean Territory
IQ|IRQ|Iraq|Republic of Iraq
IR|IRN|Iran, Islamic Republic of|Islamic Republic of Iran|Iran
IS|ISL|Iceland|Republic of Iceland
IT|ITA|Italy|Italian Republic
JE|JEY|Jersey
JM|JAM|Jamaica
JO|JOR|Jordan|Hashemite Kingdom of Jordan
JP|JPN|Japan
KE|KEN|Kenya|Republic of Kenya
KG|KGZ|Kyrgyzstan|Kyrgyz Republic
KH|KHM|Cambodia|Kingdom of Cambodia
KI|KIR|Kiribati|Republic of Kiribati
KM|COM|Comoros|Union of the Comoros
KN|KNA|Saint Kitts and Nevis
KP|PRK|Korea, Democratic People's Republic of|Democratic People's Republic of Korea
KR|KOR|Korea, Republic of|South Korea
KW|KWT|Kuwait|State of Kuwait
KY|CYM|Cayman Islands
KZ|KAZ|Kazakhstan|Republic of Kazakhstan
LA|LAO|Lao People's Democratic Republic|Laos
LB|LBN|Lebanon|Lebanese Republic
LC|LCA|Saint Lucia
LI|LIE|Liechtenstein|Principality of Liechtenstein
LK|LKA|Sri Lanka|Democratic Socialist Republic of Sri Lanka
LR|LBR|Liberia|Republic of Liberia
LS|LSO|Lesotho|Kingdom of Lesotho
LT|LTU|Lithuania|Republic of Lithuania
LU|LUX|Luxembourg|Grand Duchy of Luxembourg
LV|LVA|Latvia|Republic of Latvia
LY|LBY|Libya
MA|MAR|Morocco|Kingdom of Morocco
MC|MCO|Monaco|Principality of Monaco
MD|MDA|Moldova, Republic of|Republic of Moldova|Moldova
ME|MNE|Montenegro
MF|MAF|Saint Martin (French part)
MG|MDG|Madagascar|Republic of Madagascar
MH|MHL|Marshall Islands|Republic of the Marshall Islands
MK|MKD|North Macedonia|Republic of North Macedonia
ML|MLI|Mali|Republic of Mali
MM|MMR|Myanmar|Republic of Myanmar
MN|MNG|Mongolia
MO|MAC|Macao|Macao Special Administrative Region of China
MP|MNP|Northern Mariana Islands|Commonwealth of the Northern Mariana Islands
MQ|MTQ|Martinique
MR|MRT|Mauritania|Islamic Republic of Mauritania
MS|MSR|Montserrat
MT|MLT|Malta|Republic of Malta
MU|MUS|Mauritius|Republic of Mauritius
MV|MDV|Maldives|Republic of Maldives
MW|MWI|Malawi|Republic of Malawi
MX|MEX|Mexico|United Mexican States
MY|MYS|Malaysia
MZ|MOZ|Mozambique|Republic of Mozambique
NA|NAM|Namibia|Republic of Namibia
NC|NCL|New Caledonia
NE|NER|Niger|Republic of the Niger
NF|NFK|Norfolk Island
NG|NGA|Nigeria|Federal Republic of Nigeria
NI|NIC|Nicaragua|Republic of Nicaragua
NL|NLD|Netherlands|Kingdom of the Netherlands
NO|NOR|Norway|Kingdom of Norway
NP|NPL|Nepal|Federal Democratic Republic of Nepal
NR|NRU|Nauru|Republic of Nauru
NU|NIU|Niue
NZ|NZL|New Zealand
OM|OMN|Oman|Sultanate of Oman
PA|PAN|Panama|Republic of Panama
PE|PER|Peru|Republic of Peru
PF|PYF|French Polynesia
PG|PNG|Papua New Guinea|Independent State of Papua New Guinea
PH|PHL|Philippines|Republic of the Philippines
PK|PAK|Pakistan|Islamic Republic of Pakistan
PL|POL|Poland|Republic of Poland
PM|SPM|Saint Pierre and Miquelon
PN|PCN|Pitcairn
PR|PRI|Puerto Rico
PS|PSE|Palestine, State of|State of Palestine
PT|PRT|Portugal|Portuguese Republic
PW|PLW|Palau|Republic of Palau
PY|PRY|Paraguay|Republic of Paraguay
QA|QAT|Qatar|State of Qatar
RE|REU|Réunion
RO|ROU|Romania
RS|SRB|Serbia|Republic of Serbia
RU|RUS|Russian Federation
RW|RWA|Rwanda|Rwandese Republic
SA|SAU|Saudi Arabia|Kingdom of Saudi Arabia
SB|SLB|Solomon Islands
SC|SYC|Seychelles|Republic of Seychelles
SD|SDN|Sudan|Republic of the Sudan
SE|SWE|Sweden|Kingdom of Sweden
SG|SGP|Singapore|Republic of Singapore
SH|SHN|Saint Helena, Ascension and Tristan da Cunha
SI|SVN|Slovenia|Republic of Slovenia
SJ|SJM|Svalbard and Jan Mayen
SK|SVK|Slovakia|Slovak Republic
SL|SLE|Sierra Leone|Republic of Sierra Leone
SM|SMR|San Marino|Republic of San Marino
SN|SEN|Senegal|Republic of Senegal
SO|SOM|Somalia|Federal Republic of Somalia
SR|SUR|Suriname|Republic of Suriname
SS|SSD|South Sudan|Republic of South Sudan
ST|STP|Sao Tome and Principe|Democratic Republic of Sao Tome and Principe
SV|SLV|El Salvador|Republic of El Salvador
SX|SXM|Sint Maarten (Dutch part)
SY|SYR|Syrian Arab Republic|Syria
SZ|SWZ|Eswatini|Kingdom of Eswatini
TC|TCA|Turks and Caicos Islands
TD|TCD|Chad|Republic of Chad
TF|ATF|French Southern Territories
TG|TGO|Togo|Togolese Republic
TH|THA|Thailand|Kingdom of Thailand
TJ|TJK|Tajikistan|Republic of Tajikistan
TK|TKL|Tokelau
TL|TLS|Timor-Leste|Democratic Republic of Timor-Leste
TM|TKM|Turkmenistan
TN|TUN|Tunisia|Republic of Tunisia
TO|TON|Tonga|Kingdom of Tonga
TR|TUR|Türkiye|Republic of Türkiye
TT|TTO|Trinidad and Tobago|Republic of Trinidad and Tobago
TV|TUV|Tuvalu
TW|TWN|Taiwan, Province of China|Taiwan
TZ|TZA|Tanzania, United Republic of|United Republic of Tanzania|Tanzania
UA|UKR|Ukraine
UG|UGA|Uganda|Republic of Uganda
UM|UMI|United States Minor Outlying Islands
US|USA|United States|United States of America
UY|URY|Uruguay|Eastern Republic of Uruguay
UZ|UZB|Uzbekistan|Republic of Uzbekistan
VA|VAT|Holy See (Vatican City State)
VC|VCT|Saint Vincent and the Grenadines
VE|VEN|Venezuela, Bolivarian Republic of|Bolivarian Republic of Venezuela|Venezuela
VG|VGB|Virgin Islands, British|British Virgin Islands
VI|VIR|Virgin Islands, U.S.|Virgin Islands of the United States
VN|VNM|Viet Nam|Socialist Republic of Viet Nam|Vietnam
VU|VUT|Vanuatu|Republic of Vanuatu
WF|WLF|Wallis and Futuna
WS|WSM|Samoa|Independent State of Samoa
YE|YEM|Yemen|Republic of Yemen
YT|MYT|Mayotte
ZA|ZAF|South Africa|Republic of South Africa
ZM|ZMB|Zambia|Republic of Zambia
ZW|ZWE|Zimbabwe|Republic of Zimbabwe
XK|XKX|Kosovo
"""

# Names used by the UN list, in client files or in English everyday use
_EXTRA_EN: dict[str, tuple[str, ...]] = {
    "CD": ("Democratic Republic of the Congo",),
    "HK": ("China, Hong Kong Special Administrative Region",),
    "MO": ("China, Macao Special Administrative Region",),
    "RU": ("Russia",),
    "KP": ("North Korea",),
    "KR": ("South Korea",),
    "GB": (
        "UK",
        "Great Britain",
        "England",
    ),
    "US": (
        "USA",
        "United States of America",
    ),
    "SY": ("Syria",),
    "TR": ("Turkey",),
    "CZ": ("Czech Republic",),
    "MK": ("Macedonia",),
    "LA": ("Laos",),
    "VN": ("Vietnam",),
}

# Romanian names (diacritics optional on input)
_RO: dict[str, tuple[str, ...]] = {
    "RO": ("România",),
    "MD": ("Republica Moldova",),
    "UA": ("Ucraina",),
    "RU": (
        "Rusia",
        "Federația Rusă",
    ),
    "BY": ("Bielorusia",),
    "HU": ("Ungaria",),
    "BG": ("Bulgaria",),
    "RS": ("Serbia",),
    "DE": ("Germania",),
    "FR": ("Franța",),
    "IT": ("Italia",),
    "ES": ("Spania",),
    "PT": ("Portugalia",),
    "GB": (
        "Regatul Unit",
        "Marea Britanie",
        "Anglia",
    ),
    "IE": ("Irlanda",),
    "NL": (
        "Țările de Jos",
        "Olanda",
    ),
    "BE": ("Belgia",),
    "LU": ("Luxemburg",),
    "AT": ("Austria",),
    "CH": ("Elveția",),
    "PL": ("Polonia",),
    "CZ": (
        "Cehia",
        "Republica Cehă",
    ),
    "SK": ("Slovacia",),
    "SI": ("Slovenia",),
    "HR": ("Croația",),
    "GR": ("Grecia",),
    "CY": ("Cipru",),
    "MT": ("Malta",),
    "DK": ("Danemarca",),
    "SE": ("Suedia",),
    "FI": ("Finlanda",),
    "NO": ("Norvegia",),
    "IS": ("Islanda",),
    "EE": ("Estonia",),
    "LV": ("Letonia",),
    "LT": ("Lituania",),
    "TR": ("Turcia",),
    "US": (
        "Statele Unite",
        "Statele Unite ale Americii",
        "SUA",
    ),
    "CA": ("Canada",),
    "CN": ("China",),
    "JP": ("Japonia",),
    "KR": ("Coreea de Sud",),
    "KP": ("Coreea de Nord",),
    "IR": ("Iran",),
    "IQ": ("Irak",),
    "SY": ("Siria",),
    "AF": ("Afganistan",),
    "PK": ("Pakistan",),
    "IN": ("India",),
    "IL": ("Israel",),
    "PS": ("Palestina",),
    "LB": ("Liban",),
    "JO": ("Iordania",),
    "SA": ("Arabia Saudită",),
    "AE": ("Emiratele Arabe Unite",),
    "QA": ("Qatar",),
    "KW": ("Kuweit",),
    "YE": ("Yemen",),
    "EG": ("Egipt",),
    "LY": ("Libia",),
    "TN": ("Tunisia",),
    "DZ": ("Algeria",),
    "MA": ("Maroc",),
    "SD": ("Sudan",),
    "SS": ("Sudanul de Sud",),
    "SO": ("Somalia",),
    "ML": ("Mali",),
    "CF": ("Republica Centrafricană",),
    "CD": ("Republica Democrată Congo",),
    "CG": ("Republica Congo",),
    "VE": ("Venezuela",),
    "CU": ("Cuba",),
    "NI": ("Nicaragua",),
    "MM": (
        "Myanmar",
        "Birmania",
    ),
    "AM": ("Armenia",),
    "AZ": ("Azerbaidjan",),
    "GE": ("Georgia",),
    "KZ": ("Kazahstan",),
    "UZ": ("Uzbekistan",),
    "TM": ("Turkmenistan",),
    "KG": ("Kârgâzstan",),
    "TJ": ("Tadjikistan",),
    "MK": ("Macedonia de Nord",),
    "AL": ("Albania",),
    "BA": ("Bosnia și Herțegovina",),
    "ME": ("Muntenegru",),
    "BR": ("Brazilia",),
    "MX": ("Mexic",),
    "AR": ("Argentina",),
    "AU": ("Australia",),
    "ZA": ("Africa de Sud",),
}

_STOPWORDS = frozenset({"the", "of", "and", "si"})


def _key(name: str) -> frozenset[str]:
    """Order-insensitive key, so 'Iran, Islamic Republic of' equals
    'Iran (Islamic Republic of)'."""
    decomposed = unicodedata.normalize("NFKD", name.lower())
    folded = "".join(c for c in decomposed if not unicodedata.combining(c))
    tokens = re.sub(r"[^a-z0-9]+", " ", folded).split()
    return frozenset(t for t in tokens if t not in _STOPWORDS)


@cache
def _tables() -> tuple[dict[str, str], dict[str, str], dict[frozenset[str], str]]:
    alpha2: dict[str, str] = {}
    alpha3: dict[str, str] = {}
    names: dict[frozenset[str], str] = {}
    for line in _ISO.strip().splitlines():
        code, code3, *english = line.split("|")
        alpha2[code] = code
        alpha3[code3] = code
        for name in english:
            names.setdefault(_key(name), code)
    for extra in (_EXTRA_EN, _RO, DEMONYMS_EN, DEMONYMS_RO):
        for code, variants in extra.items():
            for name in variants:
                names.setdefault(_key(name), code)
    return alpha2, alpha3, names


def country_code(value: str | None) -> str | None:
    """ISO alpha-2 code for a code or name in English or Romanian, else None."""
    if not value or not value.strip():
        return None
    text = value.strip()
    alpha2, alpha3, names = _tables()
    if len(text) == 2 and text.upper() in alpha2:
        return text.upper()
    if len(text) == 3 and text.upper() in alpha3:
        return alpha3[text.upper()]
    return names.get(_key(text))


def country_name(code: str) -> str:
    """English short name for display."""
    for line in _ISO.strip().splitlines():
        if line.startswith(code + "|"):
            return line.split("|")[2]
    return code


# Values that mean "no information", not an unrecognised country
_NO_DATA = frozenset(
    {"n a", "na", "n/a", "-", "--", "?", "unknown", "necunoscut", "none", "nil"}
)

# A cell may hold several nationalities: "USA/Bulgarian", "British, Irish"
_SEPARATORS = re.compile(r"\s*(?:/|;|,|&|\+|\band\b|\bsi\b|\bși\b)\s*", re.I)


@dataclass(frozen=True)
class CountryMatch:
    code: str
    text: str  # the part of the cell it was read from
    approximate: bool = False  # read through a spelling tolerance

    def __str__(self) -> str:
        return (
            f"{self.code} (from {self.text!r}, approx.)"
            if self.approximate
            else self.code
        )


@dataclass(frozen=True)
class CountryReading:
    """What a country or nationality cell says, for evidence and the report."""

    matches: tuple[CountryMatch, ...] = ()
    unrecognised: tuple[str, ...] = field(default=())

    @property
    def codes(self) -> list[str]:
        return list(dict.fromkeys(m.code for m in self.matches))

    @property
    def empty(self) -> bool:
        return not self.matches and not self.unrecognised


@cache
def _fuzzy_candidates() -> tuple[list[str], list[str]]:
    _, _, names = _tables()
    keys = [" ".join(sorted(k)) for k in names]
    return keys, list(names.values())


def _approximate_code(text: str) -> str | None:
    """A misspelt name or demonym ("Amercian", "Hyngarian"), only when one
    country is clearly closest. OSA distance counts a swap of two letters as
    one edit, which is the commonest typing error."""
    joined = " ".join(sorted(_key(text)))
    if len(joined) < 5 or joined in AMBIGUOUS_DEMONYMS:
        return None
    max_distance = 1 if len(joined) <= 10 else 2
    keys, codes = _fuzzy_candidates()
    found = process.extract(
        joined, keys, scorer=OSA.distance, score_cutoff=max_distance, limit=None
    )
    # a typo rarely changes the first letter; requiring it keeps "Congolese"
    # from being read as a misspelt "Togolese"
    found = [f for f in found if keys[f[2]][:1] == joined[:1]]
    if not found:
        return None
    best = min(distance for _, distance, _ in found)
    nearest = {codes[index] for _, distance, index in found if distance == best}
    return nearest.pop() if len(nearest) == 1 else None


def _one(text: str) -> CountryMatch | None:
    code = country_code(text)
    if code is not None:
        return CountryMatch(code, text)
    approx = _approximate_code(text)
    return CountryMatch(approx, text, approximate=True) if approx else None


def read_countries(value: str | None) -> CountryReading:
    """Every country a free-text cell names: codes, names and nationality
    adjectives in English or Romanian, several per cell, tolerating one typo.
    Use for client files only; list data goes through the strict country_code.
    """
    text = (value or "").strip()
    if not text or " ".join(sorted(_key(text))) in _NO_DATA or text.lower() in _NO_DATA:
        return CountryReading()
    whole = country_code(text)
    if whole is not None:  # "Bosnia and Herzegovina", "Palestine, State of"
        return CountryReading((CountryMatch(whole, text),))
    matches: list[CountryMatch] = []
    unrecognised: list[str] = []
    for part in (p for p in _SEPARATORS.split(text) if p.strip()):
        match = _one(part.strip())
        if match is None:
            unrecognised.append(part.strip())
        else:
            matches.append(match)
    return CountryReading(tuple(matches), tuple(unrecognised))
