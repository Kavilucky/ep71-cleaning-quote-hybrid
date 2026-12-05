"""Правила предварительной сметы выездной химчистки мебели (эпизод 71, пример). Без сети и базы: все проверяется test_core.py.

Модели расшифровывают голос, смотрят на фото и пишут черновик пояснения. Услугу, ткань, коэффициенты, сумму,
замечания и решение «можно ли отправить» считает только этот код и база. Модель ошибается, решает технолог.
"""
import json
import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

MAX_QTY = Decimal(10)
MAX_TEXT = 3900                      # запас до лимита сообщения Telegram
MAX_EXPLANATION = 600

DEFAULTS = {
    "chem_coef": "1.4",              # сложная вытяжка после бытовой химии: пример, замените на свой
    "sum_limit": "15000",
    "tech_for_all": True,            # по умолчанию каждая смета уходит клиенту только после кнопки технолога
}

# Запасной список, если таблица chemicals пуста. Основа слова, чтобы ловить падежи.
CHEM_WORDS = ["пятновыводител", "ваниш", "отбеливател", "белизн", "перекис", "уксус", "сод", "средством для посуды",
              "средство для посуды", "фейри", "порошк", "растворител", "ацетон", "спирт", "антипятин", "шампун", "мыл", "соль"]
# «не помогло» и подобное отрицанием не считается: ищем только отрицание самого действия
NOTHING = ("ничем не", "не чистил", "не терл", "не тер ", "не замывал", "не трогал", "ничего не делал", "ничего не лил",
           "не обрабатывал")
RISKY_GUESS = ("вискоз", "шелк", "бамбук", "ацетат", "купро")


def norm(text):
    s = str(text or "").lower().replace("ё", "е")
    s = re.sub(r"[^0-9a-zа-я]+", " ", s)
    return " ".join(s.split())


def clean(text, limit):
    return " ".join(str(text or "").split())[:limit]


def to_decimal(value):
    if value is None or isinstance(value, bool):
        return None
    s = str(value).strip().replace(" ", "").replace(" ", "")
    if re.fullmatch(r"\d+,\d{1,2}", s):
        s = s.replace(",", ".")
    if not re.fullmatch(r"\d+(\.\d+)?", s):
        return None                  # «1,234», «около 2», «2-3» неоднозначны
    try:
        return Decimal(s)
    except InvalidOperation:
        return None


def money(value):
    v = Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    s = f"{v:,.2f}".replace(",", " ").replace(".", ",")
    return s[:-3] if s.endswith(",00") else s


def _plain(value):
    return format(to_decimal(value).normalize(), "f")


def _json_object(response):
    m = re.search(r"\{.*\}", str(response or ""), re.S)
    if not m:
        return {}
    try:
        data = json.loads(m.group(0))
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def parse_draft(response):
    """Ответ модели по словам клиента: какая мебель, какое пятно, черновик пояснения."""
    data = _json_object(response)
    explanation = clean(data.get("explanation"), MAX_EXPLANATION)
    # малые модели иногда возвращают сам образец из задания: клиенту такое уходить не должно
    if len(explanation) < 15 or "предложения для клиента" in explanation.lower():
        explanation = ""
    item = clean(data.get("item"), 80)
    return {"item": item, "item_key": norm(item), "qty": data.get("qty"), "stain": clean(data.get("stain"), 80),
            "explanation": explanation}


def parse_vision(response):
    """Ответ модели по фото. Бирка считается читаемой только при явном true и непустом составе."""
    data = _json_object(response)
    composition = clean(data.get("composition"), 120)
    return {"fabric_guess": clean(data.get("fabric"), 40), "stain": clean(data.get("stain"), 80),
            "risk_guess": str(data.get("risk") or "").strip().lower() == "high",
            "tag": data.get("tag_readable") is True and bool(composition), "composition": composition}


def chemistry(text, words=None):
    """Что клиент сказал о прежней обработке: yes, no, unclear (и средство, и отрицание), unknown (не сказал)."""
    t = " " + norm(text) + " "
    found = []
    for w in (words or CHEM_WORDS):
        stem = norm(w)
        # основа ищется с начала слова, короткие основы не должны ловиться внутри других слов
        if stem and re.search(r"(?<= )" + re.escape(stem), t) and stem not in found:
            found.append(stem)
    denied = any(n in t for n in NOTHING)
    if found:
        return ("unclear" if denied else "yes"), found
    if denied:
        return "no", []
    if re.search(r" (тер|терла|терли|чистил|чистила|чистили|замывал|замывала|замывали|брызгал|брызгала|лил|лила|залил|залила) ", t):
        return "unclear", []
    return "unknown", []


