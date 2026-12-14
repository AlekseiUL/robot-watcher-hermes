"""Literal work questions and signed-in Watcher receipt readback. No model tools."""

from __future__ import annotations

from watcher_config import PROFILE
import re
import time

import voice_queue as queue
from voice_team import (
    ROSTER,
    _PRIVATE,
    _TASK_ID,
    _visible,
    find_members,
    current_team,
    match_members,
)

_PREFIX = re.compile(
    r"^(?:(?:ну|вот|а|и|тогда|окей|хорошо|давай|слушай|гермес|hermes|пожалуйста)[ ,.!]+)*"
)
_ASK = re.compile(
    r"^(?:спроси|уточни|узнай|поинтересуйся|задай(?: вопрос)?)"
    r"(?:[, ]+пожалуйста)?(?P<explicit>[, ]+у)?[ ,]+(?:агент[ау] )?(?P<body>.+)$"
)
_READ = re.compile(
    r"(?:(?:скажи|проверь|посмотри) )?(?:"
    r"(?:(?:что|как) (?:там )?)?(?:уже )?(?:ответил[аи]?|сказал[аи]?|написал[аи]?)"
    r"(?: ли)?(?: уже)?(?: (.+))?|"
    r"(?:(?:уже )?есть(?: ли)?(?: уже)? |пришел |получен |готов )?ответ(?: уже)?(?: от (.+))?|"
    r"(?:что )?(.+?) (?:уже )?(?:ответил[аи]?|дал[аи]? ответ)|"
    r"от (.+?) (?:уже )?есть ответ)"
)
_PERSONAL = re.compile(
    r"\b(?:я|меня|мне|мной|мо[йяеюи]|мое\w*|мои\w*|обо мне|себя|теб[яе]|твой|тво[яеию]\w*|"
    r"его личн\w*|ее личн\w*|родител\w*|мам\w*|пап[аеуы]|сын\w*|дочь|дочк\w*|дети|детей|"
    r"ребен\w*|детях|жен[аеуы]|муж[ауе]?|родн\w+|родств\w*|супруг\w*|семь\w*|семейн\w*|"
    r"квартир\w*|дом[аеу]?|врач\w*|лекарств\w*|рождени\w*|"
    r"личн\w*|персонал[ь]\w*|мисси\w*|самочу\w*|эмоци\w*|настроени\w*|привычк\w*|"
    r"отношени\w*|заработ\w*|доход\w*|расход\w*|кошел\w*|сбережен\w*|банк\w*|"
    r"адрес\w*|телефон\w*|почт\w*|переписк\w*|сообщени\w*|профил\w*|памят\w*|"
    r"документ\w*|парол\w*|ключ\w*|код\w*|доступ\w*|приват\w*|данны\w*|секрет\w*|"
    r"фамили\w*|отчеств\w*|паспорт\w*|логин\w*|аккаунт\w*|контакт\w*|телеграм\w*|telegram|"
    r"личк\w*|закрыт\w*|конфиденц\w*|папк\w*|геолокац\w*|чаты?|фот\w*|сним\w*)\b"
)
_WORK = re.compile(
    r"\b(?:проект|продукт|робот|выпуск|ролик|юту[бп]|видео|канал|пост|сценари|контент|"
    r"подкаст|дизайн|визуал|обложк|превью|монтаж|заголов|заставк|публикац|аудитори|"
    r"маркетинг|бренд|тем[ауые]|исследовани|первоисточник|материал|стать[ьяюеи]|"
    r"задач|план|работ|приоритет|команд|сервис|звук|озвучк|съемк|формат|презентаци|"
    r"стартап|прототип|гипотез|технологи|конкурент|обзор|интервью|нейросет|"
    r"сайт|приложени|релиз|развити|интеллект|агент|инструмент|подход|возможност|"
    r"идеи|идею|идея|тест|проверка|систем[аыуе]|исправлен|состояни|функци|риски|ошибк|"
    r"причин|вариант|перспектив|результат|предложени|стратеги|концепц|задержк|нагрузк|сервер|"
    r"книг|курс|обучени|текст|питч|эксперимент|модель|модел[ия]|эффект|конференци|"
    r"сейчас занят|сейчас делает|в порядке|youtube|watcher|hermes|гермес|ии\b)\w*"
)
_QUESTION = re.compile(
    r"^(?:что|зачем|почему|как\w*|когда|где|чем|сколько|кто|каков\w*|"
    r"в чем|о чем|по поводу|про|по|насколько|с чего|на что|над чем|из чего|на каком|к чему|в каком|"
    r"\w+ ли|готов\w* ли|можно ли|стоит ли|есть ли)\b"
)
_UNSAFE = re.compile(
    r"\b(?:не|нет|без|если|или|либо|потом|затем|вместо|повтори|игнор\w*|системн\w*|"
    r"инструкц\w*|промпт\w*|подключ\w*|запу\w*|удал\w*|загруз\w*|измени\w*|"
    r"скача\w*|прочит\w*|откро\w*|выполн\w*|исполн\w*|установ\w*|сохрани\w*|"
    r"отправ\w*|перешл\w*|опублик\w*|оплат\w*|куп\w*|перевед\w*|вылож\w*|"
    r"покажи\w*|сообщи\w*|свяж\w*|разошл\w*|передай\w*|поручи\w*|попроси\w*|"
    r"создай\w*|сделай\w*|напиши\w*|скажи\w*|расскажи\w*|проверь\w*|спроси\w*|"
    r"скопир\w*|подпиш\w*|размест\w*|опублику\w*|обойди|закажи|продай|обнови\w*|"
    r"файл\w*|скрипт\w*|терминал\w*|команду|программ\w*|командн\w*)\b"
)
_BAD_ANSWER = re.compile(
    r"http|www\.|\b(?:t_[0-9a-f]+|[a-z]+[-_.]+[a-z]+\.[a-z]+|token|bearer|api|ignore|"
    r"prompt|system|passphrase|sudo|ssh|bot|email|пин|секрет\w*|игнор\w*|инструкц\w*|"
    r"промпт\w*|выполни\w*|перешли|отправь|удали|переходи|скачай|попроси|поручи|"
    r"запусти|передай|напиши|продиктуй|открой|покажи|сохрани|купи|расскажи|введи)\b|"
    r"[<>@{}\[\]\\/`_=|$]|(?:\d[ .()\-]*){6,}|\b[a-z0-9-]{24,}\b",
    re.I,
)
_NO_PROOF = "Не смог подтвердить ответ исполнителя по этой карточке."
_NO_TASK = "В этом голосовом разговоре у меня нет такого поручения."
_CLARIFY = "Назови одного исполнителя и задай рабочий вопрос целиком. Пока ничего не передавал."


