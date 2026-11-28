#!/usr/bin/env python3
"""Build a review draft from actual PDF/Word/Excel contents; never post finances."""
import json
import itertools
import os
import re
import subprocess
import sys
from datetime import datetime

from openpyxl import load_workbook

from installer_report_text import parse_rows, docx_text, extract_pdf
import durable_json
import installer_table_archive

FACT_REGISTRY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "installer_fact_registry.json")
TABLE_ARCHIVE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "installer_table_archive.json")
OBJECT_DEALS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "installer_object_deals.json")


CONTROL_TYPES = {"Заголовок", "Итог из PDF", "Итог начислений из PDF", "Подытог из PDF"}
SETTLEMENT_TYPES = {"Аванс", "Удержание", "Премия", "Зачёт оборудования"}

DOMAIN_WORDS = {
    "Отопление": ("котел", "насос", "коллектор", "гидравличес", "радиатор", "теплый пол", "отоплен"),
    "Кондиционирование": ("кондиционер", "daikin", "фреон", "рефнет", "внутренний блок", "наружный блок"),
    "Дитейлинг": ("кабель", "автомат", "щит", "светильник", "электр", "провод", "dali"),
    "Слава": ("воздуховод", "теплоизоляц", "диффузор", "вентиляц", "komfovent"),
}


class ExtractedText(str):
    pass


def pdf_text(path):
    text, pages = extract_pdf(path)
    result = ExtractedText(text)
    result.ocr_pages = pages
    return result


def normalize_object(obj):
    return re.sub(r"\s+", " ", re.sub(r"[«»„“”\"']", " ", str(obj or "")).casefold().replace("ё", "е")).strip()


def object_deal_memory(path=OBJECT_DEALS):
    try:
        data = durable_json.read(path, lambda: {"version": 1, "objects": {}})
        return data.get("objects") or {}
    except (OSError, ValueError, TypeError):
        return {}


def mapped_object(obj, last_mapping, memory=None):
    match = re.fullmatch(r"Сделка №(\d+)", obj)
    if match:
        return (match[1], "номер из отчёта", 1.0), False
    remembered = (memory or {}).get(normalize_object(obj))
    if remembered and remembered.get("deal_id"):
        date = remembered.get("report_date") or remembered.get("report") or "предыдущего отчёта"
        return (str(remembered["deal_id"]), f"как в отчёте от {date}", 0.9), False
    return None, False


def archive_amounts(entry):
    """Best-effort current-execution totals; an archive file can never break intake."""
    path = entry.get("path") or ""
    try:
        extension = os.path.splitext(path)[1].casefold()
        if extension in (".xlsx", ".xlsm"):
            values = []
            for profile in table_profiles(path):
                columns = [c for c in profile.get("completion_columns") or [] if c.get("footer") is not None]
                columns = columns or [c for c in profile.get("completion_columns") or [] if c.get("sum") is not None]
                if columns:
                    current = max(columns, key=lambda c: int(c["column"]))
                    values.append(float(current["footer"] if current.get("footer") is not None else current["sum"]))
                    column = str(current["column"])
                    values.extend(float(row["extra_values"][column]) for row in profile.get("rows") or []
                                  if (row.get("extra_values") or {}).get(column) not in (None, 0))
            return set(values)
        if extension == ".pdf":
            return amounts_in_text(pdf_text(path))
    except Exception:
        return set()
    return set()


def attach_archived_tables(exceptions, archive_path=TABLE_ARCHIVE, report=None):
    # A table already accepted in another approved report is spent: reusing it would pay the same
    # work twice when a later report repeats the amount.
    entries = [e for e in installer_table_archive.entries(archive_path)
               if not e.get("used_in") or (report and report in e["used_in"])]
    by_hash = {}
    for entry in entries:
        by_hash.setdefault(entry.get("sha256") or entry.get("path"), entry)
    candidates = [(entry, archive_amounts(entry)) for entry in by_hash.values()]
    targets = [item for item in exceptions if item.get("type") == "table" and not item.get("table_path") and item.get("amount") is not None]
    for target in targets:
        hits = [entry for entry, values in candidates if any(abs(float(target["amount"]) - value) < 0.01 for value in values)]
        # A table total/current row must point to exactly one report line. Repeated files carrying
        # that same execution are archive copies, not additional report matches.
        line_hits = [item for item in targets if any(abs(float(item["amount"]) - value) < 0.01
                                                     for _entry, values in candidates for value in values)]
        same_amount = [item for item in line_hits if abs(float(item["amount"]) - float(target["amount"])) < 0.01]
        if not hits or len(same_amount) != 1:
            continue
        entry = sorted(hits, key=lambda item: str(item.get("date") or ""))[-1]
        target.update(table_file=os.path.basename(entry.get("path") or ""), table_path=entry.get("path"),
                      table_kind="archive", table_rows=[], table_rows_count=0,
                      table_match_confidence=0.9, completion_matches_report=True,
                      resolution="закрыто ранее присланной таблицей",
                      reason=f"таблица из ранее присланных: {os.path.basename(entry.get('path') or '')}, {entry.get('date') or 'дата не указана'}")


