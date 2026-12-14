"""Bounded, read-only lookup of explicitly published Markdown originals."""

from __future__ import annotations

from pathlib import Path
import json
import re

from watcher_config import WORKSPACE

_SLUG = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
_SECRET = re.compile(
    r"(?i)\b(?:парол\w*|токен\w*|password|passphrase|bearer|secret|api[ _-]?key|"
    r"код (?:доступа|подтверждения|из смс)|закрытый ключ|номер (?:карты|паспорта))\b|"
    r"\b(?:sk-|ghp_|github_pat_|AIza)[\w-]{12,}|(?:\d[ -]?){10,}|[A-Za-z0-9/+=_-]{34,}|\.env\b"
)
_IGNORE = set(
    "гермес что как где когда про какой какая какие наша есть нас тебе меня это мне мои "
    "скажи покажи назови расскажи папка посмотри найди проект проекту проекта проекте".split()
)


def clean(text):
    text = re.sub(r"!?\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"https?://\S+|/(?:Users|home|private)/\S+|<[^>]+>", "", text)
    return "\n".join(s.strip() for s in text.splitlines() if s.strip() and not _SECRET.search(s))


def _norm(text):
    return " ".join(text.casefold().replace("ё", "е").split())


def _approved(path: Path):
    """Path must consist exclusively of real, non-hidden workspace children."""
    try:
        parts = path.relative_to(WORKSPACE).parts
        here = WORKSPACE
        for part in parts:
            here /= part
            if part.startswith(".") or here.is_symlink():
                return False
        return path.resolve(strict=True).is_relative_to(WORKSPACE)
    except (OSError, RuntimeError, ValueError):
        return False


def _children(path, limit):
    if not _approved(path) or not path.is_dir():
        return []
    try:
        entries = []
        for entry in path.iterdir():
            if not entry.name.startswith(".") and not entry.is_symlink():
                entries.append(entry)
                if len(entries) >= limit:
                    break
        return sorted(entries)
    except OSError:
        return []


def read_note(path: Path, *, preview=False):
    if path.suffix != ".md" or not _approved(path) or not path.is_file():
        return ""
    try:
        if path.stat().st_size > 65536:
            return ""
        with path.open("rb") as stream:
            data = stream.read(4096 if preview else 65537)
            if preview and len(data) == 4096 and not data.endswith(b"\n"):
                # A title is short. Never pass a split UTF-8 character to the decoder.
                data = data.rpartition(b"\n")[0]
        if len(data) > 65536 or b"\0" in data:
            return ""
        return clean(data.decode("utf-8"))
    except (OSError, UnicodeError):
        return ""


def search_notes(query, folder, *, limit=3):
    if _SECRET.search(query):
        return []
    tokens = set(re.findall("[а-яa-z0-9]{3,}", _norm(query))) - _IGNORE
    if not tokens:
        return []
    results = []
    for path in _children(folder, 64):
        body = read_note(path)
        if not body or _SECRET.search(path.stem):
            continue
        # Return short, relevant excerpts with the note name for attribution.
        lines = body.splitlines()
        scores = [sum(t in line for t in tokens) for line in map(_norm, lines)]
        best = max(scores)
        if best:
            start = scores.index(best)
            results.append(
                (best, {"source": path.name, "text": "\n".join(lines[start : start + 4])[:800]})
            )
    return [item for _, item in sorted(results, key=lambda pair: -pair[0])[:limit]]


def _projects(owner=False):
    for scope in ("shared", "owner") if owner else ("shared",):
        base = WORKSPACE if scope == "shared" else WORKSPACE / "owner"
        for directory in _children(base / "projects", 64):
            if not _SLUG.fullmatch(directory.name) or not directory.is_dir():
                continue
            body = read_note(directory / "README.md", preview=True)
            if body:
                title = next(
                    (s[2:].strip()[:96] for s in body.splitlines() if s.startswith("# ")), ""
                )
                entry = dict(id=directory.name, title=title or directory.name, scope=scope)
                yield entry, directory


def _aliases(directory):
    """Optional literal forms for irregular names. An alias never supplies a path."""
    path = directory / "aliases.json"
    try:
        if not _approved(path) or not path.is_file() or path.stat().st_size > 4096:
            return ()
        with path.open("rb") as stream:
            data = stream.read(4097)
        values = json.loads(data) if len(data) <= 4096 else None
        if isinstance(values, list) and len(values) <= 16:
            return tuple(
                _norm(v)
                for v in values
                if isinstance(v, str)
                and re.fullmatch(r"[\w][\w -]{2,95}", v)
                and not _SECRET.search(v)
            )
    except (OSError, UnicodeError, ValueError, RecursionError):
        pass
    return ()


def _forms(title):
    """Common singular cases of one Russian noun. No prefix or fuzzy matching."""
    name = _norm(title)
    if not re.fullmatch(r"[а-я]{5,48}", name):
        return ()
    if name.endswith("ия"):
        return tuple(name[:-1] + suffix for suffix in ("и", "ю", "ей", "ею"))
    if name.endswith("а"):
        suffixes = ("е", "у", "ой", "ою", "и" if name[-2] in "гкхжчшщ" else "ы")
    elif name.endswith("я"):
        suffixes = ("е", "ю", "ей", "ею", "и")
    elif name[-1] in "бвгджзклмнпрстфхцчшщ":
        return tuple(name + suffix for suffix in ("а", "у", "е", "ом"))
    else:
        return ()
    return tuple(name[:-1] + suffix for suffix in suffixes)


def _matches(q, *, owner=False):
    q = _norm(q)
    for entry, directory in _projects(owner):
        phrases = [entry["id"], entry["title"], *_aliases(directory)]
        # Inflection is for direct project/topic questions, never a general stem search.
        if re.search(r"\b(?:проект[а-я]*|об|о|по|про|для|из|у|в|с|к|насчет)\b", q):
            phrases.extend(_forms(entry["title"]))
        for phrase in phrases:
            if re.search(r"(?<![\w-])" + re.escape(_norm(phrase)) + r"(?![\w-])", q):
                yield entry, directory
                break


def project_ids(q):
    return [entry["id"] for entry, _ in _matches(q)]


def project_id(q):
    matches = list(_matches(q))
    return matches[0][0]["id"] if len(matches) == 1 else None


def is_project_query(q):
    return bool(re.search(r"\b(?:проект[а-яё]*|projects?)\b", _norm(q)))


def project_catalog(*, owner=False):
    entries = [entry for entry, _ in _projects(owner)]
    return {"status": "catalog" if entries else "unavailable", "projects": entries}


def project_lookup(q, *, owner=False):
    matches = list(_matches(q, owner=owner))
    if len(matches) != 1:
        return {
            "status": "clarify" if matches else "unavailable",
            "matches": [item for item, _ in matches],
        }
    entry, directory = matches[0]
    body = read_note(directory / "README.md")
    if not body:
        return {"status": "unavailable", "matches": []}
    notes = [item for item in search_notes(q, directory) if item["source"] != "README.md"]
    return {
        "status": "verified",
        "project": entry,
        "source": "README.md",
        "text": body[:3000],
        "truncated": len(body) > 3000,
        "notes": notes,
    }


def project_context(q):
    return project_lookup(q)
