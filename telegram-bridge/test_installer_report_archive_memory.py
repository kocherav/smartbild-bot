import json
import os
import tempfile
import unittest
from unittest.mock import patch

from openpyxl import Workbook

import bridge
import installer_report_intake as intake
import installer_table_archive as archive


class InstallerArchiveAndMemory(unittest.TestCase):
    def workbook(self, directory, name, amount):
        path = os.path.join(directory, name)
        book = Workbook(); sheet = book.active
        sheet.append(["№", "Работа", "Ед", "План", "Цена", "Всего", "Выполнено"])
        sheet.append([1, "Условная работа", "шт", 1, amount, amount, amount])
        sheet.append(["Итого", None, None, None, None, None, amount])
        book.save(path); book.close()
        return path

    def report(self, directory, text):
        path = os.path.join(directory, "Отчет_28.11.2026.txt")
        with open(path, "w", encoding="utf-8") as stream:
            stream.write(text)
        return path

    def test_archive_deduplicates_content_and_closes_only_unique_amount(self):
        with tempfile.TemporaryDirectory() as directory:
            index = os.path.join(directory, "archive.json")
            first = self.workbook(directory, "first.xlsx", 1234)
            duplicate = os.path.join(directory, "duplicate.xlsx")
            with open(first, "rb") as source, open(duplicate, "wb") as target:
                target.write(source.read())
            archive.record(first, "2026-11-20", "installer", index)
            archive.record(duplicate, "2026-11-21", "installer", index)
            with open(index, encoding="utf-8") as stream:
                self.assertEqual(len(json.load(stream)["files"]), 1)
            path = self.report(directory, "Работа по таблице-1.234\nОбщий итог:1.234")
            with patch.object(intake, "TABLE_ARCHIVE", index):
                session = intake.build_session(path)
            table = next(item for item in session["exceptions"] if item["type"] == "table")
            self.assertIn("ранее присланных", table["reason"])
            self.assertTrue(table["resolution"])
            self.assertEqual(session["required_tables"], 0)
            self.assertEqual(session["unmatched_files"], [])

    def test_archive_read_failure_never_breaks_session(self):
        with tempfile.TemporaryDirectory() as directory:
            index = os.path.join(directory, "archive.json")
            with open(index, "w", encoding="utf-8") as stream:
                stream.write('{"files":[{"path":"/missing.xlsx","sha256":"x"}]}')
            path = self.report(directory, "Работа по таблице-1.234\nОбщий итог:1.234")
            with patch.object(intake, "TABLE_ARCHIVE", index):
                session = intake.build_session(path)
            self.assertEqual(len([e for e in session["exceptions"] if e["type"] == "table"]), 1)
            self.assertEqual(session["unmatched_files"], [])

    def test_deal_questions_are_grouped_by_object(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self.report(directory, "Условный объект\nРабота А-100\nРабота Б-200\nОбщий итог:300")
            with patch.object(intake, "OBJECT_DEALS", os.path.join(directory, "missing.json")):
                session = intake.build_session(path)
            deals = [e for e in session["exceptions"] if e["type"] == "deal"]
            self.assertEqual(len(deals), 1)
            self.assertEqual(deals[0]["lines_count"], 2)
            self.assertEqual(deals[0]["amount"], 300)

    def test_approved_object_mapping_is_normalized_and_reused(self):
        with tempfile.TemporaryDirectory() as directory:
            memory = os.path.join(directory, "objects.json")
            session = {"report_date": "27.11.2026", "objects": [{"name": " «Объект   Ёлка» ", "deal_id": "321"}]}
            with patch.object(bridge, "INSTALLER_OBJECT_DEALS_FILE", memory):
                bridge.save_installer_object_deals(session)
            path = self.report(directory, "объект елка\nРабота А-100\nОбщий итог:100")
            with patch.object(intake, "OBJECT_DEALS", memory):
                result = intake.build_session(path)
            self.assertFalse(any(e["type"] == "deal" for e in result["exceptions"]))
            line = next(line for line in result["report_lines"] if line["sign"] == 1)
            self.assertEqual(line["deal_id"], "321")
            self.assertEqual(line["mapping_confidence"], 0.9)
            self.assertIn("27.11.2026", line["deal_essence"])

    def test_work_text_never_creates_an_object_header(self):
        rows = intake.parse_rows("Условный объект\nДемонтаж кабеля в техническом помещении-100\nМатериал-20\nОбщий итог:120")
        work = [row for row in rows if row[7] == 1]
        self.assertEqual({row[0] for row in work}, {"Условный объект"})

    def test_table_spent_by_another_approved_report_is_not_reused(self):
        with tempfile.TemporaryDirectory() as directory:
            index = os.path.join(directory, "archive.json")
            table = self.workbook(directory, "t.xlsx", 1234)
            archive.record(table, "2026-11-20", "installer", index)
            archive.mark_used([table], "Отчет_20.11.2026.pdf", index)
            path = self.report(directory, "Работа по таблице-1.234\nОбщий итог:1.234")
            with patch.object(intake, "TABLE_ARCHIVE", index):
                session = intake.build_session(path)
            self.assertEqual(session["required_tables"], 1)

    def test_grouped_deal_question_can_be_split_per_line(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self.report(directory, "Условный объект\nРабота А-100\nРабота Б-200\nОбщий итог:300")
            with patch.object(intake, "OBJECT_DEALS", os.path.join(directory, "missing.json")):
                session = intake.build_session(path)
            exceptions = session["exceptions"]
            index = next(i for i, e in enumerate(exceptions) if e["type"] == "deal")
            self.assertIn(bridge.INSTALLER_SPLIT_DEAL, json.dumps(bridge.installer_exception_keyboard(exceptions[index]), ensure_ascii=False))
            self.assertTrue(bridge.split_deal_exception(exceptions, index))
            deals = [e for e in exceptions if e["type"] == "deal"]
            self.assertEqual([100, 200], [e["amount"] for e in deals])
            self.assertEqual(list(range(1, len(exceptions) + 1)), [e["id"] for e in exceptions])


if __name__ == "__main__":
    unittest.main()