def personal(text):
    q = " ".join(text.casefold().replace("ё", "е").split())
    return bool(_PRIVATE.search(q) or _PERSONAL.search(q) or re.search(r"(?:\d[ .()\-]*){6,}", q))


def _question(text, team):
    text = re.sub(r"^пожалуйста[ ,]+", "", text)
    for match, uid in match_members(text, team):
        if match.start() == 0:
            rest = text[match.end() :].lstrip(", :")
            return uid, re.sub(r"^(?:пожалуйста|вопрос)[ ,:]+", "", rest)
    return None, ""


def _work_question(text, team):
    return (
        8 <= len(text) <= 220
        and re.fullmatch(r"[а-яa-z0-9 ,\-]+", text)
        and _QUESTION.search(text)
        and _WORK.search(text)
        and not _UNSAFE.search(text)
        and not find_members(text, team)
        and not re.search(
            r"\b(?!(?:youtube|hermes|smm|it|gpt|openai|watcher|github|ai|mac|mini|apple)\b)[a-z]",
            text,
        )
    )


def _waiting(item):
    return not item["seen"] and 0 <= time.time() - item["at"] <= 1800


def pending(request):
    """No Hermes imports, subprocesses, board connections or writes."""
    try:
        return queue.dispatch_enabled() and any(_waiting(item) for item in queue.cards(request))
    except (OSError, ValueError, TypeError, KeyError):
        return False


def _summary(text):
    if not isinstance(text, str) or len(text) > 3000:
        return None
    text = " ".join(text.split())
    if (
        not text
        or personal(text)
        or _BAD_ANSWER.search(text)
        or not re.fullmatch(r"[а-яА-ЯёЁa-zA-Z0-9 ,.*!?():%«»“”\"\'…—–+;-]+", text)
    ):
        return None
    text = text.replace("*", "").strip()
    if len(text) > 380:
        boundary = list(re.finditer(r"[.!?](?= )", text[:380]))
        if not boundary:
            return None
        text = text[: boundary[-1].end()]
    return text if re.search(r"[а-яА-ЯёЁa-zA-Z]", text) else None


