"""Versioned Arabic scoring views, including reviewer-approved mixed-script equivalents."""
import re
import unicodedata as ud

DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
ALIFS = str.maketrans("أإآٱى", "ااااي")
NAMES = ("strict", "standard", "lenient")
BUILTIN = {"wifi": ["wi-fi", "wi fi", "الـ Wi-Fi", "الواي فاي", "واي فاي", "وايفاي"]}
LEGACY = "ar_general_v1.0"
VERSION = "ar_profiles_2.0.0"


FLAGS = ("fold_alef", "fold_ya", "fold_ta_marbuta", "strip_punctuation",
         "remove_diacritics", "fold_digits", "remove_tatweel", "latin_casefold")
DEFAULTS = {name: dict(zip(FLAGS, (name != "strict", name != "strict", name == "lenient",
                       name != "strict", True, True, True, name != "strict"))) for name in NAMES}


def options(overrides=None):
    if overrides is None:
        overrides = {}
    if not isinstance(overrides, dict) or set(overrides)-set(NAMES):
        raise ValueError("Unknown normalization profile")
    result = {k: dict(v) for k, v in DEFAULTS.items()}
    for name, values in overrides.items():
        if not isinstance(values, dict) or set(values)-set(FLAGS) or any(type(v) is not bool for v in values.values()):
            raise ValueError("Unknown normalization flag")
        result[name].update(values)
    return result


def normalize(text, mode, overrides=None):
    cfg = DEFAULTS[mode] if overrides is None else overrides
    text = ud.normalize("NFC", text)
    if cfg["fold_digits"]:
        text = text.translate(DIGITS)
    if cfg["remove_tatweel"]:
        text = text.replace("ـ", "")
    if cfg["remove_diacritics"]:
        if mode == "strict":
            text = re.sub("[\u064b-\u0652]", "", text)
        else:
            text = "".join(c for c in text if not (ud.category(c).startswith("M") and "ARABIC" in ud.name(c, "")))
    if cfg["fold_alef"]:
        text = text.translate(str.maketrans("أإآٱ", "اااا"))
    if cfg["fold_ya"]:
        text = text.replace("ى", "ي")
    if cfg["latin_casefold"]:
        text = text.casefold()
    chars = []
    for i, ch in enumerate(text):
        prev_digit = i > 0 and text[i-1].isdigit()
        next_digit = i+1 < len(text) and text[i+1].isdigit()
        if cfg["strip_punctuation"] and ch in ".,٫٬" and prev_digit and next_digit:
            chars.append({"٫": ".", "٬": ","}.get(ch, ch))
        elif cfg["strip_punctuation"] and ch in "-+−" and next_digit:
            chars.append("-" if ch == "−" else ch)
        elif cfg["strip_punctuation"] and ch in "%٪" and prev_digit:
            chars.append("%")
        elif cfg["strip_punctuation"] and ud.category(ch).startswith("P"):
            chars.append(" ")
        else:
            chars.append(ch)
    result = " ".join("".join(chars).split())
    if cfg["fold_ta_marbuta"]:
        result = re.sub(r"ة(?=$|\s|[^\w])", "ه", result)
    return result


def normalize_aliases(custom=None):
    if custom is None:
        custom = {}
    if not isinstance(custom, dict) or len(custom) > 250:
        raise ValueError("Supply at most 250 code-switch terms")
    forms = {}
    for canonical, variants in list(BUILTIN.items()) + list(custom.items()):
        if not isinstance(canonical, str) or not re.fullmatch(r"[\w-]{1,64}", canonical) or not isinstance(variants, list) or len(variants) > 32:
            raise ValueError("Invalid code-switch lexicon entry")
        key = normalize(canonical, "standard")
        if not key or " " in key:
            raise ValueError("Canonical code-switch terms must normalize to one token")
        for variant in [canonical, *variants]:
            if not isinstance(variant, str) or not variant.strip() or len(variant) > 120:
                raise ValueError("Invalid code-switch variant")
            form = normalize(variant, "standard")
            if not form or len(form.split()) > 12:
                raise ValueError("Empty or long code-switch variant")
            if form in forms and forms[form] != key:
                raise ValueError("Conflicting code-switch variants")
            forms[form] = key
    return dict(sorted(forms.items()))


def rewrite(text, forms):
    words = normalize(text, "standard").split()
    output, applied = [], []
    max_width = max((len(s.split()) for s in forms), default=1)
    i = 0
    while i < len(words):
        for width in range(min(max_width, len(words)-i), 0, -1):
            span = " ".join(words[i:i+width])
            if span in forms:
                output.append(forms[span])
                applied.append({"form": span, "canonical": forms[span]})
                i += width
                break
        else:
            output.append(words[i])
            i += 1
    return " ".join(output), applied


def script(text):
    arabic = any("ARABIC" in ud.name(c, "") and c.isalpha() for c in text)
    latin = any("LATIN" in ud.name(c, "") and c.isalpha() for c in text)
    return "Arabic+Latin" if arabic and latin else "Arabic" if arabic else "Latin" if latin else "Other"
