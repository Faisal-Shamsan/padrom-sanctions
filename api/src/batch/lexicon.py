"""
Words used to read name cells (ADR 0009). Data, not logic: extend these sets
for another organisation's files without touching the parsing code.

All entries are lowercase and without diacritics, as compared.
"""

# Titles removed from the start of a person's name ("Prof. Dr.", "Dl.")
HONORIFICS: frozenset[str] = frozenset(
    {
        "mr", "mrs", "ms", "miss", "mx", "dr", "prof", "sir", "dame", "lord", "lady",
        "ing", "dipl", "dipl-ing", "mag", "mgr", "ec", "av",
        "dl", "dna", "dnul", "dra", "d-l", "d-na",  # Romanian: domnul, doamna
        "herr", "frau", "mme", "mlle", "sig", "sig.ra", "dott", "dott.ssa",
    }
)  # fmt: skip

# Upper-case role acronyms that may trail a name without a separator
ROLE_ACRONYMS: frozenset[str] = frozenset(
    {"ceo", "cfo", "coo", "cuo", "cro", "cio", "cto", "cco", "cmo", "gm", "md"}
)

# Words that mark text as a role or function, not a name (English, Romanian,
# German, French). Used after " - ", in trailing brackets and after a comma.
ROLE_WORDS: frozenset[str] = ROLE_ACRONYMS | frozenset(
    {
        "chairman", "chairwoman", "chair", "chairperson", "vice", "deputy",
        "president", "director", "directors", "managing", "manager", "member",
        "members", "head", "chief", "executive", "non", "independent",
        "secretary", "treasurer", "board", "supervisory", "staff", "officer",
        "partner", "founder", "trustee", "representative", "consultant",
        "administrator", "auditor", "controller", "actuary", "general",
        "membru", "presedinte", "vicepresedinte", "cenzor",
        "vorsitzender", "vorstand", "aufsichtsrat", "geschaftsfuhrer",
        "president-directeur", "administrateur", "directeur", "gerant",
    }
)  # fmt: skip

# Words that mark the text before a colon as a label ("Ultimate parent
# company: X Ltd", "Chairman of the supervisory board: Name")
PREFIX_WORDS: frozenset[str] = ROLE_WORDS | frozenset(
    {
        "shareholder", "shareholders", "parent", "ultimate", "immediate", "owner",
        "owners", "beneficial", "beneficiary", "holding", "subsidiary", "group",
        "actionar", "actionari", "asociat", "asociati", "beneficiar", "real",
    }
)  # fmt: skip

# Words that make a cell read as a sentence rather than a name ("X Ltd, care
# este subsidiara a Y", "X operates on a mutual basis, meaning ...")
SENTENCE_WORDS: frozenset[str] = frozenset(
    {
        "is", "are", "was", "were", "which", "whose", "meaning", "operates",
        "means", "including", "care", "este", "sunt", "ai", "carui", "caror",
        "fiind", "reprezinta",
    }
)  # fmt: skip