def number(value):
    try:
        return float(str(value).replace("\xa0", "").replace(" руб.", "").replace(",", "."))
    except (TypeError, ValueError):
        return None


def table_profiles(path):
    """One profile per sheet that has work rows (22.11: «22.11.xlsx» carried conditioning on one
    sheet and electrics/warm floor on another — merged, their columns stole each other's lines)."""
    book = load_workbook(path, data_only=False, read_only=False)
    try:
        names = book.sheetnames
    finally:
        book.close()
    profiles = [table_profile(path, sheet=name) for name in names]
    profiles = [p for p in profiles if p["rows"]]
    if len(profiles) <= 1:
        return profiles or [table_profile(path)]
    for profile in profiles:
        profile["filename"] = f"{profile['filename']} / {profile['sheet']}"
    return profiles


def table_profile(path, sheet=None):
    book = load_workbook(path, data_only=False, read_only=False)
    rows = []
    text_parts = [os.path.basename(path)]
    completion_columns = []
    for sheet in [book[sheet]] if sheet else book.worksheets:
        text_parts.append(sheet.title)
        for row in range(1, sheet.max_row + 1):
            values = [sheet.cell(row, col).value for col in range(1, min(sheet.max_column, 24) + 1)]
            text_parts.extend(str(v) for v in values if v not in (None, ""))
            ordinal, name = sheet.cell(row, 1).value, sheet.cell(row, 2).value
            if not name or not str(ordinal or "").strip().isdigit():
                continue
            qty = number(sheet.cell(row, 4).value)
            unit = sheet.cell(row, 3).value
            # The canonical table is A:F: quantity is D, unit rate is E and
            # planned total is F. Columns to the right are reporting-period
            # execution amounts or helper data and must never override the rate.
            rate = number(sheet.cell(row, 5).value)
            if rate is None:
                rate = number(sheet.cell(row, 24).value)
            rows.append({
                "number": int(ordinal), "name": re.sub(r"\s+", " ", str(name)).strip(),
                "qty": qty, "unit": str(unit or ""), "rate": rate,
                "total": qty * rate if qty is not None and rate is not None else None,
                "sheet_row": row,
                "extra_values": {str(col): number(sheet.cell(row, col).value) for col in range(7, sheet.max_column + 1) if number(sheet.cell(row, col).value) is not None},
            })
        total_rows = [row for row in range(1, sheet.max_row + 1) if "итого" in str(sheet.cell(row, 1).value or "").casefold()]
        for col in range(7, sheet.max_column + 1):
            values = [item["extra_values"].get(str(col)) for item in rows if item["extra_values"].get(str(col)) is not None]
            footer = next((number(sheet.cell(row, col).value) for row in total_rows if number(sheet.cell(row, col).value) is not None), None)
            if values or footer is not None:
                completion_columns.append({"column": col, "sum": sum(values), "footer": footer})
    return {
        "path": os.path.realpath(path), "filename": os.path.basename(path), "sheet": sheet.title,
        "text": " ".join(text_parts).casefold().replace("ё", "е"), "rows": rows,
        "calculated_total": sum(row["total"] or 0 for row in rows),
        "completion_columns": completion_columns,
    }


def table_score(exception, profile):
    obj = exception["object"]
    text = profile["text"]
    score = 0.0
    if obj.casefold().replace("ё", "е") in text:
        score += 5
    deal_id = str(exception.get("deal_id") or "")
    if deal_id and deal_id in profile["filename"]:
        score += 6
    for key, words in DOMAIN_WORDS.items():
        if key.casefold() in obj.casefold():
            score += sum(1 for word in words if word in text)
    return score


FILE_TABLE_EXTENSIONS = (".pdf", ".jpg", ".jpeg", ".png", ".heic", ".webp")
MONEY_IN_TEXT = re.compile(r"(?<![\d,.])(\d{1,3}(?:[ \u00a0\u202f]\d{3})+|\d{4,})(?:[,.]\d{2})?(?![\d])")


