"""Cryptographic PDF signatures (optional: pip install openrevu[sign])."""
from __future__ import annotations


def _need():
    try:
        from pyhanko.sign import signers  # noqa: F401
    except ImportError as e:  # pragma: no cover
        raise RuntimeError("digital signatures need pyhanko: pip install pyhanko") from e


# What a certifying signature still allows (DocMDP levels 1 to 3).
CERTIFY = {"none": "no changes", "forms": "filling in forms and signing",
           "comments": "filling in forms, signing and comments"}


def _certification(reader):
    """The level (1 to 3) of the file's certifying signature, its signature object reference, or (None, None)."""
    for s in reader.embedded_signatures:
        perms = reader.root.get("/Perms")
        if perms is not None and "/DocMDP" in perms and perms.raw_get("/DocMDP") == s.sig_field.raw_get("/V"):
            return int(s.docmdp_level.value), s.sig_field.raw_get("/V")
    return None, None


def sign_pdf(in_path, out_path, p12_path, passphrase, reason="", location="", field="Signature1",
             page=0, box=(40, 40, 240, 100), certify=None):
    """Add a visible PKCS#12-based signature field and sign. The input must be saved (not in memory).

    certify: None, or one of CERTIFY, which makes it the certifying (DocMDP) signature; only the first signature of
    a document can be one. A certified document is signed in an empty signature field it already has, or else
    without a picture on the page: a new field on the page would break the certification."""
    _need()
    from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter
    from pyhanko.pdf_utils.reader import PdfFileReader
    from pyhanko.sign import fields, signers

    if certify is not None and certify not in CERTIFY:
        raise ValueError(f"certify is one of {tuple(CERTIFY)}")
    signer = signers.SimpleSigner.load_pkcs12(p12_path, passphrase=passphrase.encode())
    if signer is None:
        raise ValueError("could not load the PKCS#12 file (wrong passphrase?)")
    with open(in_path, "rb") as f:
        reader = PdfFileReader(f)
        if certify and reader.embedded_signatures:
            raise ValueError("This document is already signed. Only the first signature can certify it.")
        level = _certification(reader)[0]
        if level == 1:
            raise ValueError("This document is certified with no changes allowed, so it cannot be signed again.")
        found = {name: value for name, value, _ in fields.enumerate_sig_fields(reader)}
        empty = [name for name, value in found.items() if value is None]
        n = 1
        while field in found and not (level and field in empty):     # a new field needs a name that is free
            n, field = n + 1, f"Signature{n + 1}"
        f.seek(0)
        w = IncrementalPdfFileWriter(f)
        if level and empty:
            field = field if field in empty else empty[0]
        else:
            spec = fields.SigFieldSpec(field) if level else fields.SigFieldSpec(field, on_page=page, box=box)
            fields.append_signature_field(w, spec)
        extra = {}
        if certify:
            extra = {"certify": True, "docmdp_permissions": {"none": fields.MDPPerm.NO_CHANGES,
                                                             "forms": fields.MDPPerm.FILL_FORMS,
                                                             "comments": fields.MDPPerm.ANNOTATE}[certify]}
        meta = signers.PdfSignatureMetadata(field_name=field, reason=reason or None, location=location or None, **extra)
        with open(out_path, "wb") as out:
            signers.sign_pdf(w, meta, signer=signer, output=out)
    return out_path


def list_signatures(path):
    """[(field_name, signer_common_name, intact, covers_whole_file)] — integrity only, no trust validation."""
    _need()
    from pyhanko.pdf_utils.reader import PdfFileReader
    from pyhanko.sign.validation import validate_pdf_signature
    from pyhanko_certvalidator import ValidationContext

    out = []
    with open(path, "rb") as f:
        r = PdfFileReader(f)
        for s in r.embedded_signatures:
            st = validate_pdf_signature(s, ValidationContext(allow_fetching=False))
            out.append((s.field_name, s.signer_cert.subject.native.get("common_name", ""), st.intact, st.coverage.name == "ENTIRE_FILE"))
    return out


def verify_signatures(path, trust_roots=()):
    """Full verification. trust_roots: PEM/DER certificate files you trust (e.g. your CA or the signer's own cert).

    Returns a list of dicts: field, signer, intact (bytes unmodified since signing), valid (cryptographically
    correct), trusted (chains to one of trust_roots), whole_file (nothing appended after signing), summary,
    verdict_ok (all of the above — use this, not `intact` or `trusted` alone).

    Also certified (None, or the level of this certifying signature, 1 to 3: see CERTIFY) and, for a certifying
    signature, changes: "none" (nothing added since), "allowed", "not allowed" (or not recognised as allowed) or
    "unchecked" (the checker cannot judge comments, level 3)."""
    _need()
    from pyhanko.keys import load_cert_from_pemder
    from pyhanko.pdf_utils.reader import PdfFileReader
    from pyhanko.sign.validation import validate_pdf_signature
    from pyhanko_certvalidator import ValidationContext

    roots = [load_cert_from_pemder(p) for p in trust_roots]
    out = []
    with open(path, "rb") as f:
        reader = PdfFileReader(f)
        level, certifying = _certification(reader)
        for s in reader.embedded_signatures:
            vc = ValidationContext(trust_roots=roots, allow_fetching=False)
            st = validate_pdf_signature(s, vc)
            whole = st.coverage.name == "ENTIRE_FILE" and st.modification_level.name == "NONE" \
                if hasattr(st, "modification_level") and st.modification_level is not None else st.coverage.name == "ENTIRE_FILE"
            certified = level if level and s.sig_field.raw_get("/V") == certifying else None
            changes = None
            if certified:
                changes = "none" if whole else "allowed" if st.docmdp_ok else \
                    "unchecked" if certified == 3 else "not allowed"
            out.append({
                "certified": certified, "changes": changes,
                "field": s.field_name,
                "signer": s.signer_cert.subject.native.get("common_name", ""),
                "intact": bool(st.intact), "valid": bool(st.valid), "trusted": bool(st.trusted),
                "whole_file": whole, "summary": st.summary(),
                # the only flag to rely on: signed bytes intact, cryptographically valid, chains to a root you
                # supplied, AND nothing (e.g. an incremental edit) was added after signing
                "verdict_ok": bool(st.intact and st.valid and st.trusted and whole),
            })
    return out


def describe(s) -> str:
    """One line about a result of verify_signatures."""
    if s["verdict_ok"]:
        verdict = "VALID and TRUSTED"
    else:
        since = "unchanged since signing" if s["whole_file"] else \
            "changed afterwards as the certification allows" if s["changes"] == "allowed" else "EDITED AFTER SIGNING"
        verdict = (f"NOT VERIFIED ({'intact' if s['intact'] else 'MODIFIED'}, "
                   f"{'trusted' if s['trusted'] else 'untrusted'}, {since})")
        if s["changes"] == "allowed" and s["intact"] and s["valid"] and s["trusted"]:
            verdict = "VALID and TRUSTED"                   # the lines below say what changed
    line = f"{s['field']}: {s['signer']} — {verdict}"
    if s["certified"]:
        later = {"none": "Nothing was changed afterwards.", "allowed": "Changed afterwards, as the certification allows.",
                 "not allowed": "LATER CHANGES ARE NOT ALLOWED (or not recognised).",
                 "unchecked": "Later changes cannot be checked at this level."}[s["changes"]]
        line += f"\n    Certified, allowing {list(CERTIFY.values())[s['certified'] - 1]}.\n    {later}"
    return line
