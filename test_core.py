"""Локальные проверки правил сметы. Запуск: python test_core.py

База, Ollama, faster-whisper и Telegram не участвуют: ответы моделей подставные.
"""
import os
from decimal import Decimal as D

import core
import service
import shop

passed = failed = 0


def ok(name, cond, extra=""):
    global passed, failed
    passed, failed = passed + bool(cond), failed + (not cond)
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  {extra}"))


HERE = os.path.dirname(os.path.abspath(__file__))
S = shop.read_rows(os.path.join(HERE, "price_sample.csv"), ("code", "name", "price", "synonyms"))
F = shop.read_rows(os.path.join(HERE, "fabrics_sample.csv"), ("code", "name", "keys", "coef", "risky", "chemistry"))
C = shop.read_rows(os.path.join(HERE, "chemicals_sample.csv"), ("word",))
services, synonyms, e1 = shop.parse_services(S)
fabrics, e2 = shop.parse_fabrics(F)
words, e3 = shop.parse_chemicals(C)
ok("образцы CSV загружаются без ошибок", not (e1 or e2 or e3) and len(services) == 4 and len(fabrics) == 4, e1 + e2 + e3)
bad = shop.parse_fabrics([{"code": "F-1", "name": "x", "keys": "a", "coef": "0", "risky": "yes", "chemistry": ""},
                          {"code": "F-2", "name": "y", "keys": "b", "coef": "1", "risky": "да", "chemistry": ""}])[1]
ok("плохой коэффициент и risky отклоняются", len(bad) == 2, bad)


def refs(item):
    return {"services": [{"code": c, "name": n, "price": p} for c, n, p in services if (core.norm(item), c) in synonyms],
            "fabrics": [{"code": c, "name": n, "keys": k, "coef": co, "risky": r, "chemistry": ch} for c, n, k, co, r, ch in fabrics],
            "chemicals": words}


ok("нормализация", core.norm("  Ваниш, и «ЁЛКА»! ") == "ваниш и елка")
ok("неоднозначные числа не принимаются", core.to_decimal("1,234") is None and core.to_decimal("2-3") is None and core.to_decimal("1,4") == D("1.4"))
d = core.parse_draft('ответ: {"item":"Диван двухместный","qty":1,"stain":"вино","explanation":"Вы рассказали о пятне вина на диване."}')
ok("разбор черновика модели", d["item_key"] == "диван двухместный" and d["stain"] == "вино", d)
ok("образец из задания вместо пояснения отбрасывается", core.parse_draft('{"explanation":"два простых предложения для клиента"}')["explanation"] == "")
ok("мусор вместо JSON", core.parse_draft("не знаю")["item"] == "")
ok("бирка читаема только при true и составе", core.parse_vision('{"tag_readable":true,"composition":""}')["tag"] is False
   and core.parse_vision('{"tag_readable":"true","composition":"polyester"}')["tag"] is False
   and core.parse_vision('{"tag_readable":true,"composition":"100% polyester"}')["tag"] is True)

chem = lambda t: core.chemistry(t, words)[0]
ok("средство названо", chem("Пролила вино, залила пятновыводителем и потерла") == "yes")
ok("падежи средств", chem("посыпала солью") == "yes" and chem("брызнула Ванишем") == "yes" and chem("залила белизной") == "yes")
ok("ничем не чистили", chem("пролили кофе, ничем не чистили") == "no")
ok("отрицание и средство вместе: решает человек", chem("пятновыводителем не лила, не терла") == "unclear")
ok("терли неизвестно чем: решает человек", chem("мы его терли тряпкой") == "unclear")
ok("не сказал", chem("на диване пятно от вина") == "unknown")
ok("основа не ловится внутри слова", chem("в гостиной стоит комод, посидели") == "unknown", core.chemistry("посидели", words))

tag = lambda comp: core.fabric_from_tag([{"tag": True, "composition": comp}], refs("диван")["fabrics"])
ok("ткань по бирке", tag("100% polyester")["code"] == "F-ROG" and tag("100% polyester")["source"] == "бирка")
ok("смесь с вискозой считается вискозой", tag("60% вискоза, 40% полиэстер")["code"] == "F-VIS")
ok("незнакомый состав: ткань не выбирается", tag("100% лен") is None)
ok("без читаемой бирки ткань не выбирается", core.fabric_from_tag([{"tag": False, "composition": "polyester"}], refs("диван")["fabrics"]) is None)

PHOTO_OK = {"file_id": "A", "fabric_guess": "рогожка", "tag": True, "composition": "100% полиэстер", "risk_guess": False}
base = {"item": "диван", "item_key": "диван", "qty": 1, "stain": "кофе", "voice_text": "Пролили кофе на диван, ничем не чистили.",
        "explanation": "Вы рассказали о пятне кофе на диване, ничем его не обрабатывали.", "photos": [PHOTO_OK]}
a = core.assess(base, refs("диван"))
ok("простая заявка считается кодом", core.line_total(a["quote"]) == D("4500.00") and not a["risk"] and a["flags"] == [], a["flags"])
ok("по умолчанию клиенту без технолога не уходит", a["auto"] is False)
ok("автоотправка только при явном выключении и без замечаний", core.assess(base, refs("диван"), {"tech_for_all": False})["auto"] is True)

risky = {**base, "voice_text": "Пролила вино, залила пятновыводителем и потерла.",
         "photos": [{"file_id": "B", "fabric_guess": "похоже на вискозу", "tag": False, "composition": "", "risk_guess": True}]}
