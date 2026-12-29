"""Spelling: which words of a text to check, a user dictionary, and the spelling service of the system. Qt-free.

Nothing is installed or downloaded. Windows has a spelling service (ISpellChecker), macOS has NSSpellChecker, and on
Linux a word list such as /usr/share/dict/words is used when there is one. A speller is any object with a `name`,
`check(word)` and `suggest(word)`; without one nothing is checked.
"""
from __future__ import annotations

import ctypes
import os
import re
import sys

NONE_FOUND = ("No spelling service was found on this computer, so spelling is not checked. Windows 8 and later and "
              "macOS have one built in. On Linux, install a word list (for example the wamerican package).")
MAX_TEXT = 100_000
# Words of the trade that general dictionaries do not have. Words with digits are never checked.
TRADE = frozenset("""abv adj approx arch bldg blk bm brg btm cant cip clg cmu col conc conn const cont coord ctr dbl
demo dia diag dim dims dn dwg dwgs elec elev elevs eq equip equiv exist ext ftg galv ga gyp hdr hm horiz hvac insul
int jst lath mech mezz mfr mtl nic nts occ ofci ofoi opng opp pcf perf plam plf plmb plywd psf psi pt ptn qty rcp reinf
rebar req reqd rfi rm rtu schd sched sim sjr spec specs sqft struct submittal submittals susp typ unfin uon vct vert vif
wd wdw wp wwf gwb cfm ahu vav mep ada astm aisc aci nec nfpa osha ansi csi efis epdm tpo pvc hss lvl glulam shotcrete
sheetrock backfill backflow casework subgrade substrate subfloor soffit mullion muntin parapet scupper cricket purlin
girt joist joists lintel sill jamb wainscot grout sealant waterproofing dampproofing rebars formwork falsework""".split())

_CHUNK = re.compile(r"\S+")
_WORD = re.compile(r"[A-Za-zÀ-ÖØ-öø-ɏ]+(?:['’][A-Za-zÀ-ÖØ-öø-ɏ]+)*")


def words(text):
    """(start, length, word) of the words to check: not codes such as A-101 or 2x4, abbreviations or addresses."""
    out = []
    for chunk in _CHUNK.finditer(text[:MAX_TEXT]):
        s = chunk.group()
        if any(c.isdigit() for c in s) or "@" in s or "://" in s or "\\" in s or re.search(r"\w[._]\w", s) \
                or len(s) > 60 and "-" not in s:
            continue
        for m in _WORD.finditer(s):
            w = m.group()
            if len(w) < 2 or (w.isupper() and len(w) <= 4) or any(c.isupper() for c in w[1:]) and not w.isupper():
                continue
            if w.lower().replace("’", "'").removesuffix("'s") in TRADE:
                continue
            out.append((chunk.start() + m.start(), len(w), w))
    return out


def dictionary_path():
    """The per-user list behind "Add to dictionary", or None when settings are not to be touched."""
    if os.environ.get("OPENREVU_NO_SETTINGS"):
        return None
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
    elif sys.platform == "darwin":
        base = os.path.expanduser("~/Library/Application Support")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "OpenRevu", "dictionary.txt")


class Checker:
    def __init__(self, speller, path=None):
        self.speller, self.path = speller, path
        self.added, self.ignored, self._seen = set(), set(), {}
        if path:
            try:
                with open(path, encoding="utf-8", errors="replace") as f:
                    self.added = {line.strip().lower() for line in f.read(1_000_000).split("\n") if line.strip()}
            except OSError:
                pass

    @property
    def available(self):
        return self.speller is not None

    def known(self, word):
        word = word.replace("’", "'")
        low = word.lower()
        if low in self.added or low in self.ignored or self.speller is None:
            return True
        if word not in self._seen:
            if len(self._seen) > 20000:
                self._seen.clear()
            form = word.capitalize() if word.isupper() else word     # drawing notes are often all capitals
            try:
                self._seen[word] = bool(self.speller.check(form))
            except OSError:
                return True
        return self._seen[word]

    def misspelled(self, text):
        if self.speller is None:
            return []
        return [w for w in words(text) if not self.known(w[2])]

    def suggestions(self, word, limit=8):
        if self.speller is None:
            return []
        try:
            found = list(self.speller.suggest(word.capitalize() if word.isupper() else word))[:limit]
        except OSError:
            return []
        return [s.upper() for s in found] if word.isupper() else found

    def ignore(self, word):
        self.ignored.add(word.replace("’", "'").lower())

    def add(self, word):
        word = word.replace("’", "'").lower()
        if word in self.added:
            return
        self.added.add(word)
        if self.path:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(word + "\n")


