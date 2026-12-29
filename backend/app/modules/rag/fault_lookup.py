"""Finds INVT fault codes, fault type numbers and drive models in a chat
message. Pure text parsing, no database: RAGService.lookup_faults() does the
fetching, and router/classifier.py uses is_fault_question() to pick a route.
"""

import re
from dataclasses import dataclass, replace
from functools import lru_cache

from app.modules.rag.load_fault_codes import MANUALS, load_cards


@dataclass(frozen=True)
class FaultQuery:
    codes: tuple[str, ...] = ()  # spelled as in the manual
    type_numbers: tuple[int, ...] = ()
    unknown_codes: tuple[str, ...] = ()  # look like fault codes, but no card has them
    models: tuple[str, ...] = ()
    other_models: tuple[str, ...] = ()  # INVT drives we have no manual data for
    symptom: bool = False  # describes a drive/motor fault in words
    mentions_invt: bool = False

    @property
    def has_code(self) -> bool:
        return bool(self.codes or self.type_numbers or self.unknown_codes)

    @property
    def has_drive(self) -> bool:
        return bool(self.models or self.other_models)


_URL_RE = re.compile(r"https?://\S+")
_HYPHENS_RE = re.compile("[\u2010-\u2015\u2212]")
_LETTER = "A-Za-z\u00c0-\u024f"  # Latin only, so a code glued to e.g. Chinese text is still found
_MODEL_RE = re.compile(rf"(?<![{_LETTER}0-9])(?:GD|Goodrive)[\s-]*([\dO]{{2,4}}[A-Z]?)(?![{_LETTER}0-9])", re.I)
_TOKEN_RE = re.compile(rf"[{_LETTER}0-9]+(?:-[{_LETTER}0-9]+)*")

# Stands in for a drive name once it is cut out of the text, so that "GD200A"
# is never read as a code but still counts as context.
_DRIVE = "invtdrivename"
_FAULT_WORD = r"(?:faults?|errors?|codes?|trip(?:s|ped|ping)?|display(?:s|ed|ing)?|alarms?)"
_CONTEXT_RE = re.compile(rf"\b(?:{_FAULT_WORD}|{_DRIVE}|invt|vfd|inverter)\b", re.I)
_CONTEXT_WORD_RE = re.compile(rf"{_FAULT_WORD}|{_DRIVE}|invt|vfd|inverter", re.I)
_FILLERS = {"is", "shows", "show", "showing", "says", "reads", "got", "gives", "giving", "has", "with", "a", "an"}

# Ordinary words: need a drive name or a fault word, and in lowercase it must be right next to them.
_WORD_CODES = {"END", "CE", "EF", "LL", "OT", "TE"}
# Also have other meanings (ultraviolet, a cement additive, the SPI bus, Spanish/Portuguese words):
# need some context, or a message short enough to be about nothing else ("and UV?").
_AMBIGUOUS_CODES = {"UV", "PCE", "SPI", "PIDE", "DEU"}
_SHORT_MESSAGE_TOKENS = 5

# The GD200A code "/", as opposed to a slash between two words.
_SLASH_RE = re.compile(
    rf"[\"'`\u201c\u2018]/[\"'`\u201d\u2019]"
    rf"|\b(?:{_FAULT_WORD}|shows?|showing|says|reads|{_DRIVE})\s+/(?=\s*(?:$|[?.!,]|(?:on|in|means?)\b))"
    rf"|^\s*/\s+{_FAULT_WORD}\b",
    re.I,
)

_NOT_A_COUNT = r"(?!\d|\.\d)(?!\s*(?:x|times?|seconds?|minutes?|hours?|days?|weeks?|months?|years?)\b)"
_NUMBER_WORD = r"(?:\s*(?:no\.?|number|#))?\s*"
_FAULT_NUMBER_RE = re.compile(
    rf"\b(?:fault|error)(?:\s+(?:code|type))?{_NUMBER_WORD}(\d{{1,2}})\b{_NOT_A_COUNT}", re.I
)
_TYPE_NUMBER_RE = re.compile(rf"\btype{_NUMBER_WORD}(\d{{1,2}})\b{_NOT_A_COUNT}", re.I)
# "type 1 cement" is not a fault, so without a drive name a bare "type 12" must
# sit next to a fault word or be the whole message.
_TYPE_IS_FAULT_RE = re.compile(
    rf"\b(?:{_FAULT_WORD}|shows?|showing)\s+type\b"
    rf"|\btype{_NUMBER_WORD}\d{{1,2}}\s+{_FAULT_WORD}\b"
    rf"|^\W*(?:(?:and|or|what about|how about|what is|what's)\s+)?type{_NUMBER_WORD}\d{{1,2}}\W*$",
    re.I,
)