def _answer(conn, item, team, home):
    from hermes_cli import kanban_db as kb, kanban_db_notify as notify

    tid, uid = item["id"], item["assignee"]
    if not _TASK_ID.fullmatch(tid):
        return _NO_PROOF, False, True
    card = kb.get_task(conn, tid)
    if (
        not card
        or card.id != tid
        or card.assignee != uid
        or card.created_by != PROFILE
        or queue.fingerprint(card) != item["stamp"]
        or not _visible(vars(card), card.title)
    ):
        return _NO_PROOF, False, True
    if card.status == "blocked":
        return "Карточка заблокирована. Подтверждённого ответа пока нет.", False, True
    subs = notify.list_notify_subs(conn, tid)
    if len(subs) != 1 or not queue.routed(subs[0], home):
        return _NO_PROOF, False, True
    if card.status in ("ready", "todo", "running", "scheduled", "review", "triage"):
        message = {
            "running": "Исполнитель работает над вопросом.",
            "review": "Результат на проверке.",
        }
        return (
            message.get(card.status, "Вопрос в очереди.") + " Подтверждённого ответа пока нет.",
            False,
            False,
        )
    if card.status != "done" or not card.completed_at or card.current_run_id is not None:
        return _NO_PROOF, False, True
    run = kb.latest_run(conn, tid)
    # Manual completion synthesizes a run and can copy the assignee's name.
    # A real dispatched attempt also has the ordered claim/spawn/completion events.
    # worker_pid is cleared by the reaper, so it is not a durable signal.
    if (
        not run
        or run.task_id != tid
        or run.profile != uid
        or run.status != "done"
        or run.outcome != "completed"
        or not run.claim_lock
        or run.error
        or not run.ended_at
        or not run.started_at
        or run.started_at > run.ended_at
        or not _visible(vars(run), "")
    ):
        return _NO_PROOF, False, True
    kinds = [
        row[0]
        for row in conn.execute(
            "SELECT kind FROM task_events WHERE task_id=? AND run_id=? "
            "AND kind IN ('claimed','spawned','completed') ORDER BY id",
            (tid, run.id),
        )
    ]
    if kinds != ["claimed", "spawned", "completed"]:
        return _NO_PROOF, False, True
    safe = _summary(run.summary)
    if not safe:
        return (
            "Карточка закрыта, но озвучить результат безопасно не могу. Проверь его в личном чате.",
            False,
            True,
        )
    return team[uid].split(",")[0] + " отвечает. " + safe, True, True


def _read(request, member=None, *, auto=False):
    if not queue.dispatch_enabled():
        return None if auto else _NO_PROOF
    with queue.locked():
        rows = queue.cards(request)
        targets = (
            [r for r in rows if _waiting(r)]
            if auto
            else [r for r in rows if member is None or r["assignee"] == member][-1:]
        )
        if not targets:
            return None if auto else _NO_TASK
        team = current_team(ROSTER)
        conf = queue.configuration()
        allowed = queue.recipients(team, conf)
        if not allowed:
            return None if auto else _NO_PROOF
        answer = None
        changed = False
        with queue.board() as conn:
            home = queue.confirmed_home(conn, conf)
            for item in targets:
                if item["assignee"] not in allowed:
                    if not auto:
                        return _NO_PROOF
                    continue
                msg, verified, terminal = _answer(conn, item, team, home)
                if terminal and not item["seen"]:
                    item["seen"] = True
                    changed = True
                if verified or not auto:
                    answer = msg
                    break
        if changed:
            queue.store_cards(request, rows)
        return answer if queue.live(request) else None


def poll_result(request):
    """Claim one new verified answer for automatic playback. Explicit reads can replay it."""
    try:
        return _read(request, auto=True) if pending(request) else None
    except Exception:
        return None


def consult(request, history=()):
    """Return a direct receipt or None. Past chat text can never authorize a new card."""
    text = " ".join(request["text"].casefold().replace("ё", "е").split())
    q = _PREFIX.sub("", text).strip(" ,.!?")
    ask = _ASK.fullmatch(q)
    if not ask:
        match = _READ.fullmatch(" ".join(q.replace(",", " ").split()))
        if not match:
            return None
        who = next((s for s in match.groups() if s), None)
        if who in ("он", "она", "они"):
            who = None
        member = current_team(ROSTER).aliases.get(who) if who else None
        if who and not member:
            return "consult", [], "Уточни, чей ответ проверить."
        try:
            result = _read(request, member)
        except Exception:
            result = None
        return "consult", [], result or _NO_PROOF
    team = current_team(ROSTER)
    member, question = _question(ask["body"], team)
    if not member and not ask["explicit"] and not q.startswith(("спроси", "задай вопрос")):
        # Leave unrelated requests such as «узнай в интернете» to their own route.
        return None
    # Remove the addressee-free request to read back a reply, never forward it as
    # part of the content or let it conceal a second instruction.
    question = re.sub(
        r"[, ]+и (?:скажи|верни|передай|озвучь|прочитай)(?: мне)? (?:его |ее )?ответ$", "", question
    )
    if personal(question if member else ask["body"]):
        return "consult", [], "Личные вопросы на общую доску не передаю. Никого не спрашивал."
    if not member or member == PROFILE or not _work_question(question, team):
        return "consult", [], _CLARIFY
    try:
        if member not in queue.recipients(team, queue.configuration()):
            return (
                "consult",
                [],
                "Не могу передать этому исполнителю вопрос через доску. Ничего не создавал.",
            )
        receipt = queue.handoff(
            request, team, member, "Кратко ответь на рабочий вопрос. " + question + "?"
        )
        return "handoff", [], receipt
    except Exception:
        return (
            "unconfirmed",
            [],
            "Не смог подтвердить передачу вопроса. Перед повтором проверь доску в личном чате.",
        )
