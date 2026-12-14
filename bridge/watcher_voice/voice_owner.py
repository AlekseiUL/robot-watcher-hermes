"""Personal notes and opt-in history for an active, verified Hermes profile."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import re

from watcher_config import PROFILE, PROFILE_HOME, WORKSPACE, flag
from voice_projects import _SECRET, clean, read_note, search_notes


_PERSON = re.compile(
    r"\b(?:моя|мои|мо[еийю]|мое\w*|мои\w*|обо мне|про меня|я|мне|меня|мной|"
    r"личн\w*)\b"
)
_THEME = re.compile(
    r"мисси[яиюе]|цел[ьиьея]|приоритет|долгосрочн|ориентир|икигай|предпочтени|вектор|"
    r"биограф|семь[яиюе]|живу|родил|работа[юл]|привыч|професси|увлечени|опыт|резюме|"
    r"внж|гражданств|имя\b|фамили|аудитори|нравит|сколько (?:мне )?лет|занимаюсь|о себе|какой я|"
    r"план[ыа] |главное|фокус|интерес[ыу]|профиль|родом|зовут|выбрал|кем |хочу|мечта|сильн\w+ сторон"
)
_ASK = re.compile(
    r"\b(?:спроси|узнай у|уточни у|передай|задай вопрос|попроси|поинтересуйся|поручи|свяжись)\b"
)
_DM = re.compile(
    r"(?:в телеграм\w*|в telegram|из телеграм\w*|в (?:нашем )?чате|в (?:нашей )?переписке|ты (?:мне )?писал|я (?:тебе )?писал)"
)
_RECALL = re.compile(
    r"говорил|писал|обсужд|вспомн|решили|найди|поищи|договорил|како[ей]|что (?:я|ты|мы)|про что|о ч[её]м"
)


def trusted(request):
    """Verify both the current voice session and the Hermes runtime identity."""
    from voice_queue import live

    if not live(request):
        return False
    try:
        from hermes_constants import get_hermes_home, profile_name_for_home

        home = get_hermes_home()
        return profile_name_for_home(home) == PROFILE and Path(home).resolve(
            strict=True
        ) == PROFILE_HOME.resolve(strict=True)
    except (ImportError, OSError, RuntimeError, TypeError, ValueError):
        return False


def index(query, *, owner_only=False, shared_only=False):
    if owner_only and shared_only:
        return []
    # Shared is the default. Personal files require an explicit owner query.
    return search_notes(query, WORKSPACE / ("owner" if owner_only else "memory"))


def personal_query(q):
    if re.search(r"обо мне|про меня|кто я\b|личн\w* (?:памят|раздел|папк|карт)", q):
        return True
    if re.search(r"мисси[яиюе]", q) and not re.search(
        r"компани|организац|команд|проект|бренд|фильм|игр[ыае]", q
    ):
        return True
    return bool(_PERSON.search(q) and _THEME.search(q) and not re.search(r"\bпроект", q))


def mission(q):
    if _SECRET.search(q):
        return None
    lines = read_note(WORKSPACE / "owner" / "mission.md").splitlines()
    text = next((line for line in lines if not line.startswith(("#", "---", "~~~", chr(96)))), None)
    return text if text and len(text) <= 420 else None


def owner_context(q):
    if _SECRET.search(q):
        return []
    docs = index(q, owner_only=True)
    primary = "mission.md" if re.search(r"мисси", q, re.I) else "profile.md"
    if not any(row["source"] == primary for row in docs):
        body = read_note(WORKSPACE / "owner" / primary)
        if body:
            docs.insert(0, {"source": primary, "text": body[:1400]})
    return docs[:3]


def recall_query(q):
    return _DM.search(q) and _RECALL.search(q)


def recall(query):
    """Scoped human/assistant snippets from the verified owner DM. No tool logs or other profiles."""
    if not flag("WATCHER_ENABLE_TELEGRAM"):
        return []
    from persistence_assembly import open_persistence_reader
    from voice_queue import dm, configuration

    user = dm(configuration())
    if _SECRET.search(query):
        return []
    tokens = [
        word
        for word in re.findall("[а-яёa-z0-9]{3,}", query.lower())
        if word
        not in (
            "что",
            "где",
            "это",
            "про",
            "мне",
            "гермес",
            "нашем",
            "чат",
            "чате",
            "писал",
            "тебе",
            "говорили",
            "решили",
            "обсуждали",
            "вспомни",
            "найди",
            "поищи",
            "скажи",
            "переписке",
            "когда",
            "вчера",
            "сегодня",
            "расскажи",
            "нашу",
            "нашей",
            "какой",
            "какие",
        )
        and not word.startswith(("телеграм", "telegram"))
    ]
    if not tokens:
        return []
    query = " OR ".join('"' + t[:18] + '"*' for t in tokens[-5:])
    docs = []
    with open_persistence_reader(PROFILE_HOME) as reader:
        hits = reader.search.search_messages(
            query=query,
            source_filter=["telegram"],
            role_filter=["user", "assistant"],
            limit=18,
            fields=("id", "session_id", "role", "snippet", "timestamp", "source"),
        )
        for hit in hits:
            meta = reader.sessions.get(hit.session_id)
            if (
                hit.role not in ("user", "assistant")
                or not meta
                or meta.source != "telegram"
                or meta.chat_type not in ("dm", "private")
                or str(meta.chat_id) != user
                or (meta.user_id and str(meta.user_id) != user)
            ):
                continue
            snippet = clean(hit.snippet or "")
            if snippet:
                docs.append(
                    {
                        "source": "личный диалог с помощником",
                        "author": hit.role,
                        "date": datetime.fromtimestamp(hit.timestamp).date().isoformat(),
                        "text": snippet[:500],
                    }
                )
            if len(docs) >= 4:
                break
    return docs


def select_owner(q):
    if _ASK.search(q) and not re.search(r"мисси|\b(?:личн\w*|я|мо[йиеюя]\w*|мне|меня|мной)\b", q):
        return None
    if recall_query(q):
        try:
            docs = recall(q)
        except Exception:
            docs = []
        return "owner", docs, None
    if not personal_query(q):
        return None
    if re.search(r"мисси[яиюе]", q) and not re.search(
        r"сравни|как |почему|объясни|помоги|предложи|связ[ьа]|отлич|влияет|совет", q
    ):
        return "owner", [], mission(q)
    docs = owner_context(q)
    if _ASK.search(q):
        docs.insert(
            0,
            {"ограничение": "Коллеге не посылали. Это данные из личных источников. Скажи об этом."},
        )
    return "owner", docs, None