# "OL 2" = OL2. "PE 2" is left alone: PE is also protective earth.
_SPACED_CODE_RE = re.compile(
    rf"(?<![{_LETTER}0-9-])([O0]UT|[O0][VCLH]|ETH|STL|P-E|[O0]TE|E-?AI)\s+(\d{{1,2}})(?![{_LETTER}0-9]){_NOT_A_COUNT}",
    re.I,
)
_LEADS_TO_CODE = {"about", "does", "show", "shows", "showing"}

# A known family with a number no card has, e.g. OL9.
_UNKNOWN_FAMILY_RE = re.compile(r"(?:OUT|OV|OC|OL|OH)[\dO]{1,2}")
_UNKNOWN_CONTEXT_FAMILY_RE = re.compile(r"(?:ETH|STL|PE|OTE|EAI)[\dO]{1,2}")
_UNKNOWN_NAMED_RE = re.compile(
    r"\b(?:fault|error)\s+(?:code\s+)?((?=[A-Z-]*\d)[A-Z]{1,4}-?[A-Z0-9]{1,4}|E-[A-Z]{2,4})\b(?![.-])", re.I
)
_PARAMETER_RE = re.compile(r"P\d\d", re.I)

_MACHINE = r"(?:vfd|inverter|drive|motor)s?"
_TROUBLE = r"(?:overheat|over-?load|trip|fault)\w*"
_SYMPTOM_RE = re.compile(
    rf"\b{_MACHINE}\b[^.?!\n]{{0,40}}\b{_TROUBLE}"
    rf"|\b{_TROUBLE}\b[^.?!\n]{{0,20}}\b{_MACHINE}\b"
    r"|\b(?:over|under)[- ]?(?:current|voltage)\b|\bphase loss\b|\bsafe torque off\b"
    r"|\b(?:fault|error) (?:code|type)s?\b",
    re.I,
)


def _key(code: str) -> str:
    return code.upper().replace("-", "").replace("0", "O")


@lru_cache
def _codes_by_key() -> dict[str, tuple[str, ...]]:
    """STO -> (STo, STO); every other key has a single spelling."""
    by_key: dict[str, tuple[str, ...]] = {}
    for code in dict.fromkeys(card["code"] for card in load_cards()):
        by_key[_key(code)] = (*by_key.get(_key(code), ()), code)
    return by_key


@lru_cache
def models_listing(code: str) -> tuple[str, ...]:
    return tuple(card["model"] for card in load_cards() if card["code"] == code)


def _next_to_context(words: list[str], index: int) -> bool:
    before = next((w for w in reversed(words[:index]) if w.lower() not in _FILLERS), "")
    after = next((w for w in words[index + 1 :] if w.lower() not in _FILLERS), "")
    if before.lower() == "trip":  # "when will the trip end?"
        before = ""
    return any(_CONTEXT_WORD_RE.fullmatch(w) for w in (before, after))


def _join_spaced_code(match: re.Match, *, shouting: bool) -> str:
    family, number = match.groups()
    if family.lower() in ("out", "oh") and (shouting or family not in ("OUt", "OUT", "OH")):
        # "send out 2 people", "oh 2 drives stopped"
        before = _TOKEN_RE.findall(match.string[: match.start()])
        words = [*before, family, *_TOKEN_RE.findall(match.string[match.end() :])]
        introduced = bool(before) and before[-1].lower() in _LEADS_TO_CODE
        if not introduced and not _next_to_context(words, len(before)):
            return match.group(0)
    return family + number


