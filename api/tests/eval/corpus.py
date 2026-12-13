"""
Labelled evaluation corpus for the screening engine.

All list entries are FICTIONAL, written in the style of EU/UN entries. Each case
is (query, expected list id or None, category). A case with an expected id is a
positive: it should produce a hit on that entry. A case with None is a negative:
any hit is a false positive.

Categories reflect the variation seen in real counterparty data, with emphasis on
Romanian records (PADROM's portfolio): diacritics, surname-first order and
company legal forms (S.C. ... S.R.L.).

Add cases freely; never edit a case to make it pass. The ratchet in
test_eval.py records the current baseline.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class ListEntry:
    list_id: str
    entity_type: str
    primary_name: str
    aliases: tuple[str, ...] = ()


@dataclass(frozen=True)
class Case:
    query: str
    expected: str | None
    category: str


LIST: tuple[ListEntry, ...] = (
    ListEntry(
        "L01",
        "PERSON",
        "Abdelkarim Hassan AL-MANSOURI",
        ("Abd al-Karim Hasan al-Mansuri", "Abu Hassan"),
    ),
    ListEntry(
        "L02",
        "PERSON",
        "Sergei Nikolaevich VOLKOV",
        ("Sergey Volkov", "Сергей Николаевич ВОЛКОВ"),
    ),
    ListEntry("L03", "PERSON", "Mohammed Yusuf RAHIMI", ("Muhammad Yousuf Rahimi",)),
    ListEntry("L04", "PERSON", "Ivan Petrovich KOZLOV"),
    ListEntry("L05", "PERSON", "Stefan DRAGOMIR"),
    ListEntry("L06", "ENTITY", "Northern Star Trading LLC", ("Northern Star Trading",)),
    ListEntry("L07", "ENTITY", "Baltic Maritime Logistics Ltd"),
    ListEntry("L08", "ENTITY", "Petrocom Invest SRL", ("SC Petrocom Invest SRL",)),
    ListEntry("L09", "PERSON", "Ali REZAEI"),
    ListEntry("L10", "ENTITY", "Al-Noor Charitable Foundation", ("Al Nur Foundation",)),
    ListEntry("L11", "PERSON", "Elena Mihaela TANASE"),
    ListEntry("L12", "PERSON", "Dmitry Alexandrovich SOKOLOV"),
    ListEntry("L13", "PERSON", "Gheorghe Vasile MUNTEANU"),
    ListEntry("L14", "ENTITY", "Black Sea Shipping Company", ("BSSC",)),
    ListEntry("L15", "PERSON", "Yusuf Ahmed KHALIL", ("Youssef Ahmad Khalil",)),
)


CASES: tuple[Case, ...] = (
    # --- exact ---------------------------------------------------------------
    Case("Sergei Nikolaevich Volkov", "L02", "exact"),
    Case("Northern Star Trading LLC", "L06", "exact"),
    Case("Ivan Petrovich Kozlov", "L04", "exact"),
    Case("Gheorghe Vasile Munteanu", "L13", "exact"),
    # --- formatting (case, punctuation, spacing) --------------------------------
    Case("abdelkarim hassan al mansouri", "L01", "formatting"),
    Case("NORTHERN STAR TRADING, L.L.C.", "L06", "formatting"),
    Case("  Ivan   Petrovich  KOZLOV. ", "L04", "formatting"),
    # --- typos -------------------------------------------------------------------
    Case("Sergei Nikolaevich Volkof", "L02", "typo"),
    Case("Ivan Petrovich Kozlow", "L04", "typo"),
    Case("Baltic Maritme Logistics Ltd", "L07", "typo"),
    Case("Gheorghe Vasile Munteaun", "L13", "typo"),
    # --- transliteration ---------------------------------------------------------
    Case("Sergey Nikolayevich Volkov", "L02", "transliteration"),
    Case("Muhammad Yusuf Rahimi", "L03", "transliteration"),
    Case("Dmitri Aleksandrovich Sokolov", "L12", "transliteration"),
    Case("Youssef Ahmed Khalil", "L15", "transliteration"),
    # --- reordered (surname first, common in Romanian records) -------------------
    Case("Volkov Sergei Nikolaevich", "L02", "reordered"),
    Case("Kozlov Ivan Petrovich", "L04", "reordered"),
    Case("Rahimi Mohammed Yusuf", "L03", "reordered"),
    Case("Dragomir Stefan", "L05", "reordered"),
    Case("Tanase Elena Mihaela", "L11", "reordered"),
    Case("Munteanu Gheorghe Vasile", "L13", "reordered"),
    # --- honorific (title before the name, as counterparty files write it) --------
    Case("Dr. Sergei Nikolaevich Volkov", "L02", "honorific"),
    Case("Prof. Dr. Ivan Petrovich Kozlov", "L04", "honorific"),
    Case("Mr. Stefan Dragomir", "L05", "honorific"),
    Case("Dl. Gheorghe Vasile Munteanu", "L13", "honorific"),
    # --- inverted ("SURNAME, Given names") ----------------------------------------
    Case("VOLKOV, Sergei Nikolaevich", "L02", "inverted"),
    Case("Kozlov, Ivan Petrovich", "L04", "inverted"),
    Case("DRAGOMIR, Stefan", "L05", "inverted"),
    Case("Tanase, Elena Mihaela", "L11", "inverted"),
    # --- partial (missing middle name / patronymic) ------------------------------
    Case("Ivan Kozlov", "L04", "partial"),
    Case("Dmitry Sokolov", "L12", "partial"),
    Case("Elena Tanase", "L11", "partial"),
    Case("Mohammed Rahimi", "L03", "partial"),
    Case("Gheorghe Munteanu", "L13", "partial"),
    # --- Romanian diacritics (list is ASCII) --------------------------------------
    Case("Ștefan Dragomir", "L05", "diacritics"),
    Case("Ştefan Dragomir", "L05", "diacritics"),  # legacy cedilla form
    Case("Elena Mihaela Tănase", "L11", "diacritics"),
    # --- company legal forms ------------------------------------------------------
    Case("S.C. Petrocom Invest S.R.L.", "L08", "legal_form"),
    Case("Baltic Maritime Logistics Limited", "L07", "legal_form"),
    Case("Northern Star Trading SRL", "L06", "legal_form"),
    Case("Black Sea Shipping Co.", "L14", "legal_form"),
    # --- negatives: common Romanian people ------------------------------------------
    Case("Ion Popescu", None, "neg_common_name"),
    Case("Maria Ionescu", None, "neg_common_name"),
    Case("Andrei Constantin Popa", None, "neg_common_name"),
    Case("Elena Dumitrescu", None, "neg_common_name"),
    Case("Stefan Dumitru", None, "neg_common_name"),
    Case("Gheorghe Popa", None, "neg_common_name"),
    # --- negatives: share a token with a list entry ----------------------------------
    Case("Ivan Popescu", None, "neg_shared_token"),
    Case("Elena Mihaela Popa", None, "neg_shared_token"),
    Case("Sergiu Volcu", None, "neg_shared_token"),
    Case("Ali Rezan", None, "neg_shared_token"),
    Case("Stefan Dragan", None, "neg_shared_token"),
    # --- negatives: ordinary Romanian companies --------------------------------------
    Case("Northern Lights Bakery SRL", None, "neg_company"),
    Case("Petrom SA", None, "neg_company"),
    Case("Baltic Furniture SRL", None, "neg_company"),
    Case("Star Trading SRL", None, "neg_company"),
    Case("Agro Invest SRL", None, "neg_company"),
    Case("Black Sea Hotels SA", None, "neg_company"),
)


# For --live mode: synthetic common Romanian identities screened against the real
# list. Every one of them is presumed innocent, so any hit is a false positive.
RO_FIRST_NAMES = (
    "Ion", "Maria", "Andrei", "Elena", "Gheorghe", "Ana", "Mihai", "Ioana",
    "Alexandru", "Cristina", "Vasile", "Mariana", "Constantin", "Gabriela",
    "Nicolae", "Daniela", "Stefan", "Alina", "Florin", "Mihaela",
)  # fmt: skip
RO_SURNAMES = (
    "Popescu", "Ionescu", "Popa", "Pop", "Radu", "Dumitru", "Stan", "Stoica",
    "Gheorghe", "Matei", "Ciobanu", "Rusu", "Munteanu", "Constantin", "Marin",
    "Moldovan", "Tudor", "Lazar", "Florea", "Dobre",
)  # fmt: skip
RO_COMPANIES = (
    "Agro Invest SRL", "Constructii Montaj SA", "Transport International SRL",
    "Euro Trading SRL", "Global Logistic SRL", "Medical Center SRL",
    "Prima Asigurari SA", "Romconstruct SRL", "Danubius Shipping SRL",
    "Carpathian Energy SA", "Black Sea Trading SRL", "Tehno Service SRL",
)  # fmt: skip

# Synthetic Romanian companies for --live: stem x activity x legal-form spelling.
# Presumed innocent, so any hit is a false positive.
RO_COMPANY_STEMS = (
    "Agro", "Euro", "Romconstruct", "Danubius", "Carpathian", "Tehno", "Medical",
    "Prima", "Global", "Trans", "Dacia", "Olt", "Mures", "Banat", "Ardeal",
    "Delta", "Siret", "Bucegi", "Moldova", "Transilvania",
)  # fmt: skip
RO_COMPANY_ACTIVITIES = (
    "Invest", "Trading", "Construct", "Logistic", "Service", "Impex",
    "Distributie", "Consulting", "Transport", "Agricultura",
)  # fmt: skip
RO_LEGAL_FORM_SPELLINGS = ("{} SRL", "{} S.R.L.", "{} SA", "S.C. {} S.R.L.")

# Synthetic common European/Anglo identities for --live, the profile of board
# members and executives of foreign (re)insurers. Presumed innocent, so any hit
# is a false positive. Also screened in surname-first order ("Muller Thomas"),
# as such files often write them.
INTL_FIRST_NAMES = (
    "Thomas", "Michael", "Andreas", "Peter", "Martin", "Christian", "Klaus",
    "John", "David", "James", "Richard", "Pierre", "Jean", "Marco", "Anna",
    "Maria", "Claudia", "Sophie", "Elena", "Laura",
)  # fmt: skip
INTL_SURNAMES = (
    "Müller", "Schmidt", "Schneider", "Fischer", "Weber", "Meyer", "Wagner",
    "Becker", "Smith", "Jones", "Brown", "Taylor", "Wilson", "Martin", "Bernard",
    "Dubois", "Rossi", "Russo", "Ferrari", "Novak",
)  # fmt: skip