def amounts_in_text(text):
    return {float(re.sub(r"[ \u00a0\u202f]", "", m.group(1))) for m in MONEY_IN_TEXT.finditer(str(text or ""))}


def attach_file_tables(targets, paths, reader=None):
    """Owner 22.11: tables may come as PDF or photos. A file whose text contains exactly one
    still-open line's amount closes that line for the installer; nothing is accrued from it —
    the manager receives the file and checks. Files that match nothing are returned."""
    reader = reader or (lambda path: pdf_text(path))
    unmatched = []
    for path in paths:
        name = os.path.basename(path)
        found = set()
        if os.path.splitext(path)[1].casefold() == ".pdf":
            try:
                found = amounts_in_text(reader(path))
            except (ValueError, OSError, subprocess.SubprocessError):
                found = set()
        open_targets = [t for t in targets if not t.get("table_path") and t.get("amount") is not None]
        hits = [t for t in open_targets if any(abs(float(t["amount"]) - value) < 0.01 for value in found)]
        if len(hits) == 1:
            hits[0].update(table_file=name, table_path=os.path.realpath(path), table_kind="file",
                           table_rows=[], table_rows_count=0, table_match_confidence=0.9,
                           completion_matches_report=True,
                           resolution="таблица приложена файлом — руководитель сверит",
                           reason="таблица прислана файлом (PDF/фото); итог строки найден в файле — "
                                  "руководитель сверит, начисление по строке после его решения")
        else:
            unmatched.append({"file": name, "path": os.path.realpath(path)})
    return unmatched


def attach_tables(exceptions, table_paths):
    """Excel tables first (they carry rows), then PDF/photo files. Returns unmatched files."""
    file_paths = [p for p in table_paths if os.path.splitext(p)[1].casefold() in FILE_TABLE_EXTENSIONS]
    duplicates = _attach_excel(exceptions, [p for p in table_paths if p not in file_paths]) or []
    return duplicates + attach_file_tables([item for item in exceptions if item.get("type") == "table"], file_paths)


def split_rows(profile, column, targets):
    """The single way to divide a column's non-zero rows into the targets' amounts, else None."""
    rows = [r for r in profile.get("rows") or [] if (r.get("extra_values") or {}).get(column)]
    cents = [round(float(r["extra_values"][column]) * 100) for r in rows]
    wanted = [round(float(t["amount"]) * 100) for t in targets]
    if len(rows) > 40 or sum(cents) != sum(wanted):
        return None
    solutions = []

    def place_all(index, left, assignment, found, limit=200):
        if len(found) >= limit:
            return
        if index == len(rows):
            if all(x == 0 for x in left):
                found.append(list(assignment))
            return
        for slot, need in enumerate(left):
            if cents[index] <= need:
                left[slot] -= cents[index]; assignment.append(slot)
                place_all(index + 1, left, assignment, found, limit)
                left[slot] += cents[index]; assignment.pop()

    def place(index, left, assignment):
        if len(solutions) > 1:
            return
        if index == len(rows):
            if all(x == 0 for x in left):
                solutions.append(list(assignment))
            return
        for slot, need in enumerate(left):
            if cents[index] <= need:
                left[slot] -= cents[index]; assignment.append(slot)
                place(index + 1, left, assignment)
                left[slot] += cents[index]; assignment.pop()

    def blocks(assignment):
        """How many runs of adjacent sheet rows the split makes — a work item's rows sit together
        (22.11: warm-floor mats in rows 78–81, a 4 000 cabinet far above; two 4 000 cells)."""
        position = lambda i: rows[i].get("sheet_row") or rows[i].get("number") or i
        order = sorted(range(len(rows)), key=position)
        return sum(1 for k, i in enumerate(order)
                   if k == 0 or assignment[i] != assignment[order[k - 1]] or position(i) - position(order[k - 1]) > 2)

    place(0, list(wanted), [])
    if not solutions:
        return None
    if len(solutions) > 1:
        solutions = []
        place_all(0, list(wanted), [], solutions)
        scored = sorted((blocks(a), a) for a in solutions)
        if len(scored) > 1 and scored[0][0] == scored[1][0]:
            return None  # equally plausible — not guessed
        solutions = [scored[0][1]]
    return [(target, [rows[i] for i, slot in enumerate(solutions[0]) if slot == n]) for n, target in enumerate(targets)]