# --- a word list ------------------------------------------------------------------------------------------------------
WORD_LISTS = ("/usr/share/dict/words", "/usr/share/dict/american-english", "/usr/share/dict/british-english")


class WordList:
    name = "system word list"

    def __init__(self, path):
        with open(path, encoding="utf-8", errors="replace") as f:
            listed = f.read(30_000_000).split("\n")
        self.exact = {w.strip() for w in listed if w.strip()}
        self.lower = {w.lower() for w in self.exact if w.islower()}

    def check(self, word):
        if word in self.exact or word.lower() in self.lower:
            return True
        stem = word.removesuffix("'s")
        return stem != word and self.check(stem)

    def suggest(self, word):
        low, letters = word.lower(), "abcdefghijklmnopqrstuvwxyz"
        cut = [(low[:i], low[i:]) for i in range(len(low) + 1)]
        near = [a + b[1:] for a, b in cut if b] + [a + b[1] + b[0] + b[2:] for a, b in cut if len(b) > 1] \
            + [a + c + b[1:] for a, b in cut if b for c in letters] + [a + c + b for a, b in cut for c in letters]
        found = [w for w in dict.fromkeys(near) if w in self.lower]
        return [w.capitalize() if word[:1].isupper() else w for w in found]


# --- Windows -----------------------------------------------------------------------------------------------------------
class _GUID(ctypes.Structure):
    _fields_ = [("a", ctypes.c_uint32), ("b", ctypes.c_uint16), ("c", ctypes.c_uint16), ("d", ctypes.c_ubyte * 8)]

    def __init__(self, text):
        super().__init__()
        import uuid
        ctypes.memmove(ctypes.byref(self), uuid.UUID(text).bytes_le, 16)


class WindowsSpeller:
    """ISpellCheckerFactory / ISpellChecker through their vtables. Words are never added to the Windows dictionary."""
    name = "Windows spelling service"

    def __init__(self, language=None):
        from ctypes import wintypes as wt
        self._ole = ctypes.OleDLL("ole32")
        try:
            self._ole.CoInitializeEx(None, 2)
        except OSError:
            pass                                     # already initialised in another mode, which serves as well
        factory = ctypes.c_void_p()
        self._ole.CoCreateInstance(ctypes.byref(_GUID("7AB36653-1796-484B-BDFA-E74F1DB7C1DC")), None, 1,
                                   ctypes.byref(_GUID("8E018A9D-2415-4677-BF08-794EA61F94BB")), ctypes.byref(factory))
        buf = ctypes.create_unicode_buffer(85)
        ctypes.windll.kernel32.GetUserDefaultLocaleName(buf, 85)
        self._checker = ctypes.c_void_p()
        try:
            for tag in (language or buf.value, "en-US", "en-GB"):
                supported = wt.BOOL()
                self._call(factory, 4, (wt.LPCWSTR, ctypes.POINTER(wt.BOOL)), tag, ctypes.byref(supported))
                if supported.value:
                    self._call(factory, 5, (wt.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)), tag,
                               ctypes.byref(self._checker))
                    break
        finally:
            self._release(factory)
        if not self._checker:
            raise OSError("Windows has no spelling dictionary for this language")

    @staticmethod
    def _call(obj, slot, types, *args):
        table = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        result = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *types)(table[slot])(obj, *args)
        if result < 0:
            raise OSError(f"the spelling service failed (0x{result & 0xffffffff:08X})")
        return result

    def _release(self, obj):
        table = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(table[2])(obj)

    def check(self, word):
        errors, error = ctypes.c_void_p(), ctypes.c_void_p()
        self._call(self._checker, 4, (ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_void_p)), word, ctypes.byref(errors))
        try:
            found = self._call(errors, 3, (ctypes.POINTER(ctypes.c_void_p),), ctypes.byref(error))
            if found == 0 and error:                 # S_OK: there is an error; S_FALSE: there is none
                self._release(error)
                return False
            return True
        finally:
            self._release(errors)

    def suggest(self, word):
        strings, out = ctypes.c_void_p(), []
        self._call(self._checker, 5, (ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_void_p)), word, ctypes.byref(strings))
        try:
            while len(out) < 20:
                item, got = ctypes.c_void_p(), ctypes.c_ulong()
                if self._call(strings, 3, (ctypes.c_ulong, ctypes.POINTER(ctypes.c_void_p),
                                           ctypes.POINTER(ctypes.c_ulong)), 1, ctypes.byref(item), ctypes.byref(got)) \
                        or not got.value:
                    break
                out.append(ctypes.wstring_at(item))
                self._ole.CoTaskMemFree(item)
        finally:
            self._release(strings)
        return out


