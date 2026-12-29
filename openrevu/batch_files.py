"""Names and safe writing for the batch tools. Qt-free."""
from __future__ import annotations

import os
import re
import uuid

PREFIX = ".openrevu-batch-"
_RESERVED = re.compile(r"(?i)^(con|prn|aux|nul|com\d|lpt\d)(\..*)?$")


def safe_name(text: str, fallback: str = "part", limit: int = 60) -> str:
    """A file name (without folder or extension) made from text that came from a PDF."""
    name = re.sub(r'[\x00-\x1f<>:"/\\|?*]+', " ", str(text))
    name = " ".join(name.split()).strip(" .")[:limit].strip(" .")
    if not name:
        return fallback
    return "_" + name if _RESERVED.match(name) else name


def unique(path: str, taken: set | None = None) -> str:
    """`path`, or `path` with a number, that neither exists nor was handed out already."""
    stem, ext = os.path.splitext(os.path.abspath(path))
    candidate, k = stem + ext, 1
    while os.path.lexists(candidate) or (taken is not None and os.path.normcase(candidate) in taken):
        k += 1
        candidate = f"{stem} ({k}){ext}"
    if taken is not None:
        taken.add(os.path.normcase(candidate))
    return candidate


def temp_beside(target: str, run: str = "") -> str:
    """A file name in the folder of `target` to build it under. `run` marks the files of one batch run."""
    ext = os.path.splitext(target)[1]
    return os.path.join(os.path.dirname(os.path.abspath(target)), f"{PREFIX}{run}{uuid.uuid4().hex[:12]}{ext}")


def sweep(folders, run: str) -> None:
    """Remove what a stopped run had not finished."""
    if not run:
        return
    for folder in set(folders):
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        for name in names:
            if name.startswith(PREFIX + run):
                try:
                    os.remove(os.path.join(folder, name))
                except OSError:
                    pass


def publish(temp: str, target: str) -> None:
    """Give a finished file its name. Never replaces an existing file."""
    if os.path.lexists(target):
        raise FileExistsError(f"{os.path.basename(target)} already exists")
    os.rename(temp, target)