def fabric_from_tag(photos, fabrics):
    """Ткань берется только из читаемой бирки и только при ровно одном совпадении. Из состава с рискованным волокном
    выбирается рискованная ткань: смесь с вискозой чистят как вискозу."""
    text = " " + norm(" ".join(p.get("composition", "") for p in photos if p.get("tag"))) + " "
    if not text.strip():
        return None
    hits = [f for f in fabrics or [] if any(re.search(r"(?<= )" + re.escape(norm(k)), text)
                                            for k in str(f.get("keys") or f.get("name") or "").split(",") if norm(k))]
    risky = [f for f in hits if f.get("risky")]
    chosen = risky or hits
    if len(chosen) != 1:
        return None
    return {**chosen[0], "source": "бирка"}


def line_total(quote, cfg=None):
    """Сумма только из цены услуги, количества и коэффициентов. Суммы от модели не принимаются."""
    cfg = {**DEFAULTS, **(cfg or {})}
    service, fabric = quote.get("service") or {}, quote.get("fabric") or {}
    price, coef = to_decimal(service.get("price")), to_decimal(fabric.get("coef"))
    qty = to_decimal(quote.get("qty"))
    if not price or price <= 0:
        raise ValueError("не выбрана услуга")
    if not coef or coef <= 0:
        raise ValueError("не задана ткань")
    if not qty or qty <= 0 or qty > MAX_QTY:
        raise ValueError("проверьте количество")
    chem = quote.get("chem")
    if chem not in ("yes", "no"):
        raise ValueError("не решено, обрабатывали ли пятно")
    value = price * qty * coef
    if chem == "yes":
        value *= Decimal(str(quote.get("chem_coef") or cfg["chem_coef"]))
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def problems(quote, cfg=None):
    """Что не дает посчитать и отправить смету."""
    out = []
    if not (quote.get("service") or {}).get("price"):
        out.append("не выбрана услуга: /item")
    if not (quote.get("fabric") or {}).get("coef"):
        out.append("ткань не определена по бирке: /fabric")
    if quote.get("chem") not in ("yes", "no"):
        out.append("не решено, обрабатывали ли пятно: /chem")
    if not out:
        try:
            line_total(quote, cfg)
        except ValueError as e:
            out.append(str(e))
    return out


def risks(quote, photos):
    """Причины, по которым обычный ценник не называется и смету обязан смотреть технолог. Настройками не отключаются."""
    out = []
    if not any(p.get("tag") for p in photos):
        out.append("нет читаемой бирки")
    fabric = quote.get("fabric") or {}
    if fabric.get("risky"):
        out.append(f"деликатная ткань: {fabric.get('name')}")
    guess = norm(" ".join(p.get("fabric_guess", "") for p in photos))
    if any(g in guess for g in RISKY_GUESS):
        out.append("по фото похоже на деликатную ткань")
    elif any(p.get("risk_guess") for p in photos):
        out.append("модель отметила риск для ткани")
    if quote.get("chem") == "yes":
        out.append("пятно уже обрабатывали химией")
    elif quote.get("chem") == "unclear":
        out.append("непонятно, чем обрабатывали пятно")
    elif quote.get("chem") != "no":
        out.append("клиент не сказал, чем обрабатывал пятно")
    return out


def flags_for(quote, photos, explanation, voice_text, error="", cfg=None):
    cfg = {**DEFAULTS, **(cfg or {})}
    flags = []
    if error:
        flags.append(f"разбор не удался: {error}")
    if not photos:
        flags.append("нет фото")
    if not str(voice_text or "").strip():
        flags.append("нет слов клиента: голос не расшифрован")
    flags += risks(quote, photos)
    if not str(explanation or "").strip():
        flags.append("нет пояснения для клиента: /text")
    elif re.search(r"₽|руб", explanation, re.I):
        flags.append("в тексте для клиента есть цена: проверьте или перепишите командой /text")
    if quote.get("note"):
        flags.append(quote["note"])
    flags += problems(quote, cfg)
    if not problems(quote, cfg) and line_total(quote, cfg) > Decimal(str(cfg["sum_limit"])):
        flags.append(f"сумма {money(line_total(quote, cfg))} ₽ выше порога {money(cfg['sum_limit'])} ₽")
    return flags


