"""Загрузка прайса услуг, тканей и словаря бытовой химии (эпизод 71, пример).

Внутри compose, из папки набора:
  docker compose run --rm -v "$PWD:/data:ro" estimator python shop.py load /data/price_sample.csv /data/fabrics_sample.csv /data/chemicals_sample.csv
CSV: UTF-8, разделитель «;».
  Услуги: code;name;price;synonyms (синонимы через запятую: так клиент называет мебель).
  Ткани:  code;name;keys;coef;risky;chemistry (keys: как волокно пишут на бирке, через запятую; risky: yes или no).
  Химия:  word (основа слова, например «пятновыводител»).
"""
import csv
import os
import re
import sys

import core

CODE = r"[A-Za-z0-9._-]{1,40}"


def read_rows(path, columns):
    with open(path, encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f, delimiter=";")
        missing = [c for c in columns if c not in (reader.fieldnames or [])]
        if missing:
            raise SystemExit(f"{path}: нет колонок {', '.join(missing)}")
        return [{c: (row.get(c) or "").strip() for c in columns} for row in reader]


def parse_services(rows):
    good, synonyms, errors, seen = [], set(), [], set()
    for n, r in enumerate(rows, 2):
        price = core.to_decimal(r["price"])
        if not re.fullmatch(CODE, r["code"]) or not r["name"]:
            errors.append(f"услуги, строка {n}: плохой код или пустое название")
        elif r["code"] in seen:
            errors.append(f"услуги, строка {n}: код {r['code']} повторяется")
        elif price is None or price <= 0:
            errors.append(f"услуги, строка {n}: нет цены")
        else:
            seen.add(r["code"])
            good.append((r["code"], r["name"], str(price)))
            for word in [r["name"]] + r["synonyms"].split(","):
                if core.norm(word):
                    synonyms.add((core.norm(word), r["code"]))
    return good, sorted(synonyms), errors


def parse_fabrics(rows):
    good, errors, seen = [], [], set()
    for n, r in enumerate(rows, 2):
        coef = core.to_decimal(r["coef"])
        keys = ",".join(core.norm(k) for k in r["keys"].split(",") if core.norm(k))
        if not re.fullmatch(CODE, r["code"]) or not r["name"] or not keys:
            errors.append(f"ткани, строка {n}: плохой код, пустое название или нет keys")
        elif r["code"] in seen:
            errors.append(f"ткани, строка {n}: код {r['code']} повторяется")
        elif coef is None or not 0 < coef <= 10:
            errors.append(f"ткани, строка {n}: коэффициент должен быть от 0 до 10")
        elif r["risky"].lower() not in ("yes", "no"):
            errors.append(f"ткани, строка {n}: risky должен быть yes или no")
        else:
            seen.add(r["code"])
            good.append((r["code"], r["name"], keys, str(coef), r["risky"].lower() == "yes", r["chemistry"]))
    return good, errors


def parse_chemicals(rows):
    words, errors = set(), []
    for n, r in enumerate(rows, 2):
        if len(core.norm(r["word"])) < 3:
            errors.append(f"химия, строка {n}: слово короче трех букв")
        else:
            words.add(core.norm(r["word"]))
    return sorted(words), errors


def connect():
    import psycopg

    return psycopg.connect(host=os.environ.get("POSTGRES_HOST", "postgres"), dbname=os.environ["POSTGRES_DB"],
                           user=os.environ["POSTGRES_USER"], password=os.environ["POSTGRES_PASSWORD"])


def load(price_path, fabrics_path, chemicals_path):
    services, synonyms, errors = parse_services(read_rows(price_path, ("code", "name", "price", "synonyms")))
    fabrics, more = parse_fabrics(read_rows(fabrics_path, ("code", "name", "keys", "coef", "risky", "chemistry")))
    words, last = parse_chemicals(read_rows(chemicals_path, ("word",)))
    errors += more + last
    if errors:
        raise SystemExit("Загрузка отменена:\n" + "\n".join(errors[:30]))
    with connect() as db, db.cursor() as cur:
        cur.execute("UPDATE services SET active = false")       # пропавшие позиции остаются в старых заявках
        cur.executemany("INSERT INTO services (code, name, price, active) VALUES (%s, %s, %s, true) "
                        "ON CONFLICT (code) DO UPDATE SET name = excluded.name, price = excluded.price, active = true", services)
        cur.execute("DELETE FROM synonyms")
        cur.executemany("INSERT INTO synonyms (word, code) VALUES (%s, %s)", synonyms)
        cur.execute("UPDATE fabrics SET active = false")
        cur.executemany("INSERT INTO fabrics (code, name, keys, coef, risky, chemistry, active) VALUES (%s, %s, %s, %s, %s, %s, true) "
                        "ON CONFLICT (code) DO UPDATE SET name = excluded.name, keys = excluded.keys, coef = excluded.coef, "
                        "risky = excluded.risky, chemistry = excluded.chemistry, active = true", fabrics)
        cur.execute("DELETE FROM chemicals")
        cur.executemany("INSERT INTO chemicals (word) VALUES (%s)", [(w,) for w in words])
    print(f"Готово: услуг {len(services)}, тканей {len(fabrics)}, слов химии {len(words)}.")


if __name__ == "__main__":
    if len(sys.argv) == 5 and sys.argv[1] == "load":
        load(*sys.argv[2:])
    else:
        raise SystemExit(__doc__)
