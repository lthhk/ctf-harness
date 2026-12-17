"""JSFuck encoder: arbitrary JS using only the six characters ``[]()!+``.

Why this lives in the harness: a filter that strips ``[0-9a-zA-Z<>]`` leaves
punctuation only, and the only way through is a JSFuck payload.  Those are
3-6k characters of ``[]()!+``; a model that tries to write one by hand
produces something that does not parse and burns a whole budget discovering
that.  Encoding is mechanical, so the harness does it.

This is a faithful port of the public JSFuck 0.5.0 encoder (jsfuck.com, MIT).
The table and the substitution order matter: every step is a fixed point over
the character table, so "simplifying" one of them breaks the output.

Only static validation is offered here.  Running the payload is the caller's
job: it is model-authored code and belongs in the sandbox, not in this
process.
"""
from __future__ import annotations

import re

# Expressions that already are JSFuck, keyed by the *word* they stand for.
SIMPLE: dict[str, str] = {
    "false": "![]",
    "true": "!![]",
    "undefined": "[][[]]",
    "NaN": "+[![]]",
    # +"1e1000"
    "Infinity": "+(+!+[]+(!+[]+[])[!+[]+!+[]+!+[]]+[+!+[]]+[+[]]+[+[]]+[+[]])",
}

CONSTRUCTORS: dict[str, str] = {
    "Array": "[]",
    "Number": "(+[])",
    "String": "([]+[])",
    "Boolean": "(![])",
    "Function": '[]["at"]',
    "RegExp": 'Function("return/"+false+"/")()',
}

MAPPING: dict[str, str | None] = {
    "a": '(false+"")[1]',
    "b": '([]["entries"]()+"")[2]',
    "c": '([]["at"]+"")[3]',
    "d": '(undefined+"")[2]',
    "e": '(true+"")[3]',
    "f": '(false+"")[0]',
    "g": "(false+[0]+String)[20]",
    "h": '(+(101))["to"+String["name"]](21)[1]',
    "i": "([false]+undefined)[10]",
    "j": '([]["entries"]()+"")[3]',
    "k": '(+(20))["to"+String["name"]](21)',
    "l": '(false+"")[2]',
    "m": '(Number+"")[11]',
    "n": '(undefined+"")[1]',
    "o": '(true+[]["at"])[10]',
    "p": '(+(211))["to"+String["name"]](31)[1]',
    "q": '("")["fontcolor"]([0]+false+")[20]',
    "r": '(true+"")[1]',
    "s": '(false+"")[3]',
    "t": '(true+"")[0]',
    "u": '(undefined+"")[0]',
    "v": '(+(31))["to"+String["name"]](32)',
    "w": '(+(32))["to"+String["name"]](33)',
    "x": '(+(101))["to"+String["name"]](34)[1]',
    "y": "(NaN+[Infinity])[10]",
    "z": '(+(35))["to"+String["name"]](36)',
    "A": '(NaN+[]["entries"]())[11]',
    "B": "(+[]+Boolean)[10]",
    "C": 'Function("return escape")()(("")["italics"]())[2]',
    "D": 'Function("return escape")()([]["at"])["at"]("-1")',
    "E": '(RegExp+"")[12]',
    "F": "(+[]+Function)[10]",
    "G": '(false+Function("return Date")()())[30]',
    "H": None,
    "I": '(Infinity+"")[0]',
    "J": None,
    "K": None,
    "L": None,
    "M": '(true+Function("return Date")()())[30]',
    "N": '(NaN+"")[0]',
    "O": None,
    "P": None,
    "Q": None,
    "R": "(+[]+RegExp)[10]",
    "S": "(+[]+String)[10]",
    "T": '(NaN+Function("return Date")()())[30]',
    "U": None,
    "V": None,
    "W": None,
    "X": None,
    "Y": None,
    "Z": None,
    " ": '(NaN+[]["at"])[11]',
    "!": None,
    '"': '("")["fontcolor"]()[12]',
    "#": None,
    "$": None,
    "%": 'Function("return escape")()([]["at"])[22]',
    "&": '("")["fontcolor"](")[13]',
    "'": None,
    "(": '([]["at"]+"")[11]',
    ")": '(""+[]["at"])[12]',
    "*": None,
    "+": "(+(+!+[]+(!+[]+[])[!+[]+!+[]+!+[]]+[+!+[]]+[+[]]+[+[]])+[])[2]",
    ",": '[[]]["concat"]([[]])+""',
    "-": '(+(.+[0000001])+"")[2]',
    ".": "(+(+!+[]+[+!+[]]+(!![]+[])[!+[]+!+[]+!+[]]+[!+[]+!+[]]+[+[]])+[])[+!+[]]",
    "/": '(false+[0])["italics"]()[10]',
    ":": '(RegExp()+"")[3]',
    ";": '("")["fontcolor"](NaN+")[21]',
    "<": '("")["italics"]()[0]',
    "=": '("")["fontcolor"]()[11]',
    ">": '("")["italics"]()[2]',
    "?": '(RegExp()+"")[2]',
    "@": None,
    "[": '([]["entries"]()+"")[0]',
    "\\": '(RegExp("/")+"")[1]',
    "]": '([]["entries"]()+"")[22]',
    "^": None,
    "_": None,
    "`": None,
    "{": '([0]+false+[]["at"])[20]',
    "|": None,
    "}": '([]["at"]+"")["at"]("-1")',
    "~": None,
}