def _match_code(words: list[str], index: int, *, has_context: bool, shouting: bool) -> tuple[str, ...]:
    word = words[index]
    if word == "STo":
        return ("STo",)
    key = _key(word)
    codes = _codes_by_key().get(key, ())
    if not codes:
        # "OL2-fault": try the parts, except everyday words ("front-end fault").
        parts = [_key(p) for p in word.split("-")] if "-" in word else []
        return tuple(c for p in parts if p not in _WORD_CODES for c in _codes_by_key().get(p, ()))
    if key in _WORD_CODES:
        deliberate = not shouting and word in (key, *codes)
        return codes if has_context and (deliberate or _next_to_context(words, index)) else ()
    if key in _AMBIGUOUS_CODES:
        about_drive = has_context or any(w.lower() == "drive" for w in words)
        return codes if about_drive or len(words) <= _SHORT_MESSAGE_TOKENS else ()
    return codes


def parse(message: str) -> FaultQuery:
    text = _HYPHENS_RE.sub("-", _URL_RE.sub(" ", message))
    named = [f"GD{m.upper().replace('O', '0')}" for m in _MODEL_RE.findall(text)]
    text = _MODEL_RE.sub(f" {_DRIVE} ", text)
    shouting = message == message.upper()
    text = _SPACED_CODE_RE.sub(lambda m: _join_spaced_code(m, shouting=shouting), text)

    has_context = _CONTEXT_RE.search(text) is not None
    words = _TOKEN_RE.findall(text)

    codes: list[str] = []
    unknown: list[str] = []
    for index, word in enumerate(words):
        found = _match_code(words, index, has_context=has_context, shouting=shouting)
        codes.extend(found)
        key = _key(word)
        if key in _codes_by_key() or not re.search(r"\d", word):
            continue
        if _UNKNOWN_FAMILY_RE.fullmatch(key) or (has_context and _UNKNOWN_CONTEXT_FAMILY_RE.fullmatch(key)):
            unknown.append(word)
    if _SLASH_RE.search(text) and has_context:
        codes.append("/")
    unknown.extend(
        w for w in _UNKNOWN_NAMED_RE.findall(text)
        if _key(w) not in _codes_by_key() and not _PARAMETER_RE.fullmatch(w)
    )

    numbers = _FAULT_NUMBER_RE.findall(text)
    if _DRIVE in text or _TYPE_IS_FAULT_RE.search(text):
        numbers += _TYPE_NUMBER_RE.findall(text)

    return FaultQuery(
        codes=tuple(dict.fromkeys(codes)),
        type_numbers=tuple(dict.fromkeys(int(n) for n in numbers)),
        unknown_codes=tuple(dict.fromkeys(unknown)),
        models=tuple(dict.fromkeys(m for m in named if m in MANUALS)),
        other_models=tuple(dict.fromkeys(m for m in named if m not in MANUALS)),
        symptom=_SYMPTOM_RE.search(text) is not None,
        mentions_invt=re.search(r"\binvt\b", text, re.I) is not None,
    )


def is_fault_question(message: str) -> bool:
    query = parse(message)
    return query.has_code or query.has_drive or query.symptom or query.mentions_invt


def parse_in_conversation(message: str, history: list[dict]) -> FaultQuery:
    """parse(), filling a missing drive from the user's recent messages, or a
    missing code when the user is only answering "which model is it?"."""
    query = parse(message)
    # Only the user's own words: a reply that lists every drive says nothing about theirs.
    earlier = [parse(m["content"]) for m in reversed(history) if m["role"] == "user"]
    if not query.has_drive:
        last = next((q for q in earlier if q.has_drive), None)
        if last is not None:
            # other_models is not carried over: one earlier "what is a GD200?" would block every later
            # lookup. With no models set, the user gets each drive's card and is asked which one it is.
            return replace(query, models=last.models)
    elif not query.has_code and not query.symptom and not any(q.models for q in earlier):
        last = next((q for q in earlier if q.has_code), None)
        if last is not None:
            return replace(
                query, codes=last.codes, type_numbers=last.type_numbers, unknown_codes=last.unknown_codes
            )
    return query