def _attach_excel(exceptions, table_paths):
    targets = [item for item in exceptions if item.get("type") == "table"]
    from installer_workbook_intake import read
    remaining_paths=[]
    for path in table_paths:
        book=load_workbook(path,data_only=False)
        try: own=read(book)
        finally: book.close()
        if not own:
            remaining_paths.append(path);continue
        matches=[t for t in targets if str(t.get('deal_id'))==own['deal_id'] and not t.get('table_path')]
        if not matches:
            # 20.11: the report parser left every «по таблице» line without a deal; the table
            # names its deal, the line's amount equals the table's current completion.
            matches=[t for t in targets if not t.get('deal_id') and not t.get('table_path')
                     and t.get('amount') is not None and abs(float(t['amount'])-float(own['total']))<.01]
            if len(matches)==1:matches[0]['deal_id']=own['deal_id']
        if len(matches)!=1:raise ValueError(f"Таблица по сделке №{own['deal_id']} на {own['total']:.2f}: в отчёте нет одной строки «По таблице» с этой сделкой или суммой")
        target=matches[0];total=own['total']
        target.update(table_file=os.path.basename(path),table_path=os.path.realpath(path),table_rows=own['rows'],table_rows_count=len(own['rows']),table_calculated_total=sum(r['plan_amount'] for r in own['rows']),completion_column=own['column'],completion_sum=total,completion_footer=total,completion_matches_report=abs(total-float(target.get('amount') or 0))<.01,table_match_confidence=1.0,reason='Количество сверено с принятым объёмом; подтвердите выполнение')
    targets=[t for t in targets if not t.get('table_path')]
    profiles = [profile for path in remaining_paths for profile in table_profiles(path)]
    if not targets or not profiles:
        return []
    try:
        with open(FACT_REGISTRY, encoding="utf-8") as registry_file:
            registry = json.load(registry_file)
    except (OSError, json.JSONDecodeError):
        registry = {}
    # 20.11: two old-format tables (108 200 and 30 000) were given by word scoring to the first
    # report lines (150 000, 20 000). A table whose execution column totals exactly one line's
    # amount belongs to that line; only the rest is matched by scoring.
    pairs, duplicates = [], []
    def current(profile):
        # 22.11: installer tables grow a column per reporting period; only the rightmost one is
        # this report. An older 30 000 column of «22.11.xlsx» stole the conditioning line.
        # The total row («ИТОГО ПО АКТУ») marks execution columns; a rate column to the right
        # (Sergey's «5 000,00 руб.» in column 24) has no total and is not a period.
        columns = [c for c in profile.get("completion_columns") or [] if c.get("footer")]
        columns = columns or [c for c in profile.get("completion_columns") or [] if c.get("sum")]
        return [max(columns, key=lambda c: int(c["column"]))] if columns else []

    def amounts(profile):
        return [value for item in current(profile)
                for value in (item.get("footer"), item.get("sum")) if value is not None]
    for profile in list(profiles):
        if profile not in profiles:
            continue
        exact = [t for t in targets if t.get("amount") is not None
                 and any(abs(float(t["amount"]) - float(v)) < 0.01 for v in amounts(profile))]
        if len(exact) != 1:
            continue
        owners = [p for p in profiles if any(abs(float(exact[0]["amount"]) - float(v)) < 0.01 for v in amounts(p))]
        # 22.11: Sergey sent the heating table twice; the latest upload wins, the rest are duplicates.
        keep = owners[-1]
        for duplicate in owners[:-1]:
            profiles.remove(duplicate)
            duplicates.append({"file": duplicate["filename"], "path": duplicate["path"], "duplicate_of": keep["filename"]})
        pairs.append((exact[0], keep))
        targets.remove(exact[0]); profiles.remove(keep)
    # 22.11: one execution column covered two report lines (warm floor 31 000 + cabinets 4 000 =
    # 35 000). If the column total equals the sum of exactly one combination of open lines and the
    # rows split into those amounts in exactly one way, each line gets its own rows.
    for profile in list(profiles):
        for column in current(profile):
            total = column.get("footer") if column.get("footer") is not None else column.get("sum")
            if total is None:
                continue
            combos = [c for size in (2, 3) for c in itertools.combinations([t for t in targets if t.get("amount") is not None], size)
                      if abs(sum(float(t["amount"]) for t in c) - float(total)) < 0.01]
            if len(combos) != 1:
                continue
            split = split_rows(profile, str(column["column"]), combos[0])
            if not split:
                continue
            for target, rows in split:
                amount = float(target["amount"])
                pairs.append((target, {**profile, "rows": rows, "calculated_total": sum(r["total"] or 0 for r in rows),
                                       "completion_columns": [{"column": column["column"], "sum": amount, "footer": amount}],
                                       "split_from_total": float(total)}))
                targets.remove(target)
            profiles.remove(profile)
            break
    best = None
    for permutation in itertools.permutations(range(len(profiles)), min(len(targets), len(profiles))):
        total = sum(table_score(targets[i], profiles[p]) for i, p in enumerate(permutation))
        if best is None or total > best[0]:
            best = (total, permutation)
    pairs += [(targets[index], profiles[profile_index]) for index, profile_index in enumerate(best[1] if best else ())]
    for target, profile in pairs:
        raw_score = table_score(target, profile)
        report_amount = float(target.get("amount") or 0)
        candidates = sorted(
            profile.get("completion_columns") or [],
            key=lambda item: min(abs((item.get("footer") or 0) - report_amount), abs((item.get("sum") or 0) - report_amount)),
        )
        completion = candidates[0] if candidates else None
        completion_col = str(completion["column"]) if completion else None
        detailed_rows = []
        for row in profile["rows"]:
            current_amount = row.get("extra_values", {}).get(completion_col) if completion_col else None
            current_qty = current_amount / row["rate"] if current_amount is not None and row.get("rate") not in (None, 0) else 0
            plan_qty = row.get("qty") or 0
            key = re.sub(r"[^a-zа-я0-9]+", " ", str(row.get("name") or "").casefold().replace("ё", "е")).strip()
            previous_qty = float(((registry.get(str(target.get("deal_id"))) or {}).get(key) or {}).get("qty") or 0)
            cumulative_qty = previous_qty + current_qty
            detailed_rows.append({
                "number": row.get("number"), "name": row.get("name"), "unit": row.get("unit"),
                "plan_qty": plan_qty, "rate": row.get("rate"), "plan_amount": row.get("total"),
                "previous_qty": previous_qty, "current_qty": current_qty,
                "current_amount": current_amount or 0, "cumulative_qty": cumulative_qty,
                "remaining_qty": max(0, plan_qty - cumulative_qty),
            })
        target.update({
            "table_file": profile["filename"], "table_path": profile["path"],
            "table_rows": detailed_rows, "table_rows_count": len(detailed_rows),
            "table_calculated_total": profile["calculated_total"],
            "completion_column": completion.get("column") if completion else None,
            "completion_sum": completion.get("sum") if completion else None,
            "completion_footer": completion.get("footer") if completion else None,
            "completion_matches_report": bool(completion and (abs((completion.get("footer") or completion.get("sum") or 0) - report_amount) < 0.01)),
            "table_match_confidence": 0.95 if raw_score >= 4 else 0.8 if raw_score >= 1 else 0.5,
            "reason": "таблица получена; нужно подтвердить выполненные строки или учёт одной суммой",
        })
    return duplicates