ALLOWED = set("[]()!+")
_RAW = re.compile(r"[^\[\]\(\)\!\+]")


def _digit_expr(number: int) -> str:
    """``2`` as ``!+[]+!+[]`` -- the shortest JSFuck for a small integer."""
    output = "+[]"
    if number > 0:
        output = "+!" + output
    for _ in range(1, number):
        output = "+!+[]" + output
    if number > 1:
        output = output[1:]
    return output


def _fill_missing_digits() -> None:
    for number in range(10):
        MAPPING[str(number)] = "[" + _digit_expr(number) + "]"


def _replace_map() -> None:
    """Rewrite the readable table into JSFuck.

    The upstream encoder shares its loop counter with the number replacer, so
    a two-digit number in a value rewinds the outer loop and every value is
    substituted again.  That is not a bug to clean up: the second pass is what
    replaces the ``Function`` that the ``RegExp`` entry inserts after the
    ``Function`` entry has already been substituted.
    """
    index = 32

    def number_replacer(match: re.Match[str]) -> str:
        nonlocal index
        digits = list(match.group(1))
        head = int(digits.pop(0))
        output = _digit_expr(head)
        index = head if head > 1 else 1
        return "+".join([output] + [str(MAPPING[d]) for d in digits])

    while index <= 126:
        character = chr(index)
        value = MAPPING.get(character)
        if not value:
            index += 1
            continue
        for key, replacement in CONSTRUCTORS.items():
            value = re.sub(r"\b" + key + r"\b",
                           lambda _m, r=replacement: r + '["constructor"]',
                           value, flags=re.IGNORECASE)
        for key, replacement in SIMPLE.items():
            value = re.sub(key, lambda _m, r=replacement: r, value, flags=re.IGNORECASE)
        value = re.sub(r"(\d\d+)", number_replacer, value)
        value = re.sub(r"\((\d)\)", lambda m: str(MAPPING[m.group(1)]), value)
        value = re.sub(r"\[(\d)\]", lambda m: str(MAPPING[m.group(1)]), value)
        # String.replace with a string pattern hits the first occurrence only.
        value = value.replace('+""', "+[]", 1)
        value = value.replace('""', "[]+[]", 1)
        MAPPING[character] = value
        index += 1