r = core.assess(risky, refs("диван"), {"tech_for_all": False})
ok("риск: без бирки смета не считается и не уходит", r["auto"] is False and r["risk"] and core.problems(r["quote"]), r["flags"])
state = {"request_id": 7, "quote": r["quote"], "photos": r["photos"], "explanation": r["explanation"], "voice_text": r["voice_text"],
         "client_chat": 100, "staff": [200], "event": "preview", "notify": True}
notice = core.notice_text(state)
ok("первое сообщение клиенту без цены", "₽" not in notice and "4 500" not in notice, notice)
ok("просит бирку и предупреждает о пробе", "бирки" in notice and "незаметном месте" in notice, notice)
m = core.card(state)
to_client = [x for x in m if x["body"]["chat_id"] == 100]
ok("клиенту только уведомление, без сметы и кнопок", len(to_client) == 1 and "reply_markup" not in to_client[0]["body"] and "Итого" not in to_client[0]["body"]["text"])
kb = [b["callback_data"] for row in core.preview_keyboard(state)["inline_keyboard"] for b in row]
ok("у технолога нет кнопки отправки, пока не посчитано", "m:send:7" not in kb and "m:tag:7" in kb, kb)
ok("повторный разбор не шлет уведомление заново", not [x for x in core.card({**state, "notify": False}) if x["body"]["chat_id"] == 100])
fixed = {**state, "quote": {**r["quote"], "fabric": {**refs("x")["fabrics"][2], "source": "технолог"}}}
ok("после ткани сумма: 4500 × 1,8 × 1,4", core.line_total(fixed["quote"]) == D("11340.00"), core.problems(fixed["quote"]))
kb = [b["callback_data"] for row in core.preview_keyboard(fixed)["inline_keyboard"] for b in row]
ok("кнопка отправки появилась", "m:send:7" in kb)
text = core.client_text(fixed)
ok("в смете проба и оговорка об оценке", "11 340 ₽" in text and "пробу в незаметном месте" in text and "оценка по фото" in text, text)
ok("замечания пересчитаны после правки", not any("/fabric" in f for f in core.current_flags(fixed)) and any("деликатная" in f for f in core.current_flags(fixed)))
sent = core.card({**fixed, "event": "sent"})
ok("отправленная смета с двумя кнопками", sent[0]["body"]["chat_id"] == 100 and len(sent[0]["body"]["reply_markup"]["inline_keyboard"]) == 2)
ok("деликатная ткань по бирке не уходит без технолога", core.assess({**base, "photos": [{**PHOTO_OK, "composition": "вискоза"}]}, refs("диван"), {"tech_for_all": False})["auto"] is False)
ok("химия не названа: смета не считается", core.problems(core.assess({**base, "voice_text": "пятно на диване"}, refs("диван"))["quote"]))
ok("неизвестная мебель: услуга не выбирается", core.assess({**base, "item_key": "пуфик"}, refs("пуфик"))["quote"]["service"] is None)
ok("цена от модели в тексте видна технологу", any("есть цена" in f for f in core.assess({**base, "explanation": "Чистка будет стоить 3000 рублей, приедем."}, refs("диван"))["flags"]))
ok("сумма выше порога: замечание и без автоотправки", core.assess({**base, "qty": 5}, refs("диван"), {"tech_for_all": False})["auto"] is False)
ok("без строк замечания есть всегда", core.assess({}, {})["flags"] and core.assess({}, {})["auto"] is False)
for ev in ("tag", "cancelled", "approved", "declined"):
    out = core.card({**fixed, "event": ev})
    ok(f"сообщения события {ev}", {x["body"]["chat_id"] for x in out} == {100, 200}, out)
ok("событие none шлет только ответы", len(core.card({"event": "none", "replies": [{"chat_id": 1, "text": "ok"}]})) == 1)
long = core.split_text("строка\n" * 2000)
ok("длинный текст режется по лимиту", len(long) > 1 and all(len(p) <= core.MAX_TEXT for p in long))


def model_ok(prompt, name, image=None):
    if image is not None:
        return '{"fabric":"рогожка","risk":"low","tag_readable":true,"composition":"100% polyester"}'
    return '{"item":"диван","qty":1,"stain":"кофе","explanation":"Вы рассказали о пятне кофе на диване."}'


res = service.analyze({"id": 1, "photos": [{"file_id": "p"}], "voices": ["v"], "notes": "ничем не чистили"},
                      fetch=lambda f: b"x", listen=lambda d: "пролили кофе на диван", model=model_ok)
ok("сервис собирает разбор", res["error"] == "" and res["item_key"] == "диван" and "ничем не чистили" in res["voice_text"], res)


def boom(*a, **k):
    raise OSError("сеть")


res = service.analyze({"id": 2, "photos": [{"file_id": "p"}], "voices": ["v"]}, fetch=boom, listen=boom, model=boom)
a2 = core.assess(res, refs(""), {"tech_for_all": False})
ok("сбой моделей не отправляет ничего клиенту", "разбор не удался" in a2["flags"][0] and a2["auto"] is False and res["photos"][0]["risk_guess"], res)
os.environ["TECH_FOR_ALL"] = "flase"
ok("опечатка в настройке оставляет технолога", service.config()["tech_for_all"] is True)

print(f"\n{passed}/{passed + failed}")
raise SystemExit(1 if failed else 0)