def assess(result, lookup, cfg=None):
    """Отчет для базы из ответа сервиса разбора и справочников."""
    cfg = {**DEFAULTS, **(cfg or {})}
    result, lookup = result or {}, lookup or {}
    photos = list(result.get("photos") or [])
    voice_text = result.get("voice_text") or ""
    error = clean(result.get("error"), 120)
    quote = {"item": result.get("item") or "", "stain": result.get("stain") or "", "service": None, "fabric": None,
             "qty": "1", "chem": "unknown", "chem_words": [], "chem_coef": str(cfg["chem_coef"]), "note": ""}
    matches = list(lookup.get("services") or [])
    if len(matches) == 1:
        quote["service"] = matches[0]
    elif len(matches) > 1:
        quote["note"] = "несколько услуг подходят: " + ", ".join(f"{m['code']} {m['name']}" for m in matches[:4])
    qty = to_decimal(result.get("qty"))
    if qty and 0 < qty <= MAX_QTY:
        quote["qty"] = str(qty)
    quote["fabric"] = fabric_from_tag(photos, lookup.get("fabrics"))
    quote["chem"], quote["chem_words"] = chemistry(voice_text, lookup.get("chemicals"))
    flags = flags_for(quote, photos, result.get("explanation"), voice_text, error, cfg)
    return {"quote": quote, "photos": photos, "voice_text": voice_text, "explanation": result.get("explanation") or "",
            "flags": flags, "risk": bool(risks(quote, photos)),
            # без технолога только если это явно включено и нет ни одного замечания, включая риски
            "auto": cfg["tech_for_all"] is False and not flags}


def can_send(state, cfg=None):
    quote = state.get("quote") or {}
    return not problems(quote, cfg) and bool(str(state.get("explanation") or "").strip())


def current_flags(state, cfg=None):
    """Замечания пересчитываются по тому, что в заявке сейчас: после правок технолога старые не остаются."""
    errors = [f for f in state.get("flags") or [] if str(f).startswith("разбор не удался")]
    return errors + flags_for(state.get("quote") or {}, state.get("photos") or [], state.get("explanation"),
                              state.get("voice_text"), "", cfg)


def calc_row(quote, cfg=None):
    cfg = {**DEFAULTS, **(cfg or {})}
    s, f = quote["service"], quote["fabric"]
    row = f"{s['name']} × {_plain(quote['qty'])}: {money(s['price'])} ₽, ткань «{f['name']}» × {_plain(f['coef'])}"
    if quote["chem"] == "yes":
        row += f", сложная вытяжка × {_plain(quote.get('chem_coef') or cfg['chem_coef'])}"
    return row


def client_text(state, cfg=None):
    quote = state.get("quote") or {}
    out = [f"Предварительная смета по заявке №{state.get('request_id')}", state.get("explanation", ""), "",
           calc_row(quote, cfg), f"Итого: {money(line_total(quote, cfg))} ₽"]
    if (quote.get("fabric") or {}).get("risky") or quote.get("chem") == "yes":
        out.append("Перед чисткой мастер сделает пробу в незаметном месте. Если проба покажет риск, чистку обсудим заново.")
    out.append("Это оценка по фото и вашим словам. Окончательно мастер проверяет ткань на месте.")
    return "\n".join(out)


def notice_text(state):
    """Первое сообщение клиенту после разбора. Цены здесь нет никогда."""
    quote, photos = state.get("quote") or {}, state.get("photos") or []
    out = [f"Заявка №{state.get('request_id')} принята."]
    reasons = risks(quote, photos)
    if reasons:
        out.append("Обычную цену сразу не называем: сначала заявку проверит технолог.")
        if not any(p.get("tag") for p in photos):
            out.append("Пришлите фото бирки с составом ткани (на мебели, чехле или в паспорте). Если бирки нет, так и напишите.")
        if quote.get("chem") in ("unknown", "unclear"):
            out.append("Напишите или наговорите, чем уже чистили пятно: названия средств или «ничем не чистили».")
        out.append("Перед чисткой мастер сделает пробу в незаметном месте. Пока не трите пятно и ничего на него не лейте.")
    else:
        out.append("Смету проверит технолог и пришлет сюда.")
    return "\n".join(out)


def preview_text(state, cfg=None):
    quote, rid = state.get("quote") or {}, state.get("request_id")
    chem = {"yes": "обрабатывали", "no": "не обрабатывали", "unclear": "непонятно", "unknown": "клиент не сказал"}
    out = [f"ЗАЯВКА №{rid}. Смета клиенту не отправлена.",
           "Слова клиента: " + (state.get("voice_text") or "не расшифрованы")[:700],
           f"Мебель: {quote.get('item') or 'не названа'}. Пятно: {quote.get('stain') or 'не названо'}.",
           f"Прежняя обработка: {chem.get(quote.get('chem'), 'не решено')}"
           + (f" ({', '.join(quote.get('chem_words') or [])})" if quote.get("chem_words") else ""),
           f"Услуга: {(quote.get('service') or {}).get('name') or 'не выбрана'}",
           f"Ткань: {(quote.get('fabric') or {}).get('name') or 'не определена'}"
           + (f" (источник: {quote['fabric'].get('source')})" if (quote.get("fabric") or {}).get("source") else "")]
    chemicals = (quote.get("fabric") or {}).get("chemistry")
    if chemicals:
        out.append(f"Допуски химии: {chemicals}")
    if not problems(quote, cfg):
        out += ["", "Что увидит клиент:", client_text(state, cfg)]
    flags = current_flags(state, cfg)
    out += ["", "Проверьте: " + ("; ".join(flags) if flags else "замечаний нет, но фото и цену все равно сверьте глазами"),
            f"Правки: /item {rid} КОД [КОЛ-ВО], /fabric {rid} КОД, /chem {rid} yes|no, /text {rid} ТЕКСТ"]
    return "\n".join(out)