def _replace_strings() -> None:
    for key, value in list(MAPPING.items()):
        if value:
            MAPPING[key] = re.sub(r'"([^"]+)"', lambda m: "+".join(m.group(1)), value)

    guard = 94
    while True:
        missing = {k: v for k, v in MAPPING.items() if v and _RAW.search(v)}
        if not missing:
            break
        for key, value in missing.items():
            def replacer(match: re.Match[str], _missing: dict[str, str] = missing) -> str:
                char = match.group(0)
                if char in _missing:
                    return char
                mapped = MAPPING.get(char)
                if mapped is None:
                    raise ValueError(f"unmapped character in table: {char!r}")
                return mapped

            value = _RAW.sub(replacer, value)
            MAPPING[key] = value
            missing[key] = value
        guard -= 1
        if guard < 0:
            raise ValueError(f"table did not converge: {sorted(missing)}")


def _escape_sequence(char: str) -> str:
    code = ord(char)
    if code < 256:
        return "\\" + format(code, "o")
    return "\\u" + format(code, "x").rjust(4, "0")


_TABLE_READY = False


def _table() -> dict[str, str | None]:
    global _TABLE_READY
    if not _TABLE_READY:
        _fill_missing_digits()
        _replace_map()
        _replace_strings()
        _TABLE_READY = True
    return MAPPING


def _unmapped_class() -> re.Pattern[str]:
    mapped = "".join(re.escape(k) for k, v in _table().items() if v)
    return re.compile("[^" + mapped + "]", re.DOTALL)


def encode(code: str, *, execute: bool = True) -> str:
    """Encode ``code`` as JSFuck.

    ``execute=False`` returns an expression that *evaluates to* the code
    string; the default wraps it in the Function constructor so the payload
    runs in global scope when injected into a script context.
    """
    if not code:
        return ""
    table = _table()
    unmapped = _unmapped_class()
    unmapped_count = len(unmapped.findall(code))

    if unmapped_count > 1:
        # One unmapped character costs ~3600 chars, each extra ~2000; escaping
        # the whole string and splitting on "t" is cheaper past the first.
        code = re.sub(r"[^0123456789.adefilnrsuN]",
                      lambda m: _escape_sequence(m.group(0)).replace("\\", "t", 1), code)
    elif unmapped_count > 0:
        code = re.sub(r'["\\]', lambda m: _escape_sequence(m.group(0)), code)
        code = unmapped.sub(lambda m: _escape_sequence(m.group(0)), code)

    words = "|".join(SIMPLE) + "|."
    parts: list[str] = []

    def collect(match: re.Match[str]) -> str:
        char = match.group(0)
        replacement = SIMPLE.get(char) or table.get(char)
        if replacement is None:
            raise ValueError(f"unmapped character: {char!r}")
        parts.append("(" + replacement + "+[])" if char in SIMPLE else replacement)
        return ""

    re.sub(words, collect, code, flags=re.DOTALL)
    output = "+".join(parts)

    if re.fullmatch(r"\d", code):
        output += "+[]"

    if unmapped_count > 1:
        output = ("(" + output + ")[" + encode("split", execute=False) + "]("
                  + encode("t", execute=False) + ")[" + encode("join", execute=False) + "]("
                  + encode("\\", execute=False) + ")")
    if unmapped_count > 0:
        output = ("[][" + encode("at", execute=False) + "][" + encode("constructor", execute=False)
                  + "](" + encode('return"', execute=False) + "+" + output + "+"
                  + encode('"', execute=False) + ")()")
    if execute:
        output = ("[][" + encode("at", execute=False) + "][" + encode("constructor", execute=False)
                  + "](" + output + ")()")
    return output


def validate(payload: str) -> list[str]:
    """Static problems with a payload, empty when it is well formed."""
    problems: list[str] = []
    illegal = sorted({c for c in payload if c not in ALLOWED})
    if illegal:
        problems.append(f"illegal characters: {illegal!r}")
    depth = 0
    for char in payload:
        if char in "([":
            depth += 1
        elif char in ")]":
            depth -= 1
            if depth < 0:
                problems.append("unbalanced brackets (closed too early)")
                break
    if depth != 0 and "unbalanced brackets (closed too early)" not in problems:
        problems.append(f"unbalanced brackets ({depth} left open)")
    return problems