def date_from_filename(path):
    name = os.path.basename(path)
    match = re.search(r"(?<!\d)([0-3]?\d)[._-]([01]?\d)[._-](20\d{2})(?!\d)", name)
    if match:
        return f"{int(match.group(1)):02d}.{int(match.group(2)):02d}.{match.group(3)}"
    match = re.search(r"(?<!\d)(\d{2})([01]\d)([0-3]\d)(?!\d)", name)
    if match:
        return f"{match.group(3)}.{match.group(2)}.20{match.group(1)}"
    return None


def build_excel_session(path):
    from installer_workbook_intake import read
    book = load_workbook(path, data_only=False)
    try: own = read(book)
    finally: book.close()
    if own:
        did=own['deal_id']; total=own['total']; obj='Сделка №'+did
        lines=[{'number':i+1,'object':obj,'source':r['name'],'kind':'Работа по таблице','qty':r['current_qty'],'unit':r['unit'],'rate':r['rate'],'amount':r['current_amount'],'sign':1,'deal_id':did,'mapping_confidence':1.0} for i,r in enumerate(own['rows']) if r['current_qty']]
        return {'version':1,'source_kind':'excel','source_path':os.path.realpath(path),'source_deal_id':did,'report':date_from_filename(path) or os.path.basename(path),'report_date':date_from_filename(path),
            'objects':[{'name':obj,'deal_id':did,'confidence':1.0,'lines':len(lines),'amount':total}], 'report_lines':lines,
            'exceptions':[{'id':1,'object':obj,'deal_id':did,'source':'Выполнение по ведомости','amount':total,'type':'table','reason':'Количество сверено с принятым объёмом; подтвердите выполнение','table_rows':own['rows'],'table_rows_count':len(own['rows']),'table_file':os.path.basename(path),'table_path':os.path.realpath(path),'completion_column':own['column'],'completion_sum':total,'completion_matches_report':True,'table_match_confidence':1.0}],
            'automatic_count':len(lines),'automatic_sum':total,'required_tables':0,'attached_tables':1,'table_requests':[], 'net_total':total,'declared_total':total,'discrepancy':0,'payable_amount':total,'stage':'objects','approved':False}
    profile = table_profile(path)
    candidates = profile.get("completion_columns") or []
    if not candidates:
        raise ValueError("в таблице не найден отдельный столбец текущего выполнения")
    completion = sorted(
        candidates,
        # In installer workbooks each new reporting period is added as the next
        # execution column to the right. Prefer the rightmost column that has its
        # own footer; do not confuse the larger cumulative/plan columns with the
        # current report merely because their sum is greater.
        key=lambda item: (item.get("footer") is not None, item.get("column") or 0),
        reverse=True,
    )[0]
    completion_col = str(completion["column"])
    detailed_rows = []
    report_lines = []
    for row in profile["rows"]:
        current_amount = row.get("extra_values", {}).get(completion_col)
        current_qty = current_amount / row["rate"] if current_amount is not None and row.get("rate") not in (None, 0) else 0
        plan_qty = row.get("qty") or 0
        detail = {
            "number": row.get("number"), "name": row.get("name"), "unit": row.get("unit"),
            "plan_qty": plan_qty, "rate": row.get("rate"), "plan_amount": row.get("total"),
            "previous_qty": 0, "current_qty": current_qty, "current_amount": current_amount or 0,
            "cumulative_qty": current_qty, "remaining_qty": max(0, plan_qty - current_qty),
        }
        detailed_rows.append(detail)
        if current_amount not in (None, 0):
            report_lines.append({
                "number": len(report_lines) + 1, "object": "Объект из Excel", "source": row.get("name"),
                "kind": "Работа по таблице", "qty": current_qty, "unit": row.get("unit"),
                "rate": row.get("rate"), "amount": current_amount, "sign": 1,
                "deal_id": None, "deal_essence": None, "mapping_confidence": 0.0,
                "inherited_object": False,
            })
    total = completion.get("footer") if completion.get("footer") is not None else sum(row["current_amount"] for row in detailed_rows)
    if not report_lines and not total:
        raise ValueError("в столбце текущего выполнения нет заполненных сумм")
    source = f"Выполнение по таблице — {total:.2f}"
    exception = {
        "id": 1, "object": "Объект из Excel", "source": source, "amount": total,
        "type": "table", "reason": "Excel загружен как основной отчёт; нужно подтвердить выполнение",
        "table_file": profile["filename"], "table_path": profile["path"],
        "table_rows": detailed_rows, "table_rows_count": len(detailed_rows),
        "table_calculated_total": profile["calculated_total"], "completion_column": completion["column"],
        "completion_sum": completion.get("sum"), "completion_footer": completion.get("footer"),
        "completion_matches_report": True, "table_match_confidence": 1.0,
    }
    return {
        "version": 1, "source_kind": "excel", "source_path": os.path.realpath(path),
        "report": date_from_filename(path) or os.path.splitext(os.path.basename(path))[0],
        "report_date": date_from_filename(path),
        "objects": [{"name": "Объект из Excel", "deal_id": None, "essence": None, "confidence": 0.0, "inherited": False, "lines": len(report_lines), "amount": total}],
        "report_lines": report_lines, "automatic_count": len(report_lines), "automatic_sum": total,
        "exceptions": [exception], "required_tables": 0, "attached_tables": 1, "table_requests": [],
        "net_total": total, "declared_total": total, "discrepancy": 0, "payable_amount": total,
        "stage": "objects", "approved": False,
    }


