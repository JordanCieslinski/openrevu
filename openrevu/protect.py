"""Password protection and the actions a protected PDF allows. Qt-free. Passwords are never stored or logged."""
from __future__ import annotations

import pymupdf as fitz

ACTIONS = {"print": ("Print", fitz.PDF_PERM_PRINT), "print_hq": ("Print in high quality", fitz.PDF_PERM_PRINT_HQ),
           "copy": ("Copy text and pictures", fitz.PDF_PERM_COPY), "modify": ("Change the document", fitz.PDF_PERM_MODIFY),
           "annotate": ("Add comments and markups", fitz.PDF_PERM_ANNOTATE),
           "form": ("Fill in form fields", fitz.PDF_PERM_FORM),
           "assemble": ("Insert, delete and rotate pages", fitz.PDF_PERM_ASSEMBLE)}


def bits(allowed) -> int:
    """The permission number for a set of ACTIONS keys. High quality needs printing; commenting includes forms."""
    allowed = set(allowed)
    unknown = allowed - ACTIONS.keys()
    if unknown:
        raise ValueError(f"unknown action {sorted(unknown)[0]!r}")
    if "print" not in allowed:
        allowed.discard("print_hq")
    if "annotate" in allowed:
        allowed.add("form")
    out = fitz.PDF_PERM_ACCESSIBILITY
    for key in allowed:
        out |= ACTIONS[key][1]
    return out


def is_protected(doc) -> bool:
    return doc._permissions is not None


def allowed(doc) -> set:
    """What the protection allows: everything for an unprotected file."""
    return {k for k, (_, bit) in ACTIONS.items() if doc._permissions is None or doc._permissions & bit}


def describe(doc) -> str:
    if not is_protected(doc):
        return "This file is not protected: anyone can open and change it."
    can = allowed(doc)
    lines = ["This file is protected. " + ("It needs a password to open." if doc._password else
                                           "It opens without a password.")]
    lines += [f"{label}: {'allowed' if k in can else 'not allowed'}" for k, (label, _) in ACTIONS.items()]
    return "\n".join(lines)


def owner_password_ok(doc, password: str) -> bool:
    """True if `password` is the owner password of this protected document."""
    if not password:
        return False
    with fitz.open("pdf", doc._dump()) as copy:         # same encryption dictionary as the file
        return bool(copy.authenticate(password) & 4)


def _check_owner(doc, current: str):
    if is_protected(doc) and not owner_password_ok(doc, current or doc._owner_pw):
        raise PermissionError("That is not the owner password of this file. Changing or removing the protection needs it.")


def check(doc, user_pw: str, owner_pw: str, current: str = ""):
    """Raise for passwords that cannot be used."""
    _check_owner(doc, current)
    if not owner_pw:
        raise ValueError("Give an owner password. It is needed to change or remove the protection later.")
    if owner_pw == user_pw:
        raise ValueError("The owner password must differ from the password to open the file.")
    for p in (user_pw, owner_pw):
        if len(p.encode("utf-8")) > 127:
            raise ValueError("A password can be at most 127 bytes.")


def protect(doc, path, user_pw: str, owner_pw: str, actions, current: str = "", **save):
    """Save to `path` with AES-256 protection, and go on working on that file. Undo history is cleared, because an
    older step would bring back the old protection."""
    check(doc, user_pw, owner_pw, current)
    doc.save(path, encryption=fitz.PDF_ENCRYPT_AES_256, user_pw=user_pw, owner_pw=owner_pw, permissions=bits(actions), **save)
    doc._owner_pw = owner_pw


def unprotect(doc, path, current: str = "", **save):
    """Save to `path` without protection."""
    _check_owner(doc, current)
    doc.save(path, encryption=fitz.PDF_ENCRYPT_NONE, **save)