# --- macOS -------------------------------------------------------------------------------------------------------------
class _Range(ctypes.Structure):
    _fields_ = [("location", ctypes.c_ulong), ("length", ctypes.c_ulong)]


class MacSpeller:
    """NSSpellChecker through the Objective-C runtime."""
    name = "macOS spelling service"

    def __init__(self):
        ctypes.CDLL("/System/Library/Frameworks/AppKit.framework/AppKit")
        self._objc = ctypes.CDLL("/usr/lib/libobjc.A.dylib")
        for fn in (self._objc.objc_getClass, self._objc.sel_registerName, self._objc.objc_autoreleasePoolPush):
            fn.restype = ctypes.c_void_p
        self._objc.objc_getClass.argtypes = self._objc.sel_registerName.argtypes = [ctypes.c_char_p]
        self._objc.objc_autoreleasePoolPop.argtypes = [ctypes.c_void_p]
        self._checker = self._send(self._objc.objc_getClass(b"NSSpellChecker"), b"sharedSpellChecker")
        if not self._checker:
            raise OSError("no spelling service")

    def _send(self, obj, selector, types=(), args=(), result=ctypes.c_void_p):
        send = ctypes.CFUNCTYPE(result, ctypes.c_void_p, ctypes.c_void_p, *types)(("objc_msgSend", self._objc))
        return send(obj, self._objc.sel_registerName(selector), *args)

    def _string(self, text):
        return self._send(self._objc.objc_getClass(b"NSString"), b"stringWithUTF8String:", (ctypes.c_char_p,),
                          (text.encode("utf-8", "ignore"),))

    def check(self, word):
        pool = self._objc.objc_autoreleasePoolPush()
        try:
            found = self._send(self._checker, b"checkSpellingOfString:startingAt:", (ctypes.c_void_p, ctypes.c_long),
                               (self._string(word), 0), _Range)
            return not found.length
        finally:
            self._objc.objc_autoreleasePoolPop(pool)

    def suggest(self, word):
        pool = self._objc.objc_autoreleasePoolPush()
        try:
            found = self._send(self._checker, b"guessesForWordRange:inString:language:inSpellDocumentWithTag:",
                               (_Range, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_long),
                               (_Range(0, len(word.encode("utf-16-le")) // 2), self._string(word), None, 0))
            count = self._send(found, b"count", result=ctypes.c_ulong) if found else 0
            return [self._send(self._send(found, b"objectAtIndex:", (ctypes.c_ulong,), (i,)), b"UTF8String",
                               result=ctypes.c_char_p).decode("utf-8", "replace") for i in range(min(count, 20))]
        finally:
            self._objc.objc_autoreleasePoolPop(pool)


def system_speller():
    """The spelling service of this computer, or None."""
    try:
        if sys.platform == "win32":
            return WindowsSpeller()
        if sys.platform == "darwin":
            return MacSpeller()
        path = next((p for p in WORD_LISTS if os.path.isfile(p)), None)
        return WordList(path) if path else None
    except (OSError, AttributeError, ValueError):
        return None


_checker = None


def checker():
    """The one checker of the program."""
    global _checker
    if _checker is None:
        _checker = Checker(system_speller(), dictionary_path())
    return _checker


def use(speller, path=None):
    """Replace the checker (tests)."""
    global _checker
    _checker = Checker(speller, path)
    return _checker