def build_session(path, table_paths=None):
    if os.path.splitext(path)[1].casefold() in (".xlsx", ".xlsm"):
        return build_excel_session(path)
    extension = os.path.splitext(path)[1].casefold()
    if extension == ".docx":
        text = docx_text(path)
    elif extension == ".txt":
        with open(path, encoding="utf-8") as source:
            text = source.read(200_000)
    else:
        text = pdf_text(path)
    rows = parse_rows(text)
    report = date_from_filename(path) or os.path.splitext(os.path.basename(path))[0]
    gross_controls = []
    objects = []
    object_index = {}
    exceptions = []
    automatic_count = 0
    automatic_sum = 0.0
    net_total = 0.0
    last_mapping = None
    report_lines = []
    object_totals = {}
    declared_total = None
    subtotal_controls = []
    memory = object_deal_memory(OBJECT_DEALS)

    # 28.11: a report in sections («…Итого:A / Вентиляция… Итого:B / Общий итог:A+B») — a
    # section total is checked against its own section, not against everything from the top.
    section_base = 0.0
    after_control = False
    last_declared, net_at_last_control = None, 0.0
    for number, (obj, source, kind, qty, unit, rate, amount, sign) in enumerate(rows, 1):
        mapping, inherited = mapped_object(obj, last_mapping, memory)
        if mapping:
            last_mapping = mapping
        signed = (amount or 0) * sign
        if sign:
            if after_control and sign > 0:
                section_base = net_total
                last_declared = None
            after_control = False
            net_total += signed
            object_totals[obj] = object_totals.get(obj, 0) + signed
        if kind == "Итог начислений из PDF" and amount is not None:
            in_section = net_total - section_base
            # TASK-20261128-03: «Итого:A (his slip) / удержание / Итого:A−удержание» — the second total is right
            # from his own first one; one slip is one question, not two.
            chained = (last_declared + net_total - net_at_last_control) if last_declared is not None else None
            if abs(float(amount) - in_section) < 0.01:
                calculated = in_section
            elif chained is not None and abs(float(amount) - chained) < 0.01:
                calculated = float(amount)
            else:
                calculated = net_total
            gross_controls.append({"source": source, "declared": float(amount), "calculated": calculated})
            last_declared, net_at_last_control = float(amount), net_total
            after_control = True
        if kind == "Итог из PDF" and amount is not None:
            declared_total = float(amount)
        if kind == "Подытог из PDF" and amount is not None:
            subtotal_controls.append({"object": obj, "declared": float(amount)})
        if obj not in object_index and obj not in ("Контроль отчёта", "Взаиморасчёты"):
            deal_id, essence, confidence = mapping or (None, None, 0.0)
            object_index[obj] = len(objects)
            objects.append({
                "name": obj, "deal_id": deal_id, "essence": essence,
                "confidence": confidence, "inherited": inherited,
                "lines": 0, "amount": 0.0,
            })
        if obj in object_index and sign > 0:
            objects[object_index[obj]]["lines"] += 1
            objects[object_index[obj]]["amount"] += amount or 0
        report_lines.append({
            "number": number, "object": obj, "source": source, "kind": kind,
            "qty": qty, "unit": unit, "rate": rate, "amount": amount,
            "sign": sign, "deal_id": mapping[0] if mapping else None,
            "deal_essence": mapping[1] if mapping else None,
            "mapping_confidence": mapping[2] if mapping else 0.0,
            "inherited_object": inherited,
        })

        if sign == 0 or kind in CONTROL_TYPES:
            continue
        if kind in SETTLEMENT_TYPES or sign < 0:
            exceptions.append({"id": len(exceptions) + 1, "object": obj, "source": source, "amount": signed, "type": "settlement", "reason": "операция взаиморасчётов требует подтверждения"})
            continue
        if "по таблице" in source.casefold():
            exceptions.append({"id": len(exceptions) + 1, "object": obj, "source": source, "amount": amount, "deal_id": mapping[0] if mapping else None, "type": "table", "reason": "нужно выбрать способ учёта ведомости"})
            continue
        if not mapping:
            exceptions.append({"id": len(exceptions) + 1, "object": obj, "source": source, "amount": signed if sign < 0 else amount, "type": "deal", "reason": "не выбрана сделка"})
            continue
        if amount is None or "?" in source:
            exceptions.append({"id": len(exceptions) + 1, "object": obj, "source": source, "amount": amount, "deal_id": mapping[0], "type": "amount", "reason": "не указана сумма"})
            continue
        if kind == "Материал" and not inherited and source.casefold().startswith("материал-"):
            exceptions.append({"id": len(exceptions) + 1, "object": obj, "source": source, "amount": amount, "deal_id": mapping[0], "type": "material", "reason": "материал не расшифрован"})
            continue
        automatic_count += 1
        automatic_sum += amount or 0

    # One decision per object: its answer is already propagated to every report line by bridge.
    grouped = []
    for item in exceptions:
        if item.get("type") != "deal":
            grouped.append(item); continue
        previous = next((x for x in grouped if x.get("type") == "deal" and x.get("object") == item.get("object")), None)
        if previous:
            previous["lines_count"] += 1
            previous["amount"] = (previous.get("amount") or 0) + (item.get("amount") or 0)
            previous.setdefault("sources", []).append(item.get("source"))
        else:
            grouped.append({**item, "lines_count": 1, "sources": [item.get("source")]})
            previous = grouped[-1]
        # The owner may answer «разные сделки — по строкам»: the bridge restores these.
        previous.setdefault("members", []).append(dict(item))
    exceptions = grouped

    ocr_pages = getattr(text, "ocr_pages", [])
    if ocr_pages:
        exceptions.append({"id": len(exceptions) + 1, "object": "Контроль отчёта",
            "source": "Страницы скана: " + ", ".join(map(str, ocr_pages)), "amount": net_total,
            "type": "recognition", "reason": "сверьте все распознанные строки и суммы с оригиналом перед утверждением"})
    for obj, source, kind, qty, unit, rate, amount, sign in rows:
        if kind in CONTROL_TYPES and kind != "Заголовок" and amount is None:
            exceptions.append({"id": len(exceptions) + 1, "object": obj, "source": source,
                "amount": net_total, "type": "recognition", "reason": "не удалось прочитать контрольный итог; сверьте строки и итог с оригиналом"})
        if qty is not None and rate is not None and amount is not None and abs(qty * rate - amount) >= 0.01:
            exceptions.append({"id": len(exceptions) + 1, "object": obj, "source": source,
                "amount": amount, "type": "recognition", "reason": "количество × расценка не совпадает с суммой строки; требуется сверка"})
    for control in gross_controls:
        if abs(control["declared"] - control["calculated"]) >= 0.01:
            exceptions.append({"id": len(exceptions) + 1, "object": "Контроль отчёта",
                "source": control["source"], "amount": control["declared"] - control["calculated"],
                "type": "recognition", "reason": f"промежуточный итог {control['declared']:.2f} не совпадает с суммой строк {control['calculated']:.2f}; требуется сверка"})
    unmatched_files = attach_tables(exceptions, table_paths or [])
    attach_archived_tables(exceptions, TABLE_ARCHIVE, os.path.basename(path))
    discrepancy = (declared_total - net_total) if declared_total is not None else 0
    probable = []
    for control in subtotal_controls:
        calculated = object_totals.get(control["object"], 0)
        delta = control["declared"] - calculated
        if abs(delta) >= 0.01:
            probable.append({"object": control["object"], "declared": control["declared"], "calculated": calculated, "difference": delta})
    if declared_total is not None and abs(discrepancy) >= 0.01:
        exceptions.append({
            "id": len(exceptions) + 1, "object": "Контроль отчёта",
            "source": f"Итог монтажника {declared_total:.2f}; построчный итог {net_total:.2f}",
            "amount": discrepancy, "type": "discrepancy",
            "reason": "итог в отчёте не совпадает с суммой всех распознанных строк",
            "declared_total": declared_total, "calculated_total": net_total,
            "probable_causes": probable,
        })
    table_exceptions = [item for item in exceptions if item.get("type") == "table"]
    return {
        "version": 1,
        "source_path": os.path.realpath(path),
        "source_kind": {".docx": "docx", ".txt": "text"}.get(extension, "pdf"),
        "extracted_text": text,
        "ocr_pages": ocr_pages,
        "report": report,
        "objects": objects,
        "report_lines": report_lines,
        "automatic_count": automatic_count,
        "automatic_sum": automatic_sum,
        "exceptions": exceptions,
        "required_tables": len([item for item in table_exceptions if not item.get("resolution")]),
        "attached_tables": len([item for item in table_exceptions if item.get("table_file")]),
        "table_requests": [{"object": item["object"], "source": item["source"], "deal_id": item.get("deal_id")} for item in table_exceptions if not item.get("resolution")],
        "unmatched_files": unmatched_files,
        "net_total": net_total,
        "declared_total": declared_total,
        "discrepancy": discrepancy,
        "payable_amount": net_total if abs(discrepancy) < 0.01 else None,
        "report_date": date_from_filename(path),
        "stage": "objects",
        "approved": False,
    }


def main():
    try:
        path = sys.argv[1]
        print(json.dumps({"ok": True, "session": build_session(path, sys.argv[2:])}, ensure_ascii=False))
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        raise SystemExit(1)


if __name__ == "__main__":
    main()