def preview_keyboard(state, cfg=None):
    rid = state.get("request_id")
    rows = []
    if can_send(state, cfg):
        rows.append([{"text": "Отправить клиенту", "callback_data": f"m:send:{rid}"}])
    rows.append([{"text": "Запросить бирку", "callback_data": f"m:tag:{rid}"},
                 {"text": "Отклонить, позвоним", "callback_data": f"m:cancel:{rid}"}])
    return {"inline_keyboard": rows}


def client_keyboard(state):
    rid = state.get("request_id")
    return {"inline_keyboard": [[{"text": "Согласен на выезд", "callback_data": f"c:yes:{rid}"}],
                                [{"text": "Не сейчас", "callback_data": f"c:no:{rid}"}]]}


def split_text(text, limit=MAX_TEXT):
    parts, cur = [], ""
    for row in text.split("\n"):
        while len(row) > limit:
            if cur:
                parts.append(cur)
                cur = ""
            parts.append(row[:limit])
            row = row[limit:]
        if cur and len(cur) + 1 + len(row) > limit:
            parts.append(cur)
            cur = row
        else:
            cur = f"{cur}\n{row}" if cur else row
    if cur.strip():
        parts.append(cur)
    return parts


def _messages(chat_id, text, keyboard=None):
    out = [{"method": "sendMessage", "body": {"chat_id": chat_id, "text": p}} for p in split_text(text)]
    if keyboard and out:
        out[-1]["body"]["reply_markup"] = keyboard
    return out


def _photos(chat_id, state):
    out = []
    for i, p in enumerate(state.get("photos") or [], 1):
        if not p.get("file_id"):
            continue
        caption = f"Фото {i}, заявка №{state.get('request_id')}."
        if p.get("fabric_guess"):
            caption += f" Модель предполагает ткань: {p['fabric_guess']}."
        if p.get("tag"):
            caption += f" Читает на бирке: {p['composition']}."
        out.append({"method": "sendPhoto", "body": {"chat_id": chat_id, "photo": p["file_id"], "caption": caption[:1000]}})
    return out


def card(state, cfg=None):
    """Все исходящие сообщения по состоянию из базы."""
    cfg = {**DEFAULTS, **(cfg or {})}
    state = state or {}
    out = []
    for r in state.get("replies") or []:
        out += _messages(r["chat_id"], r["text"])
    event, rid = state.get("event"), state.get("request_id")
    staff, client = state.get("staff") or [], state.get("client_chat")
    if event == "preview":
        if state.get("notify") and client:
            out += _messages(client, notice_text(state))
        for m in staff:
            out += _photos(m, state)
            out += _messages(m, preview_text(state, cfg), preview_keyboard(state, cfg))
    elif event == "sent" and client:
        out += _messages(client, client_text(state, cfg), client_keyboard(state))
        for m in staff:
            out += _messages(m, f"Заявка №{rid}: смета отправлена клиенту, {money(line_total(state['quote'], cfg))} ₽.")
    elif event == "tag" and client:
        out += _messages(client, f"Заявка №{rid}: технологу нужно фото бирки с составом ткани. Если ее нет, напишите об этом.")
        for m in staff:
            out += _messages(m, f"Заявка №{rid}: просьба о бирке отправлена клиенту.")
    elif event in ("approved", "declined"):
        if client:
            out += _messages(client, "Согласие получили, согласуем время выезда." if event == "approved" else "Хорошо. Если решите вернуться, напишите.")
        word = "СОГЛАСЕН на выезд" if event == "approved" else "отказался"
        for m in staff:
            out += _messages(m, f"Заявка №{rid}: клиент {word}. Смета {money(line_total(state['quote'], cfg))} ₽.")
    elif event == "cancelled" and client:
        out += _messages(client, f"Заявка №{rid}: по фото смету не называем. Технолог свяжется с вами.")
        for m in staff:
            out += _messages(m, f"Заявка №{rid} закрыта без сметы. Свяжитесь с клиентом.")
    return out
