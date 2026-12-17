"""Interface language: English (the strings in the code) or Russian (solarwing/lang_ru.json).

The program works with English strings everywhere; they are translated only when they are shown, so case
names, menus and saved files do not depend on the language. The same dictionary goes into web/index.html.

lang_ru.json, section "ui": English text -> Russian text. Two placeholders make a template:
    {}   a number,
    {s}  any text, translated on its own.
A text without its own entry is split at " · " and the parts are translated. Section "report": format
strings of the Report page, used with tf().
"""
import functools
import json
import os
import re

LANGS = {"en": "English", "ru": "Русский"}
NUM = r"(\s*[+\-−]?\d[\d.,:]*)"
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "lang_ru.json"), encoding="utf-8") as _f:
    RU = json.load(_f)

lang = "en"
missing = set()          # texts shown in Russian mode without a translation (for checks)


def _compile(ui):
    out = []
    for key, val in ui.items():
        if "{}" in key or "{s}" in key:
            parts = re.split(r"(\{\}|\{s\})", key)
            rx = "".join(NUM if p == "{}" else "(.+?)" if p == "{s}" else re.escape(p) for p in parts)
            lit = len(key.replace("{}", "").replace("{s}", ""))
            out.append((lit, re.compile("^" + rx + "$"), re.split(r"\{\}|\{s\}", val), " · " in key))
    out.sort(key=lambda x: -x[0])
    return [x[1:] for x in out]


TEMPLATES = _compile(RU["ui"])


def set_lang(code):
    global lang
    lang = code if code in LANGS else "en"


def tr(s):
    """The text in the current language."""
    return s if lang == "en" or not s else _ru(s)


def exact(s):
    """For formulas: translated only if the whole string has an entry."""
    return RU["ui"].get(s, s) if lang == "ru" else s


@functools.lru_cache(maxsize=8192)
def _ru(s):
    ui = RU["ui"]
    if s in ui:
        return ui[s]
    if "\n" in s:
        return "\n".join(_ru(p) if p else p for p in s.split("\n"))
    if not re.search("[A-Za-z]", s):
        return s
    joined = " · " in s                        # first templates that span a " · ", then split, then the others
    for rx, out, spans in TEMPLATES:
        m = rx.match(s) if spans == joined else None
        if m:
            g = [_ru(x) for x in m.groups()]
            return out[0] + "".join(a + b for a, b in zip(g, out[1:]))
    if joined:
        return "".join(p if i % 2 else _ru(p) for i, p in enumerate(re.split(r"(\s+·\s+)", s)) if p)
    if re.search("[a-z]{2}", s):         # not for codes such as NB, ESC, PIXHAWK
        missing.add(s)
    return s


def tf(key, **kw):
    """Report line: a format string translated first and filled in after."""
    return (RU["report"].get(key, key) if lang == "ru" else key).format(**kw)
