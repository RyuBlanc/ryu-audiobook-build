from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
from zipfile import ZIP_DEFLATED, ZipFile
from xml.etree import ElementTree as ET

from app.core.character_library import (
    list_characters,
    merge_imported_character_records,
)
from app.core.character_workbook import (
    create_character_workbook_bytes,
    create_complete_book_character_workbook_bytes,
    refresh_complete_book_character_workbook_bytes,
    plan_character_workbook_import,
    plan_complete_book_character_workbook_import,
    read_character_workbook,
    character_workbook_plan_fingerprint,
    character_workbook_assignment_diagnostics,
    _normalize_workbook_confidence,
    _workbook_speaker_names,
    complete_book_gpt_prompt,
)


class CharacterWorkbookRoundTripTests(unittest.TestCase):
    def _export(self, folder: Path):
        text = "Narration introduces Mira.\n\n“Captain Mira, are you ready?”\n\nShe nodded."
        start = text.index("“Captain Mira")
        dialogue = text[start:start + len("“Captain Mira, are you ready?”")]
        metadata = {
            "project_title": "The Silver Archive",
            "series_name": "Silver Archive",
            "chapter_id": "chapter-001",
            "chapter_number": 1,
            "chapter_title": "The Arrival",
            "chapter_revision": "revision-abc",
        }
        passages = [
            {
                "passage_id": "ps_narration", "chapter_id": "chapter-001",
                "chapter_number": 1, "chapter_title": "The Arrival",
                "chapter_revision": "revision-abc", "start": 0,
                "end": text.index("\n\n"), "text": "Narration introduces Mira.",
                "kind": "narration", "speakers": [],
            },
            {
                "passage_id": "ps_dialogue", "chapter_id": "chapter-001",
                "chapter_number": 1, "chapter_title": "The Arrival",
                "chapter_revision": "revision-abc", "start": start,
                "end": start + len(dialogue), "text": dialogue,
                "kind": "character_dialogue", "speakers": [],
            },
        ]
        path = folder / "chapter.xlsx"
        path.write_bytes(create_character_workbook_bytes(metadata, passages, text))
        return path, text, passages

    def test_single_chapter_export_has_separate_safe_narration_proposal_column(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, _source, _passages = self._export(Path(tmp))
            document = read_character_workbook(path)
            dialogue = next(row for row in document["dialogue_rows"] if row["Passage Type"] == "Dialogue")
            narration = next(row for row in document["dialogue_rows"] if row["Passage Type"] == "Narration")
            self.assertIn("GPT Proposed Passage Type", dialogue)
            self.assertEqual(dialogue["GPT Proposed Passage Type"], "")
            self.assertEqual(narration["GPT Proposed Passage Type"], "")

    def test_confidence_normalizes_decimal_and_percent_values_before_validation(self):
        self.assertEqual(_normalize_workbook_confidence("0.86"), 0.86)
        self.assertEqual(_normalize_workbook_confidence("86"), 0.86)
        self.assertEqual(_normalize_workbook_confidence("86%"), 0.86)
        self.assertEqual(_normalize_workbook_confidence(100), 1.0)
        self.assertEqual(_normalize_workbook_confidence("0"), 0.0)
        for invalid in ("", "101", "-1", "NaN", "Infinity", "not a number"):
            with self.subTest(value=invalid):
                with self.assertRaises(ValueError):
                    _normalize_workbook_confidence(invalid)

    def test_gpt_prompt_separates_perspective_narration_from_actual_speech_and_embedded_quotes(self):
        prompt = complete_book_gpt_prompt()
        self.assertIn("First-person narration", prompt)
        self.assertIn("free-indirect style", prompt)
        self.assertIn("Quotation marks alone do not prove", prompt)
        self.assertIn("actual utterance", prompt)
        self.assertIn("do not silently reclassify an entire narration passage", prompt)

    def test_stale_ai_parent_can_be_replaced_without_overwriting_an_exact_manual_child(self):
        source = '“Pumped?” “Yeah, see, I’m so ridiculously hyped.”'
        first = '“Pumped?”'
        second = '“Yeah, see, I’m so ridiculously hyped.”'
        first_start = source.index(first)
        second_start = source.index(second)
        revision = "revision-manual-child"
        document = {
            "schema_version": 1,
            "info": {
                "Series Name": "Silver Archive",
                "Book Title": "The Silver Archive",
                "Chapter ID": "chapter-001",
                "Chapter Revision": revision,
            },
            "_active_chapter_text": source,
            "characters": [
                {"full_name": "Mira", "aliases": [], "version": "", "notes": "", "included_in_book": True},
                {"full_name": "Rina", "aliases": [], "version": "", "notes": "", "included_in_book": True},
            ],
            "dialogue_rows": [
                {
                    "Passage ID": "ps-turn-one", "Chapter ID": "chapter-001",
                    "Chapter Revision (Reference)": revision, "Passage Type": "Dialogue",
                    "Dialogue Text": first, "GPT Assigned Character": "",
                    "GPT Confidence (0–1)": "",
                    "Start (Reference)": first_start, "End (Reference)": first_start + len(first),
                },
                {
                    "Passage ID": "ps-turn-two", "Chapter ID": "chapter-001",
                    "Chapter Revision (Reference)": revision, "Passage Type": "Dialogue",
                    "Dialogue Text": second, "GPT Assigned Character": "Rina",
                    "GPT Confidence (0–1)": "94%",
                    "Start (Reference)": second_start, "End (Reference)": second_start + len(second),
                },
            ],
        }
        passages = [
            {
                "passage_id": "ps-turn-one", "chapter_id": "chapter-001",
                "chapter_number": 1, "chapter_title": "The Opening",
                "chapter_revision": revision, "start": first_start,
                "end": first_start + len(first), "text": first, "kind": "character_dialogue",
            },
            {
                "passage_id": "ps-turn-two", "chapter_id": "chapter-001",
                "chapter_number": 1, "chapter_title": "The Opening",
                "chapter_revision": revision, "start": second_start,
                "end": second_start + len(second), "text": second, "kind": "character_dialogue",
            },
        ]
        stale_parent = {
            "start": first_start, "end": second_start + len(second),
            "text": source, "speaker": "Legacy AI speaker", "source": "ai",
            "confidence": 0.62,
        }
        manual_child = {
            "passage_id": "ps-turn-one", "chapter_revision": revision,
            "start": first_start, "end": first_start + len(first),
            "text": first, "speaker": "Mira", "source": "manual",
            "series": "Silver Archive", "confidence": 1.0,
        }
        plan = plan_character_workbook_import(
            document, series="Silver Archive", book_title="The Silver Archive",
            registry_rows=[], project_characters=[], chapter_id="chapter-001",
            chapter_revision=revision, current_passages=passages,
            current_assignments=[stale_parent, manual_child],
        )
        self.assertTrue(plan["ready"], plan["issues"])
        self.assertEqual(len(plan["superseded_assignments"]), 1)
        self.assertEqual(
            (plan["superseded_assignments"][0]["start"], plan["superseded_assignments"][0]["end"]),
            (stale_parent["start"], stale_parent["end"]),
        )
        self.assertEqual(len(plan["assignments"]), 1)
        self.assertEqual(plan["assignments"][0]["passage_id"], "ps-turn-two")
        self.assertEqual(plan["assignments"][0]["speaker"], "Rina")
        self.assertAlmostEqual(plan["assignments"][0]["confidence"], 0.94)

        stale_revision_manual = {**manual_child, "chapter_revision": "an-older-revision"}
        blocked = plan_character_workbook_import(
            document, series="Silver Archive", book_title="The Silver Archive",
            registry_rows=[], project_characters=[], chapter_id="chapter-001",
            chapter_revision=revision, current_passages=passages,
            current_assignments=[stale_parent, stale_revision_manual],
        )
        self.assertFalse(blocked["ready"])
        self.assertEqual(blocked["superseded_assignments"], [])
        self.assertTrue(any("will not overwrite manual" in issue for issue in blocked["issues"]))

    def test_import_plan_imports_multiple_speakers_from_one_json_cell(self):
        source = '“We are here!”'
        document = {
            "schema_version": 1,
            "info": {"Series Name": "Silver Archive", "Book Title": "The Silver Archive",
                     "Chapter ID": "chapter-001", "Chapter Revision": "revision-abc"},
            "characters": [
                {"full_name": "Rias Gremory", "aliases": [], "version": "", "notes": "", "included_in_book": True},
                {"full_name": "Akeno Himejima", "aliases": [], "version": "", "notes": "", "included_in_book": True},
            ],
            "dialogue_rows": [{
                "Passage ID": "ps_group", "Chapter ID": "chapter-001",
                "Chapter Revision (Reference)": "revision-abc", "Passage Type": "Dialogue",
                "Dialogue Text": source, "GPT Assigned Character": "Rias Gremory",
                "GPT Assigned Characters (JSON)": '[ "Rias Gremory", "Akeno Himejima" ]',
                "GPT Multi-Speaker Mode": "chorus", "GPT Confidence (0–1)": "0.98",
                "Start (Reference)": 0, "End (Reference)": len(source),
            }],
        }
        passages = [{
            "passage_id": "ps_group", "chapter_id": "chapter-001", "chapter_number": 1,
            "chapter_title": "The Opening", "chapter_revision": "revision-abc",
            "start": 0, "end": len(source), "text": source, "kind": "character_dialogue",
        }]
        plan = plan_character_workbook_import(
            document, series="Silver Archive", book_title="The Silver Archive",
            registry_rows=[], project_characters=[], chapter_id="chapter-001",
            chapter_revision="revision-abc", current_passages=passages, current_assignments=[],
        )
        self.assertTrue(plan["ready"], plan["issues"])
        self.assertEqual(plan["assignments"][0]["speaker"], "Rias Gremory")
        self.assertEqual(plan["assignments"][0]["speakers"], ["Rias Gremory", "Akeno Himejima"])
        self.assertEqual(plan["assignments"][0]["multi_speaker_mode"], "chorus")

    def test_split_corrections_replace_an_ai_merged_parent_with_exact_turn_assignments(self):
        source = '“Pumped?” “Yeah, see, I’m so ridiculously hyped.”'
        first = '“Pumped?”'
        second = '“Yeah, see, I’m so ridiculously hyped.”'
        first_start = source.index(first)
        second_start = source.index(second)
        document = {
            "schema_version": 1,
            "info": {"Series Name": "Silver Archive", "Book Title": "The Silver Archive",
                     "Chapter ID": "chapter-001", "Chapter Revision": "revision-abc"},
            "_active_chapter_text": source,
            "characters": [
                {"full_name": "Kousuke Takioto", "aliases": [], "version": "", "notes": "", "included_in_book": True},
                {"full_name": "Iori Hijiri", "aliases": [], "version": "", "notes": "", "included_in_book": True},
            ],
            "dialogue_rows": [{
                "Passage ID": "ps_merged", "Chapter ID": "chapter-001",
                "Chapter Revision (Reference)": "revision-abc", "Passage Type": "Dialogue",
                "Dialogue Text": source, "GPT Assigned Character": "",
                "GPT Confidence (0–1)": "", "Start (Reference)": 0, "End (Reference)": len(source),
            }],
            "dialogue_split_corrections": [
                {"Source Passage ID": "ps_merged", "Chapter ID": "chapter-001", "Subturn Index": "1",
                 "Start (Relative)": str(first_start), "End (Relative)": str(first_start + len(first)),
                 "Exact Source Text": first, "GPT Assigned Character": "Kousuke Takioto",
                 "GPT Confidence (0–1)": "0.99", "Evidence / Notes (GPT)": "Chapter 1 opening turn."},
                {"Source Passage ID": "ps_merged", "Chapter ID": "chapter-001", "Subturn Index": "2",
                 "Start (Relative)": str(second_start), "End (Relative)": str(second_start + len(second)),
                 "Exact Source Text": second, "GPT Assigned Character": "Iori Hijiri",
                 "GPT Confidence (0–1)": "0.98", "Evidence / Notes (GPT)": "Immediate reply in the same exchange."},
            ],
        }
        passages = [{
            "passage_id": "ps_merged", "chapter_id": "chapter-001", "chapter_number": 1,
            "chapter_title": "The Opening", "chapter_revision": "revision-abc",
            "start": 0, "end": len(source), "text": source, "kind": "character_dialogue",
        }]
        stale = [{"start": 0, "end": len(source), "text": source, "speaker": "Legacy AI",
                  "source": "ai", "confidence": 0.70}]
        plan = plan_character_workbook_import(
            document, series="Silver Archive", book_title="The Silver Archive",
            registry_rows=[], project_characters=[], chapter_id="chapter-001",
            chapter_revision="revision-abc", current_passages=passages, current_assignments=stale,
        )
        self.assertTrue(plan["ready"], plan["issues"])
        self.assertEqual(len(plan["assignments"]), 2)
        self.assertEqual([row["speaker"] for row in plan["assignments"]], ["Kousuke Takioto", "Iori Hijiri"])
        self.assertEqual([row["text"] for row in plan["assignments"]], [first, second])
        self.assertEqual([row["start"] for row in plan["assignments"]], [first_start, second_start])
        self.assertEqual(plan["superseded_assignments"][0]["source"], "ai")
        protected = plan_character_workbook_import(
            document, series="Silver Archive", book_title="The Silver Archive",
            registry_rows=[], project_characters=[], chapter_id="chapter-001",
            chapter_revision="revision-abc", current_passages=passages,
            current_assignments=[{**stale[0], "source": "manual"}],
        )
        self.assertFalse(protected["ready"])
        self.assertEqual(protected["assignments"], [])

    def test_split_correction_rejects_changed_exact_source_text(self):
        source = '“Pumped?” “Yeah.”'
        document = {
            "schema_version": 1,
            "info": {"Series Name": "Silver Archive", "Book Title": "The Silver Archive",
                     "Chapter ID": "chapter-001", "Chapter Revision": "revision-abc"},
            "characters": [{"full_name": "Mira", "aliases": [], "version": "", "notes": "", "included_in_book": True}],
            "dialogue_rows": [{
                "Passage ID": "p", "Chapter ID": "chapter-001", "Chapter Revision (Reference)": "revision-abc",
                "Passage Type": "Dialogue", "Dialogue Text": source, "Start (Reference)": 0,
                "End (Reference)": len(source), "GPT Assigned Character": "",
            }],
            "dialogue_split_corrections": [
                {"Source Passage ID": "p", "Chapter ID": "chapter-001", "Subturn Index": 1,
                 "Start (Relative)": 0, "End (Relative)": 9, "Exact Source Text": "not the source",
                 "GPT Assigned Character": "Mira", "GPT Confidence (0–1)": "0.9"},
                {"Source Passage ID": "p", "Chapter ID": "chapter-001", "Subturn Index": 2,
                 "Start (Relative)": 10, "End (Relative)": len(source), "Exact Source Text": source[10:],
                 "GPT Assigned Character": "Mira", "GPT Confidence (0–1)": "0.9"},
            ],
        }
        passages = [{
            "passage_id": "p", "chapter_id": "chapter-001", "chapter_number": 1,
            "chapter_title": "Opening", "chapter_revision": "revision-abc",
            "start": 0, "end": len(source), "text": source, "kind": "character_dialogue",
        }]
        plan = plan_character_workbook_import(
            document, series="Silver Archive", book_title="The Silver Archive",
            registry_rows=[], project_characters=[], chapter_id="chapter-001",
            chapter_revision="revision-abc", current_passages=passages, current_assignments=[],
        )
        self.assertFalse(plan["ready"])
        self.assertEqual(plan["assignments"], [])
        self.assertTrue(any("does not match its exact source text" in issue for issue in plan["issues"]))

    def test_import_plan_rejects_malformed_multi_speaker_json(self):
        from app.core.character_workbook import _workbook_speaker_names
        with self.assertRaisesRegex(ValueError, "valid JSON array"):
            _workbook_speaker_names({
                "GPT Assigned Character": "Mira",
                "GPT Assigned Characters (JSON)": '["Mira",]',
            })

    def test_multiple_speaker_json_preserves_commas_inside_character_names(self):
        from app.core.character_workbook import _workbook_speaker_names
        self.assertEqual(
            _workbook_speaker_names({
                "GPT Assigned Characters (JSON)": '[ "Mary, Ann", "Captain Mira" ]',
            }),
            ["Mary, Ann", "Captain Mira"],
        )

    def test_multi_speaker_import_deduplicates_two_aliases_of_one_identity(self):
        source = '“We are here!”'
        document = {
            "schema_version": 1,
            "info": {"Series Name": "Silver Archive", "Book Title": "The Silver Archive",
                     "Chapter ID": "chapter-001", "Chapter Revision": "revision-abc"},
            "characters": [{
                "full_name": "Mira", "aliases": ["Captain Mira"], "version": "",
                "notes": "", "included_in_book": True,
            }],
            "dialogue_rows": [{
                "Passage ID": "ps_aliases", "Chapter ID": "chapter-001",
                "Chapter Revision (Reference)": "revision-abc", "Passage Type": "Dialogue",
                "Dialogue Text": source, "GPT Assigned Character": "Mira",
                "GPT Assigned Characters (JSON)": '["Mira", "Captain Mira"]',
                "GPT Confidence (0–1)": "0.97",
                "Start (Reference)": 0, "End (Reference)": len(source),
            }],
        }
        passages = [{
            "passage_id": "ps_aliases", "chapter_id": "chapter-001", "chapter_number": 1,
            "chapter_title": "The Opening", "chapter_revision": "revision-abc",
            "start": 0, "end": len(source), "text": source, "kind": "character_dialogue",
        }]
        plan = plan_character_workbook_import(
            document, series="Silver Archive", book_title="The Silver Archive",
            registry_rows=[], project_characters=[], chapter_id="chapter-001",
            chapter_revision="revision-abc", current_passages=passages, current_assignments=[],
        )
        self.assertTrue(plan["ready"], plan["issues"])
        self.assertEqual(plan["assignments"][0]["speakers"], ["Mira"])
        self.assertEqual(plan["assignments"][0]["multi_speaker_mode"], "single")

    def test_export_contains_blank_dialogue_fill_narrator_and_empty_character_register(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, chapter_text, expected = self._export(Path(tmp))
            document = read_character_workbook(path)
            rows = {row["Passage ID"]: row for row in document["dialogue_rows"]}
            self.assertEqual(rows["ps_dialogue"]["GPT Assigned Character"], "")
            self.assertEqual(rows["ps_dialogue"]["GPT Confidence (0–1)"], "")
            self.assertEqual(rows["ps_dialogue"]["GPT Assigned Characters (JSON)"], "")
            self.assertEqual(rows["ps_dialogue"]["GPT Multi-Speaker Mode"], "")
            self.assertEqual(rows["ps_narration"]["GPT Assigned Character"], "Narrator")
            self.assertEqual(rows["ps_narration"]["GPT Confidence (0–1)"], "")
            self.assertEqual(rows["ps_dialogue"]["Dialogue Text"], expected[1]["text"])
            self.assertEqual(document["characters"], [])
            self.assertEqual(document["info"]["Series Name"], "Silver Archive")
            self.assertEqual(document["info"]["Chapter Revision"], "revision-abc")
            self.assertEqual(document["info"]["Passage Count"], "2")
            self.assertEqual(document["dialogue_split_corrections"], [])
            with ZipFile(path, "r") as archive:
                workbook = ET.fromstring(archive.read("xl/workbook.xml"))
                namespace = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
                sheet_names = [sheet.get("name") for sheet in workbook.findall(".//" + namespace + "sheet")]
                self.assertIn("Dialogue Split Corrections", sheet_names)


    def test_single_chapter_xlsx_round_trips_exact_split_corrections(self):
        source = '“Pumped?” “Yeah.”'
        first = '“Pumped?”'
        second = '“Yeah.”'
        first_start = source.index(first)
        second_start = source.index(second)
        metadata = {
            "project_title": "The Silver Archive",
            "series_name": "Silver Archive",
            "chapter_id": "chapter-001",
            "chapter_number": 1,
            "chapter_title": "The Opening",
            "chapter_revision": "revision-abc",
        }
        passages = [{
            "passage_id": "ps_merged",
            "chapter_id": "chapter-001",
            "chapter_number": 1,
            "chapter_title": "The Opening",
            "chapter_revision": "revision-abc",
            "start": 0,
            "end": len(source),
            "text": source,
            "kind": "character_dialogue",
        }]
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "single-chapter.xlsx"
            edited = Path(temporary) / "single-chapter-completed.xlsx"
            path.write_bytes(create_character_workbook_bytes(metadata, passages, source))
            namespace = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"

            def set_inline_cell(root, row_number, reference, value):
                sheet_data = root.find(".//" + namespace + "sheetData")
                row = root.find(".//%srow[@r='%s']" % (namespace, row_number))
                if row is None:
                    row = ET.SubElement(sheet_data, namespace + "row", {"r": str(row_number)})
                cell = next(
                    (item for item in row.findall(namespace + "c") if item.get("r") == reference),
                    None,
                )
                if cell is None:
                    cell = ET.SubElement(row, namespace + "c", {"r": reference})
                else:
                    cell.clear()
                    cell.set("r", reference)
                cell.set("t", "inlineStr")
                inline = ET.SubElement(cell, namespace + "is")
                text_node = ET.SubElement(inline, namespace + "t")
                text_node.text = str(value)

            with ZipFile(path, "r") as source_zip, ZipFile(edited, "w", ZIP_DEFLATED) as target_zip:
                for item in source_zip.infolist():
                    data = source_zip.read(item.filename)
                    if item.filename == "xl/worksheets/sheet2.xml":
                        root = ET.fromstring(data)
                        set_inline_cell(root, 2, "A2", "Mira")
                        set_inline_cell(root, 3, "A3", "Ren")
                        data = ET.tostring(root, encoding="utf-8", xml_declaration=True)
                    elif item.filename == "xl/worksheets/sheet5.xml":
                        root = ET.fromstring(data)
                        rows = [
                            (2, "1", str(first_start), str(first_start + len(first)), first, "Mira", "0.97"),
                            (3, "2", str(second_start), str(second_start + len(second)), second, "Ren", "0.96"),
                        ]
                        for row_number, index, start, end, exact, speaker, confidence in rows:
                            values = {
                                "A": "ps_merged",
                                "B": "chapter-001",
                                "C": index,
                                "D": start,
                                "E": end,
                                "F": exact,
                                "G": speaker,
                                "I": "single",
                                "J": confidence,
                                "K": "The adjacent quote is the next speaker turn.",
                            }
                            for column, value in values.items():
                                set_inline_cell(root, row_number, f"{column}{row_number}", value)
                        data = ET.tostring(root, encoding="utf-8", xml_declaration=True)
                    target_zip.writestr(item, data)

            document = read_character_workbook(edited)
            self.assertEqual(len(document["dialogue_split_corrections"]), 2)
            plan = plan_character_workbook_import(
                document,
                series="Silver Archive",
                registry_rows=[],
                project_characters=[],
                chapter_id="chapter-001",
                chapter_revision="revision-abc",
                current_passages=passages,
                current_assignments=[],
                book_title="The Silver Archive",
            )
            self.assertTrue(plan["ready"], plan["issues"])
            self.assertEqual([row["speaker"] for row in plan["assignments"]], ["Mira", "Ren"])
            self.assertEqual([row["text"] for row in plan["assignments"]], [first, second])
            self.assertEqual([row["start"] for row in plan["assignments"]], [first_start, second_start])

    def test_export_includes_read_only_series_character_reference_without_voice_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, chapter_text, passages = self._export(Path(tmp))
            metadata = {
                "project_title": "The Silver Archive",
                "series_name": "Silver Archive",
                "chapter_id": "chapter-001", "chapter_number": 1,
                "chapter_title": "The Arrival", "chapter_revision": "revision-abc",
                "series_character_reference": [
                    {
                        "primary_name": "Mira",
                        "aliases": ["Captain Mira", "Mira-sama", "Captain Mira"],
                        "identity_base_name": "Mira", "identity_variant": "",
                        "voice_name": "This must not be exported",
                    },
                    {
                        "primary_name": "Mira (Younger Version)",
                        "aliases": ["Young Mira", "Childhood Mira"],
                        "identity_base_name": "Mira", "identity_variant": "Younger Version",
                    },
                ],
            }
            path.write_bytes(create_character_workbook_bytes(metadata, passages, chapter_text))
            with ZipFile(path, "r") as archive:
                book_xml = ET.fromstring(archive.read("xl/workbook.xml"))
                rels_xml = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
                package_ns = "{http://schemas.openxmlformats.org/package/2006/relationships}"
                document_ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
                relationship_items = rels_xml.findall(package_ns + "Relationship")
                relationship_ids = [item.get("Id") for item in relationship_items]
                self.assertEqual(len(relationship_ids), len(set(relationship_ids)))
                sheet_nodes = book_xml.findall(".//" + document_ns + "sheet")
                self.assertEqual(
                    [sheet.get("name") for sheet in sheet_nodes],
                    ["Dialogue Assignment", "Character Register", "Chapter Context", "Workbook Info", "Dialogue Split Corrections"],
                )
                relationships = {item.get("Id"): item for item in relationship_items}
                sheet_rel_ids = [
                    sheet.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id")
                    for sheet in sheet_nodes
                ]
                self.assertTrue(all(relationships[rid].get("Type", "").endswith("/worksheet") for rid in sheet_rel_ids))
                info_relationship = relationships[sheet_rel_ids[3]]
                self.assertEqual(info_relationship.get("Target"), "worksheets/sheet4.xml")
                styles = [
                    item for item in relationship_items
                    if item.get("Type", "").endswith("/styles")
                ]
                self.assertEqual(len(styles), 1)
                self.assertNotIn(styles[0].get("Id"), sheet_rel_ids)
                info_xml = ET.fromstring(archive.read("xl/worksheets/sheet4.xml"))
                protection = info_xml.find(document_ns + "sheetProtection")
                self.assertIsNotNone(protection)
                self.assertEqual(protection.get("sheet"), "1")
                first_row = info_xml.find(".//" + document_ns + "sheetData/" + document_ns + "row")
                header_cells = {
                    cell.get("r"): "".join(node.text or "" for node in cell.iter(document_ns + "t"))
                    for cell in first_row.findall(document_ns + "c")
                }
                self.assertEqual(header_cells["D1"], "Canonical Character")
                self.assertEqual(header_cells["E1"], "Known Alias")
            parsed = read_character_workbook(path)
            self.assertEqual(len(parsed["series_character_reference"]), 2)
            adult, younger = parsed["series_character_reference"]
            self.assertEqual(adult["canonical_name"], "Mira")
            self.assertEqual(adult["aliases"], ["Captain Mira", "Mira-sama"])
            self.assertEqual(adult["identity_base_name"], "Mira")
            self.assertEqual(younger["canonical_name"], "Mira (Younger Version)")
            self.assertEqual(younger["aliases"], ["Young Mira", "Childhood Mira"])
            self.assertEqual(younger["identity_variant"], "Younger Version")
            self.assertNotIn("voice_name", adult)
            self.assertEqual(parsed["characters"], [])
            plan = plan_character_workbook_import(
                parsed, series="Silver Archive", registry_rows=[],
                project_characters=[], chapter_id="chapter-001",
                chapter_revision="revision-abc", current_passages=passages,
                current_assignments=[], book_title="The Silver Archive",
            )
            self.assertEqual(plan["characters"], [])
            self.assertEqual(plan["assignments"], [])

    def test_series_reference_supports_large_alias_lists_without_multiline_cells(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, chapter_text, passages = self._export(Path(tmp))
            aliases = ["Alias %03d" % index for index in range(1, 181)]
            metadata = {
                "project_title": "The Silver Archive",
                "series_name": "Silver Archive",
                "chapter_id": "chapter-001", "chapter_number": 1,
                "chapter_title": "The Arrival", "chapter_revision": "revision-abc",
                "series_character_reference": [{
                    "primary_name": "Mira",
                    "aliases": aliases,
                    "identity_base_name": "Mira", "identity_variant": "",
                }],
            }
            path.write_bytes(create_character_workbook_bytes(metadata, passages, chapter_text))
            with ZipFile(path, "r") as archive:
                sheet = ET.fromstring(archive.read("xl/worksheets/sheet4.xml"))
                main_ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
                rows = sheet.findall(".//" + main_ns + "sheetData/" + main_ns + "row")
                self.assertEqual(len(rows), len(aliases) + 1)
            parsed = read_character_workbook(path)
            self.assertEqual(len(parsed["series_character_reference"]), 1)
            self.assertEqual(parsed["series_character_reference"][0]["aliases"], aliases)

    def test_edited_xlsx_file_is_reopened_and_planned_from_real_sheet_cells(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, _text, passages = self._export(Path(tmp))
            edited = Path(tmp) / "gpt-completed.xlsx"
            ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"

            def set_inline_cell(root, row_number, reference, value):
                row = root.find(".//%srow[@r='%s']" % (ns, row_number))
                self.assertIsNotNone(row)
                cell = next((item for item in row.findall("%sc" % ns)
                             if item.get("r") == reference), None)
                if cell is None:
                    cell = ET.SubElement(row, ns + "c", {"r": reference})
                else:
                    cell.clear()
                    cell.set("r", reference)
                cell.set("t", "inlineStr")
                inline = ET.SubElement(cell, ns + "is")
                text_node = ET.SubElement(inline, ns + "t")
                text_node.text = value

            with ZipFile(path, "r") as source, ZipFile(edited, "w", ZIP_DEFLATED) as target:
                for item in source.infolist():
                    data = source.read(item.filename)
                    if item.filename == "xl/worksheets/sheet1.xml":
                        root = ET.fromstring(data)
                        set_inline_cell(root, 3, "G3", "Captain Mira")
                        set_inline_cell(root, 3, "O3", "The narration identifies Captain Mira.")
                        set_inline_cell(root, 3, "P3", '[ "Captain Mira", "Ren" ]')
                        set_inline_cell(root, 3, "Q3", "chorus")
                        row = root.find(".//%srow[@r='3']" % ns)
                        confidence = ET.SubElement(row, ns + "c", {"r": "H3"})
                        ET.SubElement(confidence, ns + "v").text = "0.93"
                        data = ET.tostring(root, encoding="utf-8", xml_declaration=True)
                    elif item.filename == "xl/worksheets/sheet2.xml":
                        root = ET.fromstring(data)
                        set_inline_cell(root, 2, "A2", "Captain Mira")
                        set_inline_cell(root, 2, "B2", "Mira-sama")
                        set_inline_cell(root, 3, "A3", "Ren")
                        data = ET.tostring(root, encoding="utf-8", xml_declaration=True)
                    target.writestr(item, data)

            document = read_character_workbook(edited)
            self.assertEqual(document["characters"][0]["full_name"], "Captain Mira")
            self.assertEqual(document["characters"][0]["aliases"], ["Mira-sama"])
            self.assertEqual(document["characters"][1]["full_name"], "Ren")
            self.assertEqual(document["dialogue_rows"][1]["GPT Assigned Character"], "Captain Mira")
            self.assertEqual(
                document["dialogue_rows"][1]["GPT Assigned Characters (JSON)"],
                '[ "Captain Mira", "Ren" ]',
            )
            self.assertEqual(document["dialogue_rows"][1]["GPT Multi-Speaker Mode"], "chorus")
            self.assertEqual(document["dialogue_rows"][1]["GPT Confidence (0–1)"], "0.93")
            plan = plan_character_workbook_import(
                document, series="Silver Archive", book_title="The Silver Archive",
                registry_rows=[{
                    "id": "library-mira", "series": "Silver Archive",
                    "primary_name": "Mira", "aliases": ["Captain Mira"],
                    "voice_name": "Mira Voice", "identity_variant": "",
                }],
                project_characters=[], chapter_id="chapter-001",
                chapter_revision="revision-abc", current_passages=passages,
                current_assignments=[],
            )
            self.assertTrue(plan["ready"], plan["issues"])
            self.assertEqual(plan["assignments"][0]["speaker"], "Mira")
            self.assertEqual(plan["assignments"][0]["speakers"], ["Mira", "Ren"])
            self.assertEqual(plan["assignments"][0]["multi_speaker_mode"], "chorus")
            self.assertEqual(plan["characters"][0]["action"], "merge")

    def test_import_plan_merges_existing_alias_into_series_canonical_character(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, _text, passages = self._export(Path(tmp))
            document = read_character_workbook(path)
            document["characters"] = [{
                "full_name": "Captain Mira",
                "aliases": ["Mira-sama", "The Captain"],
                "version": "",
                "notes": "The same adult character.",
            }]
            document["dialogue_rows"][1]["GPT Assigned Character"] = "Captain Mira"
            document["dialogue_rows"][1]["GPT Confidence (0–1)"] = "0.93"
            plan = plan_character_workbook_import(
                document,
                series="Silver Archive",
                registry_rows=[{
                    "id": "library-mira", "series": "Silver Archive",
                    "primary_name": "Mira", "aliases": ["Captain Mira"],
                    "voice_name": "Mira Voice", "identity_variant": "",
                }],
                project_characters=[],
                chapter_id="chapter-001",
                chapter_revision="revision-abc",
                current_passages=passages,
                current_assignments=[],
            )
            self.assertTrue(plan["ready"], plan["issues"])
            self.assertEqual(plan["characters"][0]["canonical_name"], "Mira")
            self.assertEqual(plan["characters"][0]["action"], "merge")
            self.assertIn("Mira-sama", plan["characters"][0]["aliases"])
            self.assertEqual(plan["assignments"][0]["speaker"], "Mira")


    def test_new_imported_full_name_matching_existing_primary_becomes_alias(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, _text, passages = self._export(Path(tmp))
            document = read_character_workbook(path)
            document["characters"] = [{
                "full_name": "Captain Mira", "aliases": ["Mira", "The Captain"],
                "version": "", "notes": "",
            }]
            document["dialogue_rows"][1]["GPT Assigned Character"] = "Captain Mira"
            document["dialogue_rows"][1]["GPT Confidence (0–1)"] = "0.93"
            plan = plan_character_workbook_import(
                document, series="Silver Archive",
                registry_rows=[{
                    "id": "library-mira", "series": "Silver Archive",
                    "primary_name": "Mira", "aliases": [],
                    "voice_name": "Mira Voice",
                }],
                project_characters=[], chapter_id="chapter-001",
                chapter_revision="revision-abc", current_passages=passages,
                current_assignments=[],
            )
            self.assertTrue(plan["ready"], plan["issues"])
            self.assertEqual(plan["characters"][0]["canonical_name"], "Mira")
            self.assertIn("Captain Mira", plan["characters"][0]["aliases"])
            self.assertIn("The Captain", plan["characters"][0]["aliases"])
            self.assertEqual(plan["assignments"][0]["speaker"], "Mira")

    def test_import_plan_keeps_younger_version_as_separate_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, _text, passages = self._export(Path(tmp))
            document = read_character_workbook(path)
            document["characters"] = [{
                "full_name": "Mira",
                "aliases": ["Young Mira", "Childhood Mira"],
                "version": "Younger Version",
                "notes": "",
            }]
            document["dialogue_rows"][1]["GPT Assigned Character"] = "Mira (Younger Version)"
            document["dialogue_rows"][1]["GPT Confidence (0–1)"] = "0.93"
            plan = plan_character_workbook_import(
                document,
                series="Silver Archive",
                registry_rows=[{
                    "id": "library-mira", "series": "Silver Archive",
                    "primary_name": "Mira", "aliases": ["Captain Mira"],
                    "voice_name": "Mira Voice",
                }],
                project_characters=[],
                chapter_id="chapter-001",
                chapter_revision="revision-abc",
                current_passages=passages,
                current_assignments=[],
            )
            self.assertTrue(plan["ready"], plan["issues"])
            self.assertEqual(plan["characters"][0]["canonical_name"], "Mira (Younger Version)")
            self.assertEqual(plan["characters"][0]["action"], "create")
            self.assertEqual(plan["assignments"][0]["speaker"], "Mira (Younger Version)")


    def test_import_plan_blocks_dialogue_without_character_and_preserves_known_existing_assignment(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, _text, passages = self._export(Path(tmp))
            document = read_character_workbook(path)
            document["characters"] = [{
                "full_name": "Mira", "aliases": ["Captain Mira"],
                "version": "", "notes": "",
            }]
            plan = plan_character_workbook_import(
                document, series="Silver Archive",
                registry_rows=[{
                    "id": "library-mira", "series": "Silver Archive",
                    "primary_name": "Mira", "aliases": ["Captain Mira"],
                }],
                project_characters=[], chapter_id="chapter-001",
                chapter_revision="revision-abc", current_passages=passages,
                current_assignments=[],
            )
            self.assertFalse(plan["ready"])
            self.assertEqual(plan["assignments"], [])
            self.assertTrue(any(
                "has no confirmed character assignment" in issue and "ps_dialogue" in issue
                for issue in plan["issues"]
            ))

            existing_assignment = {
                "start": passages[1]["start"], "end": passages[1]["end"],
                "text": passages[1]["text"], "speakers": ["Captain Mira"],
                "source": "manual", "series": "Silver Archive",
            }
            preserved = plan_character_workbook_import(
                document, series="Silver Archive",
                registry_rows=[{
                    "id": "library-mira", "series": "Silver Archive",
                    "primary_name": "Mira", "aliases": ["Captain Mira"],
                }],
                project_characters=[], chapter_id="chapter-001",
                chapter_revision="revision-abc", current_passages=passages,
                current_assignments=[existing_assignment],
            )
            self.assertTrue(preserved["ready"], preserved["issues"])
            self.assertEqual(preserved["assignments"], [])

    def test_complete_book_blank_dialogue_does_not_replace_empty_manual_assignment_with_third_person(self):
        with tempfile.TemporaryDirectory() as tmp:
            _path, chapters, _passages, document = self._complete_book_fixture(Path(tmp))
            target = next(row for row in chapters[1]["current_passages"] if row["passage_id"] == "p2-dialogue")
            target_assignment = {
                "start": target["start"], "end": target["end"], "text": target["text"],
                "speakers": [], "source": "manual", "series": "Silver Archive",
            }
            chapters[1]["current_assignments"] = [target_assignment]
            plan = plan_complete_book_character_workbook_import(
                document,
                series="Silver Archive",
                book_title="The Silver Archive",
                registry_rows=[],
                project_characters=[],
                current_chapters=chapters,
            )
            self.assertFalse(plan["ready"])
            self.assertFalse(any(
                row["passage_id"] == "p2-dialogue" and row["speaker"] == "Third Person"
                for row in plan["assignments"]
            ))
            self.assertTrue(any(
                "has no confirmed character assignment" in issue and "p2-dialogue" in issue
                for issue in plan["issues"]
            ))

    def test_import_plan_requires_explicit_gpt_confidence_for_new_assignments(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, _text, passages = self._export(Path(tmp))
            document = read_character_workbook(path)
            document["characters"] = [{
                "full_name": "Mira", "aliases": [], "version": "", "notes": "",
            }]
            document["dialogue_rows"][1]["GPT Assigned Character"] = "Mira"
            document["dialogue_rows"][1]["GPT Confidence (0–1)"] = ""
            plan = plan_character_workbook_import(
                document, series="Silver Archive", registry_rows=[],
                project_characters=[], chapter_id="chapter-001",
                chapter_revision="revision-abc", current_passages=passages,
                current_assignments=[],
            )
            self.assertFalse(plan["ready"])
            self.assertEqual(plan["assignments"], [])
            self.assertTrue(any("blank confidence is not accepted" in issue for issue in plan["issues"]))

    def test_import_plan_rejects_overlong_character_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, _text, passages = self._export(Path(tmp))
            document = read_character_workbook(path)
            document["characters"] = [{
                "full_name": "M" * 161, "aliases": [], "version": "", "notes": "",
            }]
            plan = plan_character_workbook_import(
                document, series="Silver Archive", registry_rows=[],
                project_characters=[], chapter_id="chapter-001",
                chapter_revision="revision-abc", current_passages=passages,
                current_assignments=[],
            )
            self.assertFalse(plan["ready"])
            self.assertTrue(any("160 characters or fewer" in issue for issue in plan["issues"]))

    def test_workbook_plan_fingerprint_is_stable_and_changes_with_identity_decisions(self):
        plan = {
            "ready": True, "issues": [],
            "characters": [{
                "canonical_name": "Mira", "identity_variant": "",
                "aliases": ["Captain Mira"], "action": "merge", "library_id": "mira-id",
            }],
            "assignments": [{"passage_id": "p1", "speaker": "Mira", "confidence": 0.93}],
            "summary": {"matched_characters": 1, "dialogue_assignments": 1},
        }
        fingerprint = character_workbook_plan_fingerprint(plan)
        self.assertEqual(fingerprint, character_workbook_plan_fingerprint(dict(plan)))
        changed = {
            **plan,
            "characters": [{**plan["characters"][0], "library_id": "different-id"}],
        }
        self.assertNotEqual(fingerprint, character_workbook_plan_fingerprint(changed))
        changed_assignment = {
            **plan,
            "assignments": [{**plan["assignments"][0], "speaker": "Ren"}],
        }
        self.assertNotEqual(fingerprint, character_workbook_plan_fingerprint(changed_assignment))
        plan_with_rebase = {
            **plan,
            "passage_rebases": [{
                "workbook_passage_id": "retired-p1",
                "current_passage_id": "p1",
                "chapter_id": "chapter-001",
                "start": 18,
                "end": 42,
            }],
        }
        rebase_fingerprint = character_workbook_plan_fingerprint(plan_with_rebase)
        changed_rebase = {
            **plan_with_rebase,
            "passage_rebases": [{
                **plan_with_rebase["passage_rebases"][0],
                "current_passage_id": "different-current-passage",
            }],
        }
        self.assertNotEqual(
            rebase_fingerprint,
            character_workbook_plan_fingerprint(changed_rebase),
            "The reviewed token must cover the exact source-to-current Passage ID mapping.",
        )
        plan_with_verified_mapping = {
            **plan_with_rebase,
            "passage_mappings": [{
                "workbook_passage_id": "retired-p1",
                "current_passage_id": "p1",
                "chapter_id": "chapter-001",
                "start": 18,
                "end": 42,
                "text": "“Mira, listen!”",
            }],
        }
        mapping_fingerprint = character_workbook_plan_fingerprint(plan_with_verified_mapping)
        changed_mapping = {
            **plan_with_verified_mapping,
            "passage_mappings": [{
                **plan_with_verified_mapping["passage_mappings"][0],
                "current_passage_id": "another-passage",
            }],
        }
        self.assertNotEqual(
            mapping_fingerprint,
            character_workbook_plan_fingerprint(changed_mapping),
            "The reviewed token must cover every verified workbook-to-source mapping.",
        )

    def test_dialogue_speaker_must_appear_in_character_register(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, _text, passages = self._export(Path(tmp))
            document = read_character_workbook(path)
            document["dialogue_rows"][1]["GPT Assigned Character"] = "Mira"
            document["dialogue_rows"][1]["GPT Confidence (0–1)"] = "0.93"
            plan = plan_character_workbook_import(
                document, series="Silver Archive",
                registry_rows=[{
                    "id": "library-mira", "series": "Silver Archive",
                    "primary_name": "Mira", "aliases": [],
                }],
                project_characters=[], chapter_id="chapter-001",
                chapter_revision="revision-abc", current_passages=passages,
                current_assignments=[],
            )
            self.assertFalse(plan["ready"])
            self.assertTrue(any("not listed in Character Register" in issue for issue in plan["issues"]))

    def test_import_plan_blocks_alias_collision_and_stale_chapter_revision(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, _text, passages = self._export(Path(tmp))
            document = read_character_workbook(path)
            document["characters"] = [{
                "full_name": "Captain Mira", "aliases": [], "version": "", "notes": "",
            }]
            plan = plan_character_workbook_import(
                document,
                series="Silver Archive",
                registry_rows=[
                    {"id": "mira", "series": "Silver Archive", "primary_name": "Mira",
                     "aliases": ["Captain Mira"]},
                    {"id": "ren", "series": "Silver Archive", "primary_name": "Ren",
                     "aliases": ["Captain Mira"]},
                ],
                project_characters=[],
                chapter_id="chapter-001",
                chapter_revision="revision-abc",
                current_passages=passages,
                current_assignments=[],
            )
            self.assertFalse(plan["ready"])
            self.assertTrue(any("multiple existing" in issue for issue in plan["issues"]))

            stale = read_character_workbook(path)
            stale["dialogue_rows"][1]["GPT Assigned Character"] = "Mira"
            with self.assertRaisesRegex(ValueError, "changed after export"):
                plan_character_workbook_import(
                    stale,
                    series="Silver Archive",
                    registry_rows=[],
                    project_characters=[],
                    chapter_id="chapter-001",
                    chapter_revision="changed-revision",
                    current_passages=passages,
                    current_assignments=[],
                )


    def test_import_plan_rejects_removed_passage_rows_and_edited_reference_headers(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, _text, passages = self._export(Path(tmp))
            document = read_character_workbook(path)
            document["dialogue_rows"].pop()
            plan = plan_character_workbook_import(
                document, series="Silver Archive", registry_rows=[], project_characters=[],
                chapter_id="chapter-001", chapter_revision="revision-abc",
                current_passages=passages, current_assignments=[],
            )
            self.assertFalse(plan["ready"])
            self.assertTrue(any("missing from the workbook" in issue for issue in plan["issues"]))

    def test_import_plan_rebases_retired_passage_id_using_exact_current_text_and_offsets(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, _text, passages = self._export(Path(tmp))
            document = read_character_workbook(path)
            document["characters"] = [{
                "full_name": "Mira", "aliases": [], "version": "", "notes": "",
            }]
            dialogue_row = document["dialogue_rows"][1]
            dialogue_row["Passage ID"] = "retired-dialogue-passage"
            dialogue_row["GPT Assigned Character"] = "Mira"
            dialogue_row["GPT Confidence (0–1)"] = "0.97"

            plan = plan_character_workbook_import(
                document, series="Silver Archive", registry_rows=[],
                project_characters=[], chapter_id="chapter-001",
                chapter_revision="revision-abc", current_passages=passages,
                current_assignments=[],
            )

            self.assertTrue(plan["ready"], plan["issues"])
            self.assertEqual(len(plan["assignments"]), 1)
            self.assertEqual(plan["assignments"][0]["passage_id"], "ps_dialogue")
            self.assertEqual(plan["assignments"][0]["speaker"], "Mira")
            self.assertEqual(len(plan["passage_rebases"]), 1)
            self.assertEqual(plan["passage_rebases"][0]["workbook_passage_id"], "retired-dialogue-passage")
            self.assertEqual(plan["passage_rebases"][0]["current_passage_id"], "ps_dialogue")
            self.assertIn(
                ("retired-dialogue-passage", "ps_dialogue"),
                [
                    (row["workbook_passage_id"], row["current_passage_id"])
                    for row in plan["passage_mappings"]
                ],
            )

    def test_import_plan_rebases_reused_passage_id_by_unique_exact_source_span(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, _text, passages = self._export(Path(tmp))
            document = read_character_workbook(path)
            document["characters"] = [{
                "full_name": "Mira", "aliases": [], "version": "", "notes": "",
            }]
            dialogue_row = document["dialogue_rows"][1]
            dialogue_row["GPT Assigned Character"] = "Mira"
            dialogue_row["GPT Confidence (0–1)"] = "0.97"

            # The old dialogue ID has been reused for a different current span.
            # The original dialogue's exact text and offsets still identify one
            # current passage, now with a regenerated ID.
            reused_id_on_wrong_span = dict(passages[0])
            reused_id_on_wrong_span["passage_id"] = dialogue_row["Passage ID"]
            exact_dialogue_with_new_id = dict(passages[1])
            exact_dialogue_with_new_id["passage_id"] = "ps_dialogue_current"

            plan = plan_character_workbook_import(
                document,
                series="Silver Archive",
                registry_rows=[],
                project_characters=[],
                chapter_id="chapter-001",
                chapter_revision="revision-abc",
                current_passages=[reused_id_on_wrong_span, exact_dialogue_with_new_id],
                current_assignments=[],
            )

            self.assertTrue(plan["ready"], plan["issues"])
            self.assertEqual(
                [(row["passage_id"], row["speaker"]) for row in plan["assignments"]],
                [("ps_dialogue_current", "Mira")],
            )
            rebases = {
                (row["workbook_passage_id"], row["current_passage_id"])
                for row in plan["passage_rebases"]
            }
            self.assertIn(("ps_dialogue", "ps_dialogue_current"), rebases)
            self.assertEqual(len(plan["passage_mappings"]), 2)

    def test_import_plan_preserves_exact_manual_assignment_when_passage_id_is_reissued(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, _text, passages = self._export(Path(tmp))
            document = read_character_workbook(path)
            document["characters"] = [{
                "full_name": "Mira", "aliases": [], "version": "", "notes": "",
            }]
            dialogue_row = document["dialogue_rows"][1]
            dialogue_row["Passage ID"] = "retired-dialogue-passage"
            dialogue_row["GPT Assigned Character"] = ""
            dialogue_row["GPT Confidence (0–1)"] = ""
            existing_manual = {
                "passage_id": "retired-dialogue-passage",
                "chapter_revision": "revision-abc",
                "start": passages[1]["start"],
                "end": passages[1]["end"],
                "text": passages[1]["text"],
                "speaker": "Mira",
                "speakers": ["Mira"],
                "source": "manual",
                "series": "Silver Archive",
            }

            plan = plan_character_workbook_import(
                document, series="Silver Archive", registry_rows=[],
                project_characters=[], chapter_id="chapter-001",
                chapter_revision="revision-abc", current_passages=passages,
                current_assignments=[existing_manual],
            )

            self.assertTrue(plan["ready"], plan["issues"])
            self.assertEqual(plan["assignments"], [])
            self.assertEqual(plan["passage_rebases"][0]["current_passage_id"], "ps_dialogue")

    def test_import_plan_keeps_existing_assignment_that_uses_an_alias(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, _text, passages = self._export(Path(tmp))
            document = read_character_workbook(path)
            document["characters"] = [{
                "full_name": "Captain Mira", "aliases": ["Mira-sama"],
                "version": "", "notes": "",
            }]
            document["dialogue_rows"][1]["GPT Assigned Character"] = "Captain Mira"
            document["dialogue_rows"][1]["GPT Confidence (0–1)"] = "0.93"
            current_assignment = {
                "start": passages[1]["start"], "end": passages[1]["end"],
                "text": passages[1]["text"], "speakers": ["Mira-sama"],
                "source": "manual", "series": "Silver Archive",
            }
            plan = plan_character_workbook_import(
                document, series="Silver Archive",
                registry_rows=[{
                    "id": "library-mira", "series": "Silver Archive",
                    "primary_name": "Mira", "aliases": ["Captain Mira", "Mira-sama"],
                    "voice_name": "Mira Voice",
                }],
                project_characters=[], chapter_id="chapter-001",
                chapter_revision="revision-abc", current_passages=passages,
                current_assignments=[current_assignment],
            )
            self.assertTrue(plan["ready"], plan["issues"])
            self.assertEqual(plan["assignments"], [])
            self.assertEqual(len(plan["preserved_assignments"]), 1)
            self.assertEqual(plan["preserved_assignments"][0]["speakers"], ["Mira"])
            self.assertTrue(plan["preserved_assignments"][0]["protected"])
            self.assertTrue(plan["partial_ready"])

    def test_import_plan_blocks_recovery_bin_identity_collisions(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, _text, passages = self._export(Path(tmp))
            document = read_character_workbook(path)
            document["characters"] = [{
                "full_name": "Captain Mira", "aliases": ["Mira-sama"], "version": "", "notes": "",
            }]
            plan = plan_character_workbook_import(
                document, series="Silver Archive", book_title="The Silver Archive",
                registry_rows=[{
                    "id": "library-mira", "series": "Silver Archive",
                    "primary_name": "Mira", "aliases": ["Captain Mira"], "identity_variant": "",
                }],
                deleted_registry_rows=[{
                    "id": "deleted-old", "series": "Silver Archive",
                    "primary_name": "Old Mira", "aliases": ["Mira-sama"],
                }],
                project_characters=[], chapter_id="chapter-001",
                chapter_revision="revision-abc", current_passages=passages,
                current_assignments=[],
            )
            self.assertFalse(plan["ready"])
            self.assertTrue(any("Recovery Bin" in issue for issue in plan["issues"]))

    def test_import_plan_blocks_duplicate_project_cast_identity_before_commit(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, _text, passages = self._export(Path(tmp))
            document = read_character_workbook(path)
            document["characters"] = [{
                "full_name": "Mira", "aliases": [], "version": "", "notes": "",
            }]
            duplicate_cast = [
                {"name": "Mira", "series": "Silver Archive", "aliases": []},
                {"name": "Mira", "series": "Silver Archive", "aliases": []},
            ]
            plan = plan_character_workbook_import(
                document, series="Silver Archive", registry_rows=[],
                project_characters=duplicate_cast, chapter_id="chapter-001",
                chapter_revision="revision-abc", current_passages=passages,
                current_assignments=[],
            )
            self.assertFalse(plan["ready"])
            self.assertTrue(any("Duplicate project Character Studio cast" in issue for issue in plan["issues"]))

    def test_import_plan_rejects_workbook_from_different_book(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, _text, passages = self._export(Path(tmp))
            document = read_character_workbook(path)
            with self.assertRaisesRegex(ValueError, "different book"):
                plan_character_workbook_import(
                    document, series="Silver Archive", book_title="Another Book",
                    registry_rows=[], project_characters=[], chapter_id="chapter-001",
                    chapter_revision="revision-abc", current_passages=passages,
                    current_assignments=[],
                )

    def test_character_register_accepts_alias_columns_above_thirty(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, _text, _passages = self._export(Path(tmp))
            edited = Path(tmp) / "extended-alias-register.xlsx"
            ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"

            def set_inline_cell(root, row_number, reference, value):
                sheet_data = root.find("%ssheetData" % ns)
                row = next((item for item in sheet_data.findall("%srow" % ns)
                            if item.get("r") == str(row_number)), None)
                if row is None:
                    row = ET.SubElement(sheet_data, ns + "row", {"r": str(row_number)})
                cell = next((item for item in row.findall("%sc" % ns)
                             if item.get("r") == reference), None)
                if cell is None:
                    cell = ET.SubElement(row, ns + "c", {"r": reference})
                else:
                    cell.clear()
                    cell.set("r", reference)
                cell.set("t", "inlineStr")
                inline = ET.SubElement(cell, ns + "is")
                ET.SubElement(inline, ns + "t").text = value

            with ZipFile(path, "r") as source, ZipFile(edited, "w", ZIP_DEFLATED) as target:
                for item in source.infolist():
                    data = source.read(item.filename)
                    if item.filename == "xl/worksheets/sheet2.xml":
                        root = ET.fromstring(data)
                        set_inline_cell(root, 1, "AH1", "Alias 31")
                        set_inline_cell(root, 2, "A2", "Mira")
                        set_inline_cell(root, 2, "AH2", "Thirty-First Alias")
                        dimension = root.find("%sdimension" % ns)
                        if dimension is not None:
                            dimension.set("ref", "A1:AH2")
                        data = ET.tostring(root, encoding="utf-8", xml_declaration=True)
                    target.writestr(item, data)

            document = read_character_workbook(edited)
            self.assertEqual(len(document["characters"]), 1)
            self.assertEqual(document["characters"][0]["full_name"], "Mira")
            self.assertEqual(document["characters"][0]["aliases"], ["Thirty-First Alias"])

    def test_registry_merge_accepts_more_than_five_aliases_and_preserves_voice(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp) / "characters.json"
            from app.core.character_library import sync_characters
            sync_characters(
                "Silver Archive",
                [{"name": "Mira", "aliases": ["Captain Mira"], "voice": "Mira Voice"}],
                path=store,
            )
            before = list_characters(series="Silver Archive", path=store)
            aliases = ["Mira Name %d" % index for index in range(1, 18)]
            merged = merge_imported_character_records(
                "Silver Archive",
                [{
                    "canonical_name": "Mira", "identity_base_name": "Mira",
                    "identity_variant": "", "aliases": aliases,
                    "library_id": before[0]["id"], "notes": "",
                }],
                path=store,
            )
            saved = list_characters(series="Silver Archive", path=store)
            self.assertEqual(len(saved), 1)
            self.assertEqual(saved[0]["voice_name"], "Mira Voice")
            self.assertTrue(set(aliases).issubset(set(saved[0]["aliases"])))
            self.assertEqual(len(merged), 1)


    def _complete_book_fixture(self, folder: Path):
        chapters = []
        all_passages = []
        source_specs = [
            (1, "chapter-001", "The Arrival", "revision-001",
             "“Mira, listen!”\nThe corridor was silent.",
             [("p1-dialogue", "“Mira, listen!”", "character_dialogue"),
              ("p1-narration", "The corridor was silent.", "narration")]),
            (2, "chapter-002", "The Warning", "revision-002",
             "“Captain Mira, wait!”\nShe turned back.",
             [("p2-dialogue", "“Captain Mira, wait!”", "character_dialogue"),
              ("p2-narration", "She turned back.", "narration")]),
        ]
        for number, chapter_id, title, revision, text, specs in source_specs:
            passages = []
            for passage_id, passage_text, kind in specs:
                start = text.index(passage_text)
                row = {
                    "passage_id": passage_id,
                    "chapter_id": chapter_id,
                    "chapter_number": number,
                    "chapter_title": title,
                    "chapter_revision": revision,
                    "start": start,
                    "end": start + len(passage_text),
                    "text": passage_text,
                    "kind": kind,
                    "speakers": [],
                }
                passages.append(row)
                all_passages.append(row)
            chapters.append({
                "chapter_id": chapter_id,
                "chapter_number": number,
                "chapter_title": title,
                "chapter_revision": revision,
                "text": text,
                "current_passages": passages,
                "current_assignments": [],
            })
        metadata = {
            "project_title": "The Silver Archive",
            "author": "A. Writer",
            "publisher": "North Star Press",
            "language": "English",
            "genre": "Fantasy",
            "year": "2024",
            "series_name": "Silver Archive",
            "series_volume": "Volume 2",
            "series_character_reference": [{
                "primary_name": "Mira",
                "aliases": ["Captain Mira", "Mira-sama"],
                "identity_base_name": "Mira",
                "identity_variant": "",
                "voice_name": "Do not export voice assets or local profile data",
            }],
        }
        path = folder / "complete-book.xlsx"
        path.write_bytes(create_complete_book_character_workbook_bytes(metadata, chapters, all_passages))
        document = read_character_workbook(path)
        return path, chapters, all_passages, document

    def test_complete_book_v2_reader_rejects_missing_source_correction_history_sheet(self):
        with tempfile.TemporaryDirectory() as tmp:
            original, _chapters, _passages, _document = self._complete_book_fixture(Path(tmp))
            damaged = Path(tmp) / "missing-history.xlsx"
            main_ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
            rel_ns = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
            package_ns = "{http://schemas.openxmlformats.org/package/2006/relationships}"
            with ZipFile(original, "r") as source, ZipFile(damaged, "w", ZIP_DEFLATED) as target:
                workbook_xml = ET.fromstring(source.read("xl/workbook.xml"))
                relationships_xml = ET.fromstring(source.read("xl/_rels/workbook.xml.rels"))
                history_sheet = next(
                    sheet for sheet in workbook_xml.findall(".//" + main_ns + "sheet")
                    if sheet.get("name") == "Source Correction History"
                )
                relationship_id = history_sheet.get(rel_ns + "id")
                relationship = next(
                    item for item in relationships_xml.findall(package_ns + "Relationship")
                    if item.get("Id") == relationship_id
                )
                history_target = relationship.get("Target").lstrip("/")
                if not history_target.startswith("xl/"):
                    history_target = "xl/" + history_target
                workbook_xml.find(".//" + main_ns + "sheets").remove(history_sheet)
                relationships_xml.remove(relationship)
                for item in source.infolist():
                    if item.filename == history_target:
                        continue
                    data = source.read(item.filename)
                    if item.filename == "xl/workbook.xml":
                        data = ET.tostring(workbook_xml, encoding="utf-8", xml_declaration=True)
                    elif item.filename == "xl/_rels/workbook.xml.rels":
                        data = ET.tostring(relationships_xml, encoding="utf-8", xml_declaration=True)
                    target.writestr(item, data)
            with self.assertRaisesRegex(ValueError, "Source Correction History"):
                read_character_workbook(damaged)

    def test_complete_book_v2_reader_accepts_legacy_export_without_source_correction_history_sheet(self):
        with tempfile.TemporaryDirectory() as tmp:
            original, _chapters, _passages, _document = self._complete_book_fixture(Path(tmp))
            legacy = Path(tmp) / "legacy-v2-without-history.xlsx"
            main_ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
            rel_ns = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
            package_ns = "{http://schemas.openxmlformats.org/package/2006/relationships}"
            with ZipFile(original, "r") as source, ZipFile(legacy, "w", ZIP_DEFLATED) as target:
                workbook_xml = ET.fromstring(source.read("xl/workbook.xml"))
                relationships_xml = ET.fromstring(source.read("xl/_rels/workbook.xml.rels"))
                relationships = {
                    item.get("Id"): item
                    for item in relationships_xml.findall(package_ns + "Relationship")
                }
                sheet_targets = {}
                for sheet in workbook_xml.findall(".//" + main_ns + "sheet"):
                    relationship = relationships[sheet.get(rel_ns + "id")]
                    sheet_target = relationship.get("Target").lstrip("/")
                    if not sheet_target.startswith("xl/"):
                        sheet_target = "xl/" + sheet_target
                    sheet_targets[sheet.get("name")] = sheet_target

                history_sheet = next(
                    sheet for sheet in workbook_xml.findall(".//" + main_ns + "sheet")
                    if sheet.get("name") == "Source Correction History"
                )
                history_relationship = relationships[history_sheet.get(rel_ns + "id")]
                workbook_xml.find(".//" + main_ns + "sheets").remove(history_sheet)
                relationships_xml.remove(history_relationship)

                info_target = sheet_targets["Workbook Info"]
                info_xml = ET.fromstring(source.read(info_target))
                sheet_data = info_xml.find(".//" + main_ns + "sheetData")
                # Early v2 workbooks had neither the GPT Prompt Version field nor
                # an instruction referring to a Source Correction History sheet.
                prompt_row = next(row for row in sheet_data.findall(main_ns + "row") if row.get("r") == "18")
                sheet_data.remove(prompt_row)
                instruction_row = next(row for row in sheet_data.findall(main_ns + "row") if row.get("r") == "19")
                instruction_cell = next(cell for cell in instruction_row.findall(main_ns + "c") if cell.get("r") == "B19")
                instruction_cell.clear()
                instruction_cell.set("r", "B19")
                instruction_cell.set("t", "inlineStr")
                inline = ET.SubElement(instruction_cell, main_ns + "is")
                ET.SubElement(inline, main_ns + "t").text = "Legacy complete-book workbook instructions."

                for item in source.infolist():
                    if item.filename == sheet_targets["Source Correction History"]:
                        continue
                    data = source.read(item.filename)
                    if item.filename == "xl/workbook.xml":
                        data = ET.tostring(workbook_xml, encoding="utf-8", xml_declaration=True)
                    elif item.filename == "xl/_rels/workbook.xml.rels":
                        data = ET.tostring(relationships_xml, encoding="utf-8", xml_declaration=True)
                    elif item.filename == info_target:
                        data = ET.tostring(info_xml, encoding="utf-8", xml_declaration=True)
                    target.writestr(item, data)

            document = read_character_workbook(legacy)
            self.assertEqual(document["schema_version"], 2)
            self.assertEqual(document["source_correction_history"], [])
            self.assertEqual(len(document["chapter_references"]), 2)
            self.assertNotIn("GPT Prompt Version", document["info"])
            self.assertNotIn("Source Correction History", document["info"].get("Instructions", ""))
            self.assertEqual(len(document["dialogue_rows"]), 4)

    def test_complete_book_v2_exports_all_chapters_context_passages_and_separate_series_reference(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, chapters, passages, document = self._complete_book_fixture(Path(tmp))
            with ZipFile(path, "r") as archive:
                ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
                relationship_ns = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
                package_ns = "{http://schemas.openxmlformats.org/package/2006/relationships}"
                book_xml = ET.fromstring(archive.read("xl/workbook.xml"))
                relationship_xml = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
                relationships = {
                    item.get("Id"): item.get("Target")
                    for item in relationship_xml.findall(package_ns + "Relationship")
                }
                sheet_targets = {}
                for sheet in book_xml.findall(".//" + ns + "sheet"):
                    target = relationships[sheet.get(relationship_ns + "id")]
                    target = target.lstrip("/")
                    if not target.startswith("xl/"):
                        target = "xl/" + target
                    sheet_targets[sheet.get("name")] = target

                names = [sheet.get("name") for sheet in book_xml.findall(".//" + ns + "sheet")]
                self.assertEqual(names, [
                    "GPT Prompt", "Dialogue Assignment", "Dialogue Split Corrections", "Character Register",
                    "Speaker Roles", "Source Correction History",
                    "Chapter Register", "Chapter Context", "Series Character Reference", "Workbook Info",
                ])
                prompt_xml = ET.fromstring(archive.read(sheet_targets["GPT Prompt"]))
                prompt_text = "\n".join(
                    node.text or "" for node in prompt_xml.iter(ns + "t")
                )
                prompt_lower = prompt_text.casefold()
                self.assertIn("review required", prompt_lower)
                self.assertIn("does not mean the speaker is unknowable", prompt_lower)
                self.assertIn("newly split dialogue rows are independent turns", prompt_lower)
                self.assertIn("do not change passage id", prompt_lower)
                self.assertIn("dialogue split corrections", prompt_lower)
                self.assertIn("gpt assigned characters (json)", prompt_lower)
                self.assertGreater(len(prompt_text.splitlines()), 20)
                self.assertGreater(archive.getinfo(sheet_targets["Chapter Context"]).file_size, 0)
                self.assertGreater(archive.getinfo(sheet_targets["Series Character Reference"]).file_size, 0)
            self.assertEqual(document["schema_version"], 2)
            self.assertEqual(document["info"]["Export Scope"], "complete_book")
            self.assertEqual(document["info"]["Author"], "A. Writer")
            self.assertEqual(document["info"]["Publisher"], "North Star Press")
            self.assertEqual(document["info"]["Language"], "English")
            self.assertEqual(document["info"]["Genre"], "Fantasy")
            self.assertEqual(document["info"]["Publication Year"], "2024")
            self.assertEqual(document["info"]["Series Volume"], "Volume 2")
            self.assertIn("GPT Prompt", document["info"]["Instructions"])
            self.assertEqual(document["info"]["GPT Prompt Version"], "2.5")
            self.assertEqual(len(document["chapter_references"]), 2)
            self.assertEqual(len(document["dialogue_rows"]), len(passages))
            self.assertEqual(document["chapter_references"][0]["chapter_number"], 1)
            self.assertEqual(document["chapter_references"][1]["chapter_number"], 2)
            self.assertEqual(document["series_character_reference"][0]["canonical_name"], "Mira")
            self.assertEqual(document["series_character_reference"][0]["aliases"], ["Captain Mira", "Mira-sama"])
            self.assertNotIn("voice_name", document["series_character_reference"][0])
            self.assertEqual(document["characters"], [])


    def test_complete_book_reader_parses_gpt_character_names_aliases_and_book_inclusion_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            original, chapters, _passages, _document = self._complete_book_fixture(Path(tmp))
            edited = Path(tmp) / "gpt-filled-book.xlsx"
            ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"

            def set_inline_cell(root, row_number, reference, value):
                row = root.find(".//%srow[@r='%s']" % (ns, row_number))
                self.assertIsNotNone(row)
                cell = next((item for item in row.findall("%sc" % ns)
                             if item.get("r") == reference), None)
                if cell is None:
                    cell = ET.SubElement(row, ns + "c", {"r": reference})
                else:
                    cell.clear()
                    cell.set("r", reference)
                cell.set("t", "inlineStr")
                inline = ET.SubElement(cell, ns + "is")
                text_node = ET.SubElement(inline, ns + "t")
                text_node.text = value

            with ZipFile(original, "r") as source, ZipFile(edited, "w", ZIP_DEFLATED) as target:
                book_xml = ET.fromstring(source.read("xl/workbook.xml"))
                relationship_xml = ET.fromstring(source.read("xl/_rels/workbook.xml.rels"))
                relationship_ns = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
                package_ns = "{http://schemas.openxmlformats.org/package/2006/relationships}"
                relationships = {
                    item.get("Id"): item.get("Target")
                    for item in relationship_xml.findall(package_ns + "Relationship")
                }
                sheet_targets = {}
                for sheet in book_xml.findall(".//%s%s" % (ns, "sheet")):
                    path = relationships[sheet.get(relationship_ns + "id")].lstrip("/")
                    if not path.startswith("xl/"):
                        path = "xl/" + path
                    sheet_targets[sheet.get("name")] = path

                for item in source.infolist():
                    data = source.read(item.filename)
                    if item.filename == sheet_targets["Dialogue Assignment"]:
                        root = ET.fromstring(data)
                        set_inline_cell(root, 2, "G2", "Mira")
                        set_inline_cell(root, 2, "O2", "The direct address confirms the speaker.")
                        row = root.find(".//%srow[@r='2']" % ns)
                        confidence = ET.SubElement(row, ns + "c", {"r": "H2"})
                        ET.SubElement(confidence, ns + "v").text = "0.97"
                        set_inline_cell(
                            root, 4, "O4",
                            "Actual live dialogue; no reliable personal or recurring-role identity established from the full scene; routed to Third Person fallback.",
                        )
                        data = ET.tostring(root, encoding="utf-8", xml_declaration=True)
                    elif item.filename == sheet_targets["Character Register"]:
                        root = ET.fromstring(data)
                        set_inline_cell(root, 2, "A2", "Mira")
                        set_inline_cell(root, 2, "B2", "Captain Mira")
                        set_inline_cell(root, 2, "AH2", "YES")
                        set_inline_cell(root, 3, "A3", "Young Mira")
                        set_inline_cell(root, 3, "AF3", "Younger Version")
                        set_inline_cell(root, 3, "AH3", "NO")
                        data = ET.tostring(root, encoding="utf-8", xml_declaration=True)
                    target.writestr(item, data)

            parsed = read_character_workbook(edited)
            self.assertEqual(parsed["schema_version"], 2)
            self.assertEqual(len(parsed["chapter_references"]), 2)
            self.assertEqual(parsed["characters"][0]["full_name"], "Mira")
            self.assertEqual(parsed["characters"][0]["aliases"], ["Captain Mira"])
            self.assertTrue(parsed["characters"][0]["included_in_book"])
            self.assertEqual(parsed["characters"][1]["version"], "Younger Version")
            self.assertFalse(parsed["characters"][1]["included_in_book"])
            self.assertEqual(parsed["dialogue_rows"][0]["GPT Assigned Character"], "Mira")
            self.assertEqual(parsed["dialogue_rows"][0]["GPT Confidence (0–1)"], "0.97")

            # Exercise the real export -> GPT-edited XLSX -> reader -> planner path.
            # The first dialogue row is named; the exact-matched unidentified second row routes to Third Person.
            plan = plan_complete_book_character_workbook_import(
                parsed,
                series="Silver Archive",
                book_title="The Silver Archive",
                registry_rows=[],
                project_characters=[],
                current_chapters=chapters,
            )
            diagnostics = character_workbook_assignment_diagnostics(parsed, plan)
            self.assertTrue(plan["ready"], plan["issues"])
            self.assertEqual(
                [(row["chapter_id"], row["passage_id"], row["speaker"]) for row in plan["assignments"]],
                [
                    ("chapter-001", "p1-dialogue", "Mira"),
                    ("chapter-002", "p2-dialogue", "Third Person"),
                ],
            )
            self.assertEqual(diagnostics["dialogue_rows"], 2)
            self.assertEqual(diagnostics["dialogue_rows_with_gpt_speakers"], 1)
            self.assertEqual(diagnostics["speaker_rows_exactly_mapped"], 1)
            self.assertEqual(diagnostics["verified_dialogue_assignments"], 2)
            self.assertEqual(diagnostics["third_person_assignments"], 1)
            self.assertEqual(plan["summary"]["third_person_assignments"], 1)
            self.assertEqual(diagnostics["character_register_entries"], 2)


    def test_complete_book_import_plans_cross_chapter_assignments_and_series_merge(self):
        with tempfile.TemporaryDirectory() as tmp:
            _path, chapters, _passages, document = self._complete_book_fixture(Path(tmp))
            document["characters"] = [{
                "full_name": "Mira",
                "aliases": ["Captain Mira", "Mira-sama"],
                "version": "",
                "notes": "Confirmed from the complete narrative.",
                "included_in_book": True,
            }]
            for row in document["dialogue_rows"]:
                if row["Passage ID"] == "p1-dialogue":
                    row["GPT Assigned Character"] = "Mira"
                    row["GPT Confidence (0–1)"] = "0.97"
                elif row["Passage ID"] == "p2-dialogue":
                    row["GPT Assigned Character"] = "Captain Mira"
                    row["GPT Confidence (0–1)"] = "0.94"
            plan = plan_complete_book_character_workbook_import(
                document,
                series="Silver Archive",
                book_title="The Silver Archive",
                registry_rows=[{
                    "id": "library-mira",
                    "series": "Silver Archive",
                    "primary_name": "Mira",
                    "aliases": ["Captain Mira"],
                    "identity_variant": "",
                    "voice_name": "Existing Mira Voice",
                }],
                project_characters=[{
                    "name": "Mira",
                    "series": "Silver Archive",
                    "aliases": ["Captain Mira"],
                    "voice_profile": "Saved Qwen Mira Profile",
                }],
                current_chapters=chapters,
            )
            self.assertTrue(plan["ready"], plan["issues"])
            self.assertEqual(plan["scope"], "book")
            self.assertEqual(plan["summary"]["chapters"], 2)
            self.assertEqual(plan["summary"]["matched_characters"], 1)
            self.assertEqual(plan["summary"]["new_characters"], 0)
            self.assertEqual(plan["summary"]["dialogue_assignments"], 2)
            self.assertEqual(
                [(row["chapter_id"], row["passage_id"], row["speaker"]) for row in plan["assignments"]],
                [
                    ("chapter-001", "p1-dialogue", "Mira"),
                    ("chapter-002", "p2-dialogue", "Mira"),
                ],
            )
            self.assertEqual(plan["characters"][0]["existing_voice_name"], "Existing Mira Voice")
            self.assertEqual(
                character_workbook_plan_fingerprint(plan),
                character_workbook_plan_fingerprint(plan),
            )

    def test_complete_book_import_rebases_retired_ids_only_when_source_spans_are_exact(self):
        with tempfile.TemporaryDirectory() as tmp:
            _path, chapters, _passages, document = self._complete_book_fixture(Path(tmp))
            document["characters"] = [{
                "full_name": "Mira", "aliases": ["Captain Mira"], "version": "",
                "notes": "Confirmed by source context.", "included_in_book": True,
            }]
            for row in document["dialogue_rows"]:
                if row["Passage Type"] == "Dialogue":
                    row["GPT Assigned Character"] = "Mira"
                    row["GPT Confidence (0–1)"] = "0.97"
            first_row = next(row for row in document["dialogue_rows"] if row["Passage ID"] == "p1-dialogue")
            first_row["Passage ID"] = "retired-p1-dialogue"
            plan = plan_complete_book_character_workbook_import(
                document, series="Silver Archive", book_title="The Silver Archive",
                registry_rows=[], project_characters=[], current_chapters=chapters,
            )
            self.assertTrue(plan["ready"], plan["issues"])
            self.assertEqual(
                [(row["chapter_id"], row["passage_id"], row["speaker"]) for row in plan["assignments"]],
                [("chapter-001", "p1-dialogue", "Mira"), ("chapter-002", "p2-dialogue", "Mira")],
            )
            self.assertEqual(
                [(row["workbook_passage_id"], row["current_passage_id"]) for row in plan["passage_rebases"]],
                [("retired-p1-dialogue", "p1-dialogue")],
            )
            verified_mappings = [
                (row["workbook_passage_id"], row["current_passage_id"])
                for row in plan["passage_mappings"]
            ]
            self.assertIn(("retired-p1-dialogue", "p1-dialogue"), verified_mappings)
            self.assertIn(("p2-dialogue", "p2-dialogue"), verified_mappings)

    def test_complete_book_import_reconciles_stale_ai_overlap_only_when_all_impacted_rows_are_confirmed(self):
        with tempfile.TemporaryDirectory() as tmp:
            _path, chapters, _passages, document = self._complete_book_fixture(Path(tmp))
            document["characters"] = [{
                "full_name": "Mira", "aliases": [], "version": "",
                "notes": "Named character confirmed in the source.", "included_in_book": True,
            }]
            for row in document["dialogue_rows"]:
                if row["Passage Type"] == "Dialogue":
                    row["GPT Assigned Character"] = "Mira"
                    row["GPT Confidence (0–1)"] = "0.97"

            first = chapters[0]
            first_dialogue = next(row for row in first["current_passages"] if row["kind"] != "narration")
            stale_end = int(first_dialogue["end"]) + 1
            first["current_assignments"] = [{
                "start": int(first_dialogue["start"]),
                "end": stale_end,
                "text": first["text"][int(first_dialogue["start"]):stale_end],
                "speaker": "Legacy AI speaker",
                "source": "ai",
                "confidence": 0.72,
            }]
            plan = plan_complete_book_character_workbook_import(
                document, series="Silver Archive", book_title="The Silver Archive",
                registry_rows=[], project_characters=[], current_chapters=chapters,
            )
            self.assertTrue(plan["ready"], plan["issues"])
            self.assertEqual(len(plan["superseded_assignments"]), 1)
            self.assertEqual(plan["superseded_assignments"][0]["source"], "ai")
            self.assertEqual(plan["summary"]["saved_assignments_replaced"], 1)
            self.assertEqual(plan["summary"]["dialogue_assignments"], 2)

            first["current_assignments"][0]["source"] = "manual"
            protected = plan_complete_book_character_workbook_import(
                document, series="Silver Archive", book_title="The Silver Archive",
                registry_rows=[], project_characters=[], current_chapters=chapters,
            )
            self.assertFalse(protected["ready"])
            self.assertEqual(protected["superseded_assignments"], [])
            self.assertTrue(any("will not overwrite manual" in issue for issue in protected["issues"]))

    def test_import_plan_removes_only_stale_ai_records_for_verified_embedded_quote_narration(self):
        source = 'She causes these sorts of “accidents” and keeps walking.'
        start = source.index('“accidents”')
        end = start + len('“accidents”')
        quote = source[start:end]
        document = {
            "schema_version": 1,
            "info": {
                "Series Name": "Silver Archive",
                "Book Title": "The Silver Archive",
                "Chapter ID": "chapter-001",
                "Chapter Revision": "revision-001",
            },
            "_active_chapter_text": source,
            "characters": [],
            "dialogue_rows": [{
                "Passage ID": "ps_embedded_quote",
                "Chapter ID": "chapter-001",
                "Chapter Revision (Reference)": "revision-001",
                "Passage Type": "Narration",
                "Dialogue Text": quote,
                "GPT Assigned Character": "Narrator",
                "GPT Confidence (0–1)": "",
                "Start (Reference)": start,
                "End (Reference)": end,
            }],
        }
        current_passages = [{
            "passage_id": "ps_embedded_quote", "chapter_id": "chapter-001",
            "chapter_number": 1, "chapter_title": "The Opening",
            "chapter_revision": "revision-001", "start": start, "end": end,
            "text": quote, "kind": "narration", "source": "automatic_embedded_quote",
            "assignment_state": "narrator",
        }]
        for assignment_source in ("ai", "outsourced"):
            plan = plan_character_workbook_import(
                document, series="Silver Archive", book_title="The Silver Archive",
                registry_rows=[], project_characters=[], chapter_id="chapter-001",
                chapter_revision="revision-001", current_passages=current_passages,
                current_assignments=[{
                    "start": start, "end": end, "text": quote,
                    "speaker": "Legacy AI speaker", "source": assignment_source,
                }],
            )
            self.assertTrue(plan["ready"], plan["issues"])
            self.assertEqual(len(plan["superseded_assignments"]), 1)
            self.assertEqual(plan["superseded_assignments"][0]["source"], assignment_source)
            self.assertEqual(plan["summary"]["saved_assignments_replaced"], 1)

    def test_broad_stale_ai_span_can_be_replaced_across_confirmed_dialogue_and_embedded_narration(self):
        source = '“Mira, I heard you.” She calls it “accidents” and walks away.'
        dialogue = '“Mira, I heard you.”'
        quote = '“accidents”'
        dialogue_start = source.index(dialogue)
        dialogue_end = dialogue_start + len(dialogue)
        quote_start = source.index(quote)
        quote_end = quote_start + len(quote)
        document = {
            "schema_version": 1,
            "info": {
                "Series Name": "Silver Archive", "Book Title": "The Silver Archive",
                "Chapter ID": "chapter-001", "Chapter Revision": "revision-001",
            },
            "_active_chapter_text": source,
            "characters": [{
                "full_name": "Mira", "aliases": [], "version": "",
                "notes": "Confirmed in the source.", "included_in_book": True,
            }],
            "dialogue_rows": [
                {
                    "Passage ID": "ps-dialogue", "Chapter ID": "chapter-001",
                    "Chapter Revision (Reference)": "revision-001",
                    "Passage Type": "Dialogue", "Dialogue Text": dialogue,
                    "GPT Assigned Character": "Mira", "GPT Confidence (0–1)": "0.99",
                    "Start (Reference)": dialogue_start, "End (Reference)": dialogue_end,
                },
                {
                    "Passage ID": "ps-embedded", "Chapter ID": "chapter-001",
                    "Chapter Revision (Reference)": "revision-001",
                    "Passage Type": "Narration", "Dialogue Text": quote,
                    "GPT Assigned Character": "Narrator", "GPT Confidence (0–1)": "",
                    "Start (Reference)": quote_start, "End (Reference)": quote_end,
                },
            ],
        }
        passages = [
            {
                "passage_id": "ps-dialogue", "chapter_id": "chapter-001",
                "chapter_number": 1, "chapter_title": "The Opening",
                "chapter_revision": "revision-001", "start": dialogue_start,
                "end": dialogue_end, "text": dialogue, "kind": "character_dialogue",
                "source": "quoted_or_dash_dialogue", "assignment_state": "pending",
            },
            {
                "passage_id": "ps-embedded", "chapter_id": "chapter-001",
                "chapter_number": 1, "chapter_title": "The Opening",
                "chapter_revision": "revision-001", "start": quote_start,
                "end": quote_end, "text": quote, "kind": "narration",
                "source": "automatic_embedded_quote", "assignment_state": "narrator",
            },
        ]
        stale = {
            "start": dialogue_start, "end": quote_end,
            "text": source[dialogue_start:quote_end],
            "speaker": "Legacy AI speaker", "source": "ai",
        }
        ready = plan_character_workbook_import(
            document, series="Silver Archive", book_title="The Silver Archive",
            registry_rows=[], project_characters=[], chapter_id="chapter-001",
            chapter_revision="revision-001", current_passages=passages,
            current_assignments=[stale],
        )
        self.assertTrue(ready["ready"], ready["issues"])
        self.assertEqual(len(ready["superseded_assignments"]), 1)
        self.assertEqual(ready["assignments"][0]["speaker"], "Mira")

        manual = {**stale, "source": "manual"}
        protected = plan_character_workbook_import(
            document, series="Silver Archive", book_title="The Silver Archive",
            registry_rows=[], project_characters=[], chapter_id="chapter-001",
            chapter_revision="revision-001", current_passages=passages,
            current_assignments=[manual],
        )
        self.assertFalse(protected["ready"])
        self.assertEqual(protected["superseded_assignments"], [])
        self.assertTrue(any("will not overwrite manual" in issue for issue in protected["issues"]))

    def test_legacy_inline_quoted_term_row_remains_importable_as_narration(self):
        source = 'She causes these sorts of “accidents” and keeps walking.'
        start = source.index('“accidents”')
        quote = source[start:start + len('“accidents”')]
        document = {
            "schema_version": 1,
            "info": {
                "Series Name": "Silver Archive",
                "Book Title": "The Silver Archive",
                "Chapter ID": "chapter-001",
                "Chapter Revision": "revision-001",
            },
            "_active_chapter_text": source,
            "characters": [],
            "dialogue_rows": [{
                "Passage ID": "ps_legacy_inline_quote",
                "Chapter ID": "chapter-001",
                "Chapter Revision (Reference)": "revision-001",
                "Passage Type": "Dialogue",
                "Dialogue Text": quote,
                "GPT Assigned Character": "Mira",
                "GPT Confidence (0–1)": "0.86",
                "Start (Reference)": start,
                "End (Reference)": start + len(quote),
            }],
        }
        current_passages = [{
            "passage_id": "ps_legacy_inline_quote",
            "chapter_id": "chapter-001",
            "chapter_number": 1,
            "chapter_title": "The Opening",
            "chapter_revision": "revision-001",
            "start": start,
            "end": start + len(quote),
            "text": quote,
            "kind": "narration",
            "source": "automatic_embedded_quote",
        }]
        plan = plan_character_workbook_import(
            document,
            series="Silver Archive",
            book_title="The Silver Archive",
            registry_rows=[],
            project_characters=[],
            chapter_id="chapter-001",
            chapter_revision="revision-001",
            current_passages=current_passages,
            current_assignments=[{
                "start": start, "end": start + len(quote), "text": quote,
                "speaker": "Legacy AI speaker", "source": "ai",
            }],
        )
        self.assertTrue(plan["ready"], plan["issues"])
        self.assertEqual(plan["assignments"], [])
        self.assertEqual(plan["summary"]["dialogue_assignments"], 0)
        self.assertEqual(len(plan["superseded_assignments"]), 1)
        self.assertEqual(plan["superseded_assignments"][0]["source"], "ai")
        self.assertEqual(plan["summary"]["saved_assignments_replaced"], 1)

    def test_refresh_carries_only_exact_unchanged_assignments_and_preserves_character_register(self):
        with tempfile.TemporaryDirectory() as tmp:
            original_path, chapters, _passages, document = self._complete_book_fixture(Path(tmp))
            original_bytes = original_path.read_bytes()
            document["characters"] = [
                {
                    "full_name": "Mira",
                    "aliases": ["Captain Mira", "Mira-sama"],
                    "version": "",
                    "notes": "Canonical series character.",
                    "included_in_book": True,
                },
                {
                    "full_name": "Future Volume Character",
                    "aliases": ["Future Hero"],
                    "version": "",
                    "notes": "Appears in a later volume only.",
                    "included_in_book": False,
                },
            ]
            old_first = next(row for row in document["dialogue_rows"] if row["Passage ID"] == "p1-dialogue")
            old_first["GPT Assigned Character"] = "Ren"
            old_first["GPT Confidence (0–1)"] = "0.98"
            old_first["Evidence / Notes (GPT)"] = "Speaker tag in the source."
            old_second = next(row for row in document["dialogue_rows"] if row["Passage ID"] == "p2-dialogue")
            old_second["GPT Assigned Character"] = "Mira"
            old_second["GPT Confidence (0–1)"] = "0.94"
            old_second["Evidence / Notes (GPT)"] = "Canonical alias confirmed in the series reference."

            first = dict(chapters[0])
            first_passages = [dict(row) for row in first["current_passages"]]
            old_dialogue = next(row for row in first_passages if row["passage_id"] == "p1-dialogue")
            split_text = old_dialogue["text"]
            split_at = split_text.index(" ") + 1
            left_text = split_text[:split_at].rstrip()
            right_text = split_text[split_at:].lstrip()
            left_start = int(old_dialogue["start"])
            right_start = left_start + split_text.index(right_text)
            first_passages = [
                row for row in first_passages if row["passage_id"] != "p1-dialogue"
            ]
            first_passages.extend([
                {
                    **old_dialogue,
                    "passage_id": "p1-dialogue-split-a",
                    "start": left_start,
                    "end": left_start + len(left_text),
                    "text": left_text,
                },
                {
                    **old_dialogue,
                    "passage_id": "p1-dialogue-split-b",
                    "start": right_start,
                    "end": right_start + len(right_text),
                    "text": right_text,
                },
            ])
            first["current_passages"] = sorted(
                first_passages, key=lambda row: (row["start"], row["end"])
            )
            refreshed_chapters = [first, dict(chapters[1])]
            refreshed_passages = [
                passage
                for chapter in refreshed_chapters
                for passage in chapter["current_passages"]
            ]
            metadata = {
                "project_title": document["info"]["Book Title"],
                "series_name": document["info"]["Series Name"],
                "author": document["info"]["Author"],
                "publisher": document["info"]["Publisher"],
                "language": document["info"]["Language"],
                "genre": document["info"]["Genre"],
                "year": document["info"]["Publication Year"],
                "series_volume": document["info"]["Series Volume"],
                "series_character_reference": document["series_character_reference"],
            }

            workbook_bytes, summary = refresh_complete_book_character_workbook_bytes(
                document,
                metadata=metadata,
                chapters=refreshed_chapters,
                passages=refreshed_passages,
            )
            refreshed_path = Path(tmp) / "complete-book-refreshed.xlsx"
            refreshed_path.write_bytes(workbook_bytes)
            refreshed = read_character_workbook(refreshed_path)

            split_rows = [
                row for row in refreshed["dialogue_rows"]
                if row["Passage ID"] in {"p1-dialogue-split-a", "p1-dialogue-split-b"}
            ]
            self.assertEqual(len(split_rows), 2)
            self.assertTrue(all(not row["GPT Assigned Character"] for row in split_rows))
            self.assertTrue(all(
                row["Evidence / Notes (GPT)"].startswith("REVIEW REQUIRED")
                and "Ren" in row["Evidence / Notes (GPT)"]
                and "GPT Prompt sheet" in row["Evidence / Notes (GPT)"]
                for row in split_rows
            ))
            carried = next(row for row in refreshed["dialogue_rows"] if row["Passage ID"] == "p2-dialogue")
            self.assertEqual(carried["GPT Assigned Character"], "Mira")
            self.assertEqual(carried["GPT Confidence (0–1)"], "0.94")
            self.assertEqual(
                carried["Evidence / Notes (GPT)"],
                "Canonical alias confirmed in the series reference.",
            )
            self.assertEqual(
                [(row["full_name"], row["included_in_book"]) for row in refreshed["characters"]],
                [("Mira", True), ("Future Volume Character", False)],
            )
            self.assertEqual(refreshed["characters"][0]["aliases"], ["Captain Mira", "Mira-sama"])
            self.assertEqual(summary["gpt_assignments_carried"], 1)
            self.assertEqual(summary["new_or_changed_dialogue_rows_for_review"], 2)
            self.assertEqual(summary["unresolved_dialogue_passages"], 2)
            self.assertEqual(summary["character_register_entries_preserved"], 2)
            self.assertEqual(original_path.read_bytes(), original_bytes)

    def test_refresh_preserves_narration_proposal_without_turning_it_into_a_character_assignment(self):
        with tempfile.TemporaryDirectory() as tmp:
            _path, chapters, passages, document = self._complete_book_fixture(Path(tmp))
            row = next(item for item in document["dialogue_rows"] if item["Passage ID"] == "p2-dialogue")
            evidence = "Reported speech within narration; the passage is not a live dialogue turn."
            row["GPT Assigned Character"] = "Narrator"
            row["GPT Confidence (0–1)"] = ""
            row["GPT Assigned Characters (JSON)"] = ""
            row["GPT Multi-Speaker Mode"] = ""
            row["Evidence / Notes (GPT)"] = evidence
            row["GPT Proposed Passage Type"] = "Narration"
            metadata = {
                "project_title": document["info"]["Book Title"],
                "series_name": document["info"]["Series Name"],
                "author": document["info"]["Author"],
                "publisher": document["info"]["Publisher"],
                "language": document["info"]["Language"],
                "genre": document["info"]["Genre"],
                "year": document["info"]["Publication Year"],
                "series_volume": document["info"]["Series Volume"],
                "series_character_reference": document["series_character_reference"],
            }
            workbook_bytes, summary = refresh_complete_book_character_workbook_bytes(
                document,
                metadata=metadata,
                chapters=chapters,
                passages=passages,
            )
            refreshed_path = Path(tmp) / "narration-proposal-refreshed.xlsx"
            refreshed_path.write_bytes(workbook_bytes)
            refreshed = read_character_workbook(refreshed_path)
            carried = next(
                item for item in refreshed["dialogue_rows"]
                if item["Passage ID"] == "p2-dialogue"
            )
            self.assertEqual(carried["Passage Type"], "Dialogue")
            self.assertEqual(carried["GPT Proposed Passage Type"], "Narration")
            self.assertEqual(carried["GPT Assigned Character"], "Narrator")
            self.assertEqual(carried["GPT Confidence (0–1)"], "")
            self.assertEqual(carried["GPT Assigned Characters (JSON)"], "")
            self.assertEqual(carried["Evidence / Notes (GPT)"], evidence)
            self.assertEqual(summary["gpt_assignments_carried"], 0)
            self.assertEqual(summary["proposed_narration_reclassifications"], 1)
            self.assertEqual(summary["unresolved_dialogue_passages"], 1)

    def test_refresh_preserves_source_correction_history_with_excel_header_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            _path, chapters, passages, document = self._complete_book_fixture(Path(tmp))
            document["source_correction_history"] = [{
                "Chapter ID": "chapter-001",
                "Chapter Number": "1",
                "Chapter Title": "The Arrival",
                "Source Passage ID (Before Correction)": "old-passage-id",
                "Original Source Text": "“Helo, Mira!”",
                "User-Approved Source Text": "“Hello, Mira!”",
                "Correction Reason": "Corrected an obvious transcription error.",
                "Applied At": "2026-11-26T21:00:00+05:30",
            }]
            metadata = {
                "project_title": document["info"]["Book Title"],
                "series_name": document["info"]["Series Name"],
                "series_character_reference": document["series_character_reference"],
            }
            workbook_bytes, _summary = refresh_complete_book_character_workbook_bytes(
                document, metadata=metadata, chapters=chapters, passages=passages,
            )
            refreshed_path = Path(tmp) / "history-preserved.xlsx"
            refreshed_path.write_bytes(workbook_bytes)
            refreshed = read_character_workbook(refreshed_path)
            self.assertEqual(len(refreshed["source_correction_history"]), 1)
            record = refreshed["source_correction_history"][0]
            self.assertEqual(record["Original Source Text"], "“Helo, Mira!”")
            self.assertEqual(record["User-Approved Source Text"], "“Hello, Mira!”")
            self.assertEqual(record["Correction Reason"], "Corrected an obvious transcription error.")

    def test_refresh_refuses_to_transfer_gpt_assignments_when_chapter_text_changed(self):
        with tempfile.TemporaryDirectory() as tmp:
            _path, chapters, passages, document = self._complete_book_fixture(Path(tmp))
            changed = [dict(row) for row in chapters]
            changed[0]["text"] += "New source sentence."
            metadata = {
                "project_title": document["info"]["Book Title"],
                "series_name": document["info"]["Series Name"],
                "series_character_reference": document["series_character_reference"],
            }
            with self.assertRaisesRegex(ValueError, "source text or revision changed"):
                refresh_complete_book_character_workbook_bytes(
                    document, metadata=metadata, chapters=changed, passages=passages,
                )

    def test_partial_import_is_blocked_when_only_character_register_rows_are_filled(self):
        with tempfile.TemporaryDirectory() as tmp:
            _path, chapters, _passages, document = self._complete_book_fixture(Path(tmp))
            document["characters"] = [{
                "full_name": "Mira", "aliases": ["Captain Mira"], "version": "",
                "notes": "Character Register was filled, but no dialogue speaker cells were filled.",
                "included_in_book": True,
            }]
            plan = plan_complete_book_character_workbook_import(
                document,
                series="Silver Archive",
                book_title="The Silver Archive",
                registry_rows=[],
                project_characters=[],
                current_chapters=chapters,
            )
            diagnostics = character_workbook_assignment_diagnostics(document, plan)
            self.assertFalse(plan["ready"])
            self.assertFalse(plan["partial_ready"])
            self.assertEqual(plan["assignments"], [])
            self.assertEqual(plan["summary"]["new_characters"], 1)
            self.assertEqual(diagnostics["dialogue_rows_with_gpt_speakers"], 0)
            self.assertEqual(diagnostics["verified_dialogue_assignments"], 0)
            self.assertEqual(diagnostics["character_register_entries"], 1)

    def test_complete_book_gpt_chorus_extends_manual_speakers_without_replacing_them(self):
        with tempfile.TemporaryDirectory() as tmp:
            _path, chapters, _passages, document = self._complete_book_fixture(Path(tmp))
            mira = {
                "full_name": "Mira", "aliases": ["Captain Mira", "Mira-sama"],
                "version": "", "notes": "Existing series identity.",
                "included_in_book": True,
            }
            kousuke = {
                "full_name": "Kousuke Takioto", "aliases": [],
                "version": "", "notes": "Identified in the full-scene dialogue context.",
                "included_in_book": True,
            }
            document["characters"] = [mira, kousuke]
            chorus = next(row for row in document["dialogue_rows"] if row["Passage ID"] == "p1-dialogue")
            chorus["GPT Assigned Character"] = "Mira"
            chorus["GPT Assigned Characters (JSON)"] = '["Mira", "Kousuke Takioto"]'
            chorus["GPT Multi-Speaker Mode"] = "chorus"
            chorus["GPT Confidence (0–1)"] = "0.98"
            chorus["Evidence / Notes (GPT)"] = "The exact scene says Mira and Kousuke speak simultaneously."
            unidentified = next(row for row in document["dialogue_rows"] if row["Passage ID"] == "p2-dialogue")
            unidentified["Evidence / Notes (GPT)"] = (
                "Actual live dialogue; no reliable personal or recurring-role identity established "
                "from the full scene; routed to Third Person fallback."
            )
            manual = dict(chapters[0]["current_passages"][0])
            chapters[0]["current_assignments"] = [{
                "start": manual["start"], "end": manual["end"], "text": manual["text"],
                "speaker": "Mira", "speakers": ["Mira"], "source": "manual",
                "series": "Silver Archive", "voice_profile_id": "saved-mira-profile",
            }]
            plan = plan_complete_book_character_workbook_import(
                document, series="Silver Archive", book_title="The Silver Archive",
                registry_rows=[], project_characters=[], current_chapters=chapters,
            )
            self.assertTrue(plan["ready"], plan["issues"])
            imported = next(row for row in plan["assignments"] if row["passage_id"] == "p1-dialogue")
            self.assertEqual(imported["speakers"], ["Mira", "Kousuke Takioto"])
            self.assertEqual(imported["multi_speaker_mode"], "chorus")
            self.assertTrue(imported["preserve_existing_manual"])
            self.assertEqual(imported["manual_speakers"], ["Mira"])
            self.assertEqual(imported["manual_saved_speakers"], ["Mira"])
            self.assertEqual(imported["outsourced_speakers"], ["Kousuke Takioto"])
            self.assertEqual(imported["visual_source"], "outsourced")

    def test_blank_dialogue_without_row_specific_unidentified_evidence_is_not_third_person(self):
        with tempfile.TemporaryDirectory() as tmp:
            _path, chapters, _passages, document = self._complete_book_fixture(Path(tmp))
            document["characters"] = [{
                "full_name": "Mira", "aliases": ["Captain Mira"],
                "version": "", "notes": "Confirmed from the full narrative.",
                "included_in_book": True,
            }]
            for row in document["dialogue_rows"]:
                if row["Passage ID"] == "p1-dialogue":
                    row["GPT Assigned Character"] = "Mira"
                    row["GPT Confidence (0–1)"] = "0.97"
            plan = plan_complete_book_character_workbook_import(
                document, series="Silver Archive", book_title="The Silver Archive",
                registry_rows=[], project_characters=[], current_chapters=chapters,
            )
            self.assertFalse(plan["ready"])
            self.assertEqual(
                [(row["passage_id"], row["speaker"]) for row in plan["assignments"]],
                [("p1-dialogue", "Mira")],
            )
            self.assertFalse(any(
                row["passage_id"] == "p2-dialogue" and row["speaker"] == "Third Person"
                for row in plan["assignments"]
            ))
            self.assertTrue(any(
                "row-specific GPT evidence" in issue and "p2-dialogue" in issue
                for issue in plan["issues"]
            ))

    def test_complete_book_partial_import_keeps_confirmed_chapter_when_another_dialogue_is_unresolved(self):
        with tempfile.TemporaryDirectory() as tmp:
            _path, chapters, _passages, document = self._complete_book_fixture(Path(tmp))
            document["characters"] = [{
                "full_name": "Mira", "aliases": ["Captain Mira"],
                "version": "", "notes": "", "included_in_book": True,
            }]
            for row in document["dialogue_rows"]:
                if row["Passage ID"] == "p1-dialogue":
                    row["GPT Assigned Character"] = "Mira"
                    row["GPT Confidence (0–1)"] = "0.97"
            # p2-dialogue is deliberately marked as a merged multi-turn parent
            # without valid split rows. It remains a real review issue instead of
            # being mistaken for an unidentified single-turn speaker.
            next(row for row in document["dialogue_rows"] if row["Passage ID"] == "p2-dialogue")["Evidence / Notes (GPT)"] = "STRUCTURAL SPLIT REQUIRED: two different speakers in this parent passage."
            plan = plan_complete_book_character_workbook_import(
                document, series="Silver Archive", book_title="The Silver Archive",
                registry_rows=[], project_characters=[], current_chapters=chapters,
            )
            self.assertFalse(plan["ready"])
            self.assertTrue(plan["partial_ready"])
            self.assertEqual([row["passage_id"] for row in plan["assignments"]], ["p1-dialogue"])
            self.assertEqual(
                [row["passage_id"] for chapter in plan["chapter_assignments"] for row in chapter["assignments"]],
                ["p1-dialogue"],
            )
            self.assertEqual(plan["summary"]["dialogue_assignments"], 1)
            self.assertTrue(any(
                "STRUCTURAL SPLIT REQUIRED" in issue and "p2-dialogue" in issue
                for issue in plan["issues"]
            ))

    def test_complete_book_import_blocks_changed_dialogue_segmentation_without_losing_gpt_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            _path, chapters, _passages, document = self._complete_book_fixture(Path(tmp))
            changed = [dict(row) for row in chapters]
            changed[0] = dict(changed[0])
            current_rows = list(changed[0]["current_passages"])
            dialogue = next(row for row in current_rows if row.get("kind") != "narration")
            split_at = int(dialogue["start"]) + max(1, (int(dialogue["end"]) - int(dialogue["start"])) // 2)
            original_text = str(dialogue["text"])
            current_rows.remove(dialogue)
            current_rows.extend([
                {
                    **dialogue,
                    "passage_id": "new-split-passage-a",
                    "end": split_at,
                    "text": original_text[:split_at - int(dialogue["start"])],
                },
                {
                    **dialogue,
                    "passage_id": "new-split-passage-b",
                    "start": split_at,
                    "text": original_text[split_at - int(dialogue["start"]):],
                },
            ])
            changed[0]["current_passages"] = current_rows
            plan = plan_complete_book_character_workbook_import(
                document, series="Silver Archive", book_title="The Silver Archive",
                registry_rows=[], project_characters=[], current_chapters=changed,
            )
            self.assertFalse(plan["ready"])
            self.assertEqual(plan["assignments"], [])
            self.assertTrue(any("could not be safely matched" in issue for issue in plan["issues"]))
            self.assertTrue(any("missing from the workbook" in issue for issue in plan["issues"]))

    def test_complete_book_import_reanchors_exact_rows_in_changed_chapter_and_requires_partial_consent(self):
        with tempfile.TemporaryDirectory() as tmp:
            _path, chapters, _passages, document = self._complete_book_fixture(Path(tmp))
            document["characters"] = [
                {
                    "full_name": "Mira", "aliases": ["Captain Mira"], "version": "",
                    "notes": "Supported by the unchanged first chapter.", "included_in_book": True,
                },
                {
                    "full_name": "Ren", "aliases": ["The Silver Knight"], "version": "",
                    "notes": "Appears only in the changed second chapter.", "included_in_book": True,
                },
            ]
            for row in document["dialogue_rows"]:
                if row["Passage ID"] == "p1-dialogue":
                    row["GPT Assigned Character"] = "Mira"
                    row["GPT Confidence (0–1)"] = "0.97"
                elif row["Passage ID"] == "p2-dialogue":
                    row["GPT Assigned Character"] = "Ren"
                    row["GPT Confidence (0–1)"] = "0.96"

            changed = [dict(row) for row in chapters]
            changed[1] = {
                **changed[1],
                "text": changed[1]["text"] + "\nRen looked away.",
                "chapter_revision": "revision-002-changed",
            }
            plan = plan_complete_book_character_workbook_import(
                document, series="Silver Archive", book_title="The Silver Archive",
                registry_rows=[], project_characters=[], current_chapters=changed,
            )
            diagnostics = character_workbook_assignment_diagnostics(document, plan)

            self.assertFalse(plan["ready"], plan["issues"])
            self.assertTrue(plan["partial_ready"])
            self.assertEqual(
                [(row["chapter_id"], row["speaker"]) for row in plan["assignments"]],
                [("chapter-001", "Mira"), ("chapter-002", "Ren")],
                "An exact unique dialogue passage in a changed chapter remains eligible for explicit partial import.",
            )
            self.assertEqual(
                [row["canonical_name"] for row in plan["characters"]],
                ["Mira", "Ren"],
                "Only identities supported by exact mapped speaker rows may be reconciled.",
            )
            changed_chapter = next(row for row in plan["chapter_assignments"] if row["chapter_id"] == "chapter-002")
            self.assertFalse(changed_chapter["source_verified"])
            self.assertTrue(changed_chapter["source_text_changed"])
            self.assertEqual(len(changed_chapter["assignments"]), 1)
            self.assertEqual(diagnostics["source_mismatch_issue_count"], 1)
            self.assertTrue(any(
                "Chapter 2" in issue and "complete source text changed" in issue
                and "excluded" in issue
                and "exact, unique current passage" in issue
                for issue in plan["issues"]
            ))

    def test_refreshed_real_complete_book_xlsx_reanchors_exact_speakers_in_changed_chapter(self):
        with tempfile.TemporaryDirectory() as tmp:
            _path, chapters, passages, document = self._complete_book_fixture(Path(tmp))
            document["characters"] = [
                {
                    "full_name": "Mira", "aliases": ["Captain Mira"], "version": "",
                    "notes": "Confirmed in the unchanged chapter.", "included_in_book": True,
                },
                {
                    "full_name": "Ren", "aliases": ["The Silver Knight"], "version": "",
                    "notes": "Confirmed only in the chapter that later changes.", "included_in_book": True,
                },
            ]
            for row in document["dialogue_rows"]:
                if row["Passage ID"] == "p1-dialogue":
                    row["GPT Assigned Character"] = "Mira"
                    row["GPT Confidence (0–1)"] = "0.97"
                elif row["Passage ID"] == "p2-dialogue":
                    row["GPT Assigned Character"] = "Ren"
                    row["GPT Confidence (0–1)"] = "0.96"

            metadata = {
                "project_title": document["info"]["Book Title"],
                "series_name": document["info"]["Series Name"],
                "author": document["info"]["Author"],
                "publisher": document["info"]["Publisher"],
                "language": document["info"]["Language"],
                "genre": document["info"]["Genre"],
                "year": document["info"]["Publication Year"],
                "series_volume": document["info"]["Series Volume"],
                "series_character_reference": document["series_character_reference"],
            }
            workbook_bytes, _summary = refresh_complete_book_character_workbook_bytes(
                document, metadata=metadata, chapters=chapters, passages=passages,
            )
            completed_path = Path(tmp) / "gpt-completed-real-workbook.xlsx"
            completed_path.write_bytes(workbook_bytes)
            completed_document = read_character_workbook(completed_path)

            self.assertEqual(
                {
                    row["Passage ID"]: row["GPT Assigned Character"]
                    for row in completed_document["dialogue_rows"]
                    if row["Passage ID"] in {"p1-dialogue", "p2-dialogue"}
                },
                {"p1-dialogue": "Mira", "p2-dialogue": "Ren"},
            )

            active_chapters = [dict(row) for row in chapters]
            active_chapters[1] = {
                **active_chapters[1],
                "text": active_chapters[1]["text"] + "\nRen looked away.",
                "chapter_revision": "revision-002-changed",
            }
            plan = plan_complete_book_character_workbook_import(
                completed_document,
                series="Silver Archive",
                book_title="The Silver Archive",
                registry_rows=[],
                project_characters=[],
                current_chapters=active_chapters,
            )

            self.assertFalse(plan["ready"], plan["issues"])
            self.assertTrue(plan["partial_ready"])
            self.assertEqual(
                [(row["chapter_id"], row["speaker"]) for row in plan["assignments"]],
                [("chapter-001", "Mira"), ("chapter-002", "Ren")],
            )
            self.assertEqual(
                [row["canonical_name"] for row in plan["characters"]],
                ["Mira", "Ren"],
            )
            changed_chapter = next(
                row for row in plan["chapter_assignments"] if row["chapter_id"] == "chapter-002"
            )
            self.assertFalse(changed_chapter["source_verified"])
            self.assertTrue(changed_chapter["source_text_changed"])
            self.assertEqual(len(changed_chapter["assignments"]), 1)
            self.assertTrue(any(
                "Chapter 2" in issue
                and "complete source text changed" in issue
                and "excluded" in issue
                and "exact, unique current passage" in issue
                for issue in plan["issues"]
            ))

    def test_complete_book_import_rebases_revision_token_only_when_full_source_is_identical(self):
        with tempfile.TemporaryDirectory() as tmp:
            _path, chapters, _passages, document = self._complete_book_fixture(Path(tmp))
            document["characters"] = [{
                "full_name": "Mira", "aliases": ["Captain Mira"], "version": "",
                "notes": "", "included_in_book": True,
            }]
            for row in document["dialogue_rows"]:
                if row["Passage ID"] == "p1-dialogue":
                    row["GPT Assigned Character"] = "Mira"
                    row["GPT Confidence (0–1)"] = "0.97"
                elif row["Passage ID"] == "p2-dialogue":
                    row["GPT Assigned Character"] = "Captain Mira"
                    row["GPT Confidence (0–1)"] = "0.94"

            changed = [dict(row) for row in chapters]
            changed[0] = dict(changed[0])
            changed_revision = "revision-001-recomputed"
            changed[0]["chapter_revision"] = changed_revision
            changed[0]["current_passages"] = [
                {**passage, "chapter_revision": changed_revision}
                for passage in changed[0]["current_passages"]
            ]
            plan = plan_complete_book_character_workbook_import(
                document, series="Silver Archive", book_title="The Silver Archive",
                registry_rows=[], project_characters=[], current_chapters=changed,
            )

            self.assertTrue(plan["ready"], plan["issues"])
            self.assertEqual(len(plan["assignments"]), 2)
            first_chapter_assignment = next(
                row for row in plan["chapter_assignments"] if row["chapter_id"] == "chapter-001"
            )["assignments"][0]
            self.assertEqual(first_chapter_assignment["chapter_revision"], changed_revision)

    def test_complete_book_import_rejects_stale_chapter_context_and_missing_chapter(self):
        with tempfile.TemporaryDirectory() as tmp:
            _path, chapters, _passages, document = self._complete_book_fixture(Path(tmp))
            changed = [dict(row) for row in chapters]
            changed[1] = {
                **changed[1],
                "text": changed[1]["text"] + "New sentence.",
                "chapter_revision": "revision-002-changed",
            }
            plan = plan_complete_book_character_workbook_import(
                document, series="Silver Archive", book_title="The Silver Archive",
                registry_rows=[], project_characters=[], current_chapters=changed,
            )
            self.assertFalse(plan["ready"])
            self.assertFalse(plan["partial_ready"])
            self.assertEqual(plan["assignments"], [])
            self.assertTrue(any("Chapter 2" in issue and "excluded" in issue for issue in plan["issues"]))
            with self.assertRaisesRegex(ValueError, "exact active book chapter set"):
                plan_complete_book_character_workbook_import(
                    document, series="Silver Archive", book_title="The Silver Archive",
                    registry_rows=[], project_characters=[], current_chapters=chapters[:1],
                )

    def test_complete_book_import_ignores_character_rows_not_marked_for_this_book(self):
        with tempfile.TemporaryDirectory() as tmp:
            _path, chapters, _passages, document = self._complete_book_fixture(Path(tmp))
            document["characters"] = [{
                "full_name": "Future Volume Character",
                "aliases": ["Future Hero"],
                "version": "",
                "notes": "",
                "included_in_book": False,
            }]
            # The only Character Register row is for a future volume, but the
            # current book already has confirmed assignments for both dialogue
            # spans. Blank workbook cells may preserve these exact assignments.
            registry_rows = [{
                "id": "library-mira", "series": "Silver Archive",
                "primary_name": "Mira", "aliases": ["Captain Mira"],
            }]
            for chapter in chapters:
                for passage in chapter["current_passages"]:
                    if passage["kind"] == "character_dialogue":
                        chapter["current_assignments"].append({
                            "start": passage["start"], "end": passage["end"],
                            "text": passage["text"], "speakers": ["Mira"],
                            "source": "manual", "series": "Silver Archive",
                        })
            plan = plan_complete_book_character_workbook_import(
                document, series="Silver Archive", book_title="The Silver Archive",
                registry_rows=registry_rows, project_characters=[], current_chapters=chapters,
            )
            self.assertTrue(plan["ready"], plan["issues"])
            self.assertEqual(plan["characters"], [])
            self.assertEqual(plan["summary"]["new_characters"], 0)
            self.assertEqual(plan["summary"]["dialogue_assignments"], 0)




    def test_stale_ai_span_overlapping_only_split_ordinary_narration_is_retired_once(self):
        source = 'The word “ranking” remained part of the narrator sentence.'
        word_start = source.index("ranking")
        split = word_start + 3
        first = source[:split]
        second = source[split + 1:]
        first_end = split
        second_start = split + 1
        stale_start = word_start + 1
        stale_end = word_start + 7
        document = {
            "schema_version": 1,
            "info": {
                "Series Name": "Silver Archive", "Book Title": "The Silver Archive",
                "Chapter ID": "chapter-001", "Chapter Revision": "revision-001",
            },
            "characters": [],
            "_active_chapter_text": source,
            "dialogue_rows": [
                {"Passage ID": "ps-narration-one", "Chapter ID": "chapter-001",
                 "Chapter Revision (Reference)": "revision-001", "Passage Type": "Narration",
                 "Dialogue Text": first, "GPT Assigned Character": "Narrator",
                 "Start (Reference)": 0, "End (Reference)": first_end},
                {"Passage ID": "ps-narration-two", "Chapter ID": "chapter-001",
                 "Chapter Revision (Reference)": "revision-001", "Passage Type": "Narration",
                 "Dialogue Text": second, "GPT Assigned Character": "Narrator",
                 "Start (Reference)": second_start, "End (Reference)": len(source)},
            ],
        }
        passages = [
            {"passage_id": "ps-narration-one", "chapter_id": "chapter-001",
             "chapter_number": 1, "chapter_title": "The Opening", "chapter_revision": "revision-001",
             "start": 0, "end": first_end, "text": first, "kind": "narration",
             "source": "automatic_non_dialogue"},
            {"passage_id": "ps-narration-two", "chapter_id": "chapter-001",
             "chapter_number": 1, "chapter_title": "The Opening", "chapter_revision": "revision-001",
             "start": second_start, "end": len(source), "text": second, "kind": "narration",
             "source": "automatic_non_dialogue"},
        ]
        stale = {"start": stale_start, "end": stale_end, "text": source[stale_start:stale_end],
                 "speaker": "Legacy AI speaker", "source": "ai"}
        plan = plan_character_workbook_import(
            document, series="Silver Archive", book_title="The Silver Archive",
            registry_rows=[], project_characters=[], chapter_id="chapter-001",
            chapter_revision="revision-001", current_passages=passages, current_assignments=[stale],
        )
        self.assertTrue(plan["ready"], plan["issues"])
        self.assertEqual(plan["assignments"], [])
        self.assertEqual(plan["summary"]["dialogue_assignments"], 0)
        self.assertEqual(len(plan["superseded_assignments"]), 1)
        self.assertEqual(plan["superseded_assignments"][0]["start"], stale_start)
        self.assertEqual(plan["superseded_assignments"][0]["end"], stale_end)

    def test_stale_ai_overlap_does_not_hide_unconfirmed_dialogue_inside_narration_span(self):
        source = '“Mira, listen.” She walked away.'
        dialogue = '“Mira, listen.”'
        dialogue_end = len(dialogue)
        narration = source[dialogue_end:]
        document = {
            "schema_version": 1,
            "info": {"Series Name": "Silver Archive", "Book Title": "The Silver Archive",
                     "Chapter ID": "chapter-001", "Chapter Revision": "revision-001"},
            "characters": [{"full_name": "Mira", "aliases": [], "version": "",
                            "notes": "Source-backed identity.", "included_in_book": True}],
            "_active_chapter_text": source,
            "dialogue_rows": [
                {"Passage ID": "ps-dialogue", "Chapter ID": "chapter-001",
                 "Chapter Revision (Reference)": "revision-001", "Passage Type": "Dialogue",
                 "Dialogue Text": dialogue, "GPT Assigned Character": "",
                 "GPT Confidence (0–1)": "", "Start (Reference)": 0, "End (Reference)": dialogue_end},
                {"Passage ID": "ps-narration", "Chapter ID": "chapter-001",
                 "Chapter Revision (Reference)": "revision-001", "Passage Type": "Narration",
                 "Dialogue Text": narration, "GPT Assigned Character": "Narrator",
                 "Start (Reference)": dialogue_end, "End (Reference)": len(source)},
            ],
        }
        passages = [
            {"passage_id": "ps-dialogue", "chapter_id": "chapter-001", "chapter_number": 1,
             "chapter_title": "The Opening", "chapter_revision": "revision-001", "start": 0,
             "end": dialogue_end, "text": dialogue, "kind": "character_dialogue"},
            {"passage_id": "ps-narration", "chapter_id": "chapter-001", "chapter_number": 1,
             "chapter_title": "The Opening", "chapter_revision": "revision-001", "start": dialogue_end,
             "end": len(source), "text": narration, "kind": "narration", "source": "automatic_non_dialogue"},
        ]
        stale = {"start": 0, "end": len(source), "text": source,
                 "speaker": "Legacy AI speaker", "source": "ai"}
        plan = plan_character_workbook_import(
            document, series="Silver Archive", book_title="The Silver Archive",
            registry_rows=[], project_characters=[], chapter_id="chapter-001",
            chapter_revision="revision-001", current_passages=passages, current_assignments=[stale],
        )
        self.assertFalse(plan["ready"])
        self.assertEqual(plan["superseded_assignments"], [])
        self.assertTrue(any("Dialogue passages without confirmed speakers: ps-dialogue" in issue for issue in plan["issues"]))

    def test_stale_ai_narration_cleanup_retires_mismatched_saved_text_when_exact_coverage_exists(self):
        source = "The narrator describes the current scene."
        document = {
            "schema_version": 1,
            "info": {"Series Name": "Silver Archive", "Book Title": "The Silver Archive",
                     "Chapter ID": "chapter-001", "Chapter Revision": "revision-001"},
            "characters": [], "_active_chapter_text": source,
            "dialogue_rows": [{
                "Passage ID": "ps-narration", "Chapter ID": "chapter-001",
                "Chapter Revision (Reference)": "revision-001", "Passage Type": "Narration",
                "Dialogue Text": source, "GPT Assigned Character": "Narrator",
                "Start (Reference)": 0, "End (Reference)": len(source),
            }],
        }
        passages = [{
            "passage_id": "ps-narration", "chapter_id": "chapter-001", "chapter_number": 1,
            "chapter_title": "The Opening", "chapter_revision": "revision-001",
            "start": 0, "end": len(source), "text": source, "kind": "narration",
            "source": "automatic_non_dialogue",
        }]
        # The old saved snippet is obsolete, but the entire old source range is
        # covered by the exact current Narration passage.
        stale = {"start": 0, "end": len(source), "text": "obsolete saved AI text",
                 "speaker": "Legacy AI speaker", "source": "ai"}
        plan = plan_character_workbook_import(
            document, series="Silver Archive", book_title="The Silver Archive",
            registry_rows=[], project_characters=[], chapter_id="chapter-001",
            chapter_revision="revision-001", current_passages=passages,
            current_assignments=[stale],
        )
        self.assertTrue(plan["ready"], plan["issues"])
        self.assertEqual(plan["assignments"], [])
        self.assertEqual(len(plan["superseded_assignments"]), 1)
        self.assertEqual(plan["superseded_assignments"][0]["start"], 0)
        self.assertEqual(plan["superseded_assignments"][0]["end"], len(source))

    def test_stale_ai_narration_cleanup_fails_closed_when_exact_coverage_is_incomplete(self):
        source = "The narrator describes the current scene. Uncovered legacy source remains."
        covered = "The narrator describes the current scene."
        document = {
            "schema_version": 1,
            "info": {"Series Name": "Silver Archive", "Book Title": "The Silver Archive",
                     "Chapter ID": "chapter-001", "Chapter Revision": "revision-001"},
            "characters": [], "_active_chapter_text": source,
            "dialogue_rows": [{
                "Passage ID": "ps-narration", "Chapter ID": "chapter-001",
                "Chapter Revision (Reference)": "revision-001", "Passage Type": "Narration",
                "Dialogue Text": covered, "GPT Assigned Character": "Narrator",
                "Start (Reference)": 0, "End (Reference)": len(covered),
            }],
        }
        passages = [{
            "passage_id": "ps-narration", "chapter_id": "chapter-001", "chapter_number": 1,
            "chapter_title": "The Opening", "chapter_revision": "revision-001",
            "start": 0, "end": len(covered), "text": covered, "kind": "narration",
            "source": "automatic_non_dialogue",
        }]
        stale = {"start": 0, "end": len(source), "text": "obsolete saved AI text",
                 "speaker": "Legacy AI speaker", "source": "ai"}
        plan = plan_character_workbook_import(
            document, series="Silver Archive", book_title="The Silver Archive",
            registry_rows=[], project_characters=[], chapter_id="chapter-001",
            chapter_revision="revision-001", current_passages=passages,
            current_assignments=[stale],
        )
        self.assertFalse(plan["ready"])
        self.assertEqual(plan["superseded_assignments"], [])
        self.assertTrue(any("not fully covered by exact current source passages" in issue for issue in plan["issues"]))

    def test_manual_and_unknown_source_assignments_are_never_retired_as_stale_ai(self):
        source = "The narrator describes the quiet room."
        document = {
            "schema_version": 1,
            "info": {"Series Name": "Silver Archive", "Book Title": "The Silver Archive",
                     "Chapter ID": "chapter-001", "Chapter Revision": "revision-001"},
            "characters": [], "_active_chapter_text": source,
            "dialogue_rows": [{
                "Passage ID": "ps-narration", "Chapter ID": "chapter-001",
                "Chapter Revision (Reference)": "revision-001", "Passage Type": "Narration",
                "Dialogue Text": source, "GPT Assigned Character": "Narrator",
                "Start (Reference)": 0, "End (Reference)": len(source),
            }],
        }
        passages = [{
            "passage_id": "ps-narration", "chapter_id": "chapter-001", "chapter_number": 1,
            "chapter_title": "The Opening", "chapter_revision": "revision-001",
            "start": 0, "end": len(source), "text": source, "kind": "narration",
            "source": "automatic_non_dialogue",
        }]
        for source_name in ("manual", "legacy-unknown"):
            with self.subTest(source=source_name):
                plan = plan_character_workbook_import(
                    document, series="Silver Archive", book_title="The Silver Archive",
                    registry_rows=[], project_characters=[], chapter_id="chapter-001",
                    chapter_revision="revision-001", current_passages=passages,
                    current_assignments=[{"start": 0, "end": len(source), "text": source,
                                          "speaker": "Mira", "source": source_name}],
                )
                self.assertFalse(plan["ready"])
                self.assertEqual(plan["superseded_assignments"], [])
                self.assertTrue(any("protected manual/unknown speaker assignment" in issue for issue in plan["issues"]))

    def test_broad_stale_ai_span_can_be_replaced_when_confirmed_dialogue_also_overlaps_ordinary_narration(self):

        source = '“Mira, I heard you.” Then she walked away and checked the door.'
        dialogue = '“Mira, I heard you.”'
        dialogue_start = source.index(dialogue)
        dialogue_end = dialogue_start + len(dialogue)
        narration = source[dialogue_end:]
        narration_end = len(source)
        document = {
            "schema_version": 1,
            "info": {
                "Series Name": "Silver Archive", "Book Title": "The Silver Archive",
                "Chapter ID": "chapter-001", "Chapter Revision": "revision-001",
            },
            "_active_chapter_text": source,
            "characters": [{
                "full_name": "Mira", "aliases": [], "version": "",
                "notes": "Confirmed in the source.", "included_in_book": True,
            }],
            "dialogue_rows": [
                {
                    "Passage ID": "ps-dialogue", "Chapter ID": "chapter-001",
                    "Chapter Revision (Reference)": "revision-001",
                    "Passage Type": "Dialogue", "Dialogue Text": dialogue,
                    "GPT Assigned Character": "Mira", "GPT Confidence (0–1)": "0.99",
                    "Start (Reference)": dialogue_start, "End (Reference)": dialogue_end,
                },
                {
                    "Passage ID": "ps-narration", "Chapter ID": "chapter-001",
                    "Chapter Revision (Reference)": "revision-001",
                    "Passage Type": "Narration", "Dialogue Text": narration,
                    "GPT Assigned Character": "Narrator", "GPT Confidence (0–1)": "",
                    "Start (Reference)": dialogue_end, "End (Reference)": narration_end,
                },
            ],
        }
        passages = [
            {
                "passage_id": "ps-dialogue", "chapter_id": "chapter-001",
                "chapter_number": 1, "chapter_title": "The Opening",
                "chapter_revision": "revision-001", "start": dialogue_start,
                "end": dialogue_end, "text": dialogue, "kind": "character_dialogue",
                "source": "quoted_or_dash_dialogue", "assignment_state": "pending",
            },
            {
                "passage_id": "ps-narration", "chapter_id": "chapter-001",
                "chapter_number": 1, "chapter_title": "The Opening",
                "chapter_revision": "revision-001", "start": dialogue_end,
                "end": narration_end, "text": narration, "kind": "narration",
                "source": "automatic_non_dialogue", "assignment_state": "narrator",
            },
        ]
        stale = {
            "start": dialogue_start, "end": narration_end,
            "text": source[dialogue_start:narration_end],
            "speaker": "Legacy AI speaker", "source": "ai",
        }
        ready = plan_character_workbook_import(
            document, series="Silver Archive", book_title="The Silver Archive",
            registry_rows=[], project_characters=[], chapter_id="chapter-001",
            chapter_revision="revision-001", current_passages=passages,
            current_assignments=[stale],
        )
        self.assertTrue(ready["ready"], ready["issues"])
        self.assertEqual(len(ready["superseded_assignments"]), 1)
        self.assertEqual(ready["assignments"][0]["speaker"], "Mira")

        manual = {**stale, "source": "manual"}
        protected = plan_character_workbook_import(
            document, series="Silver Archive", book_title="The Silver Archive",
            registry_rows=[], project_characters=[], chapter_id="chapter-001",
            chapter_revision="revision-001", current_passages=passages,
            current_assignments=[manual],
        )
        self.assertFalse(protected["ready"])
        self.assertEqual(protected["superseded_assignments"], [])



    def test_gpt_prompt_supports_third_person_and_line_by_line_source_corrections(self):
        prompt = complete_book_gpt_prompt()
        self.assertIn("RESERVED SYSTEM ROLE — THIRD PERSON", prompt)
        self.assertIn("Use the exact canonical speaker value 'Third Person'", prompt)
        self.assertIn("do not add it to Character Register", prompt)
        self.assertIn("GPT Proposed Source Text", prompt)
        self.assertIn("GPT Text Correction Reason", prompt)
        self.assertIn("Narrator paragraphs", prompt)
        self.assertIn("Source Correction History", prompt)
        self.assertIn("GPT Proposed Passage Type", prompt)
        self.assertIn("only supported nonblank value is Narration", prompt)
        self.assertIn("leave GPT Confidence and GPT Assigned Characters (JSON) blank", prompt)
        self.assertIn("actual spoken rows you filled with a character or Third Person", prompt)
        self.assertIn("non-spoken rows you proposed as Narration with Narrator", prompt)
        self.assertIn("only after the user explicitly confirms", prompt)

    def test_legacy_reserved_roles_and_aliases_do_not_collide_with_real_character_identities(self):
        source = "“Ghost, you made it.”"
        document = {
            "schema_version": 1,
            "info": {
                "Series Name": "Silver Archive", "Book Title": "The Silver Archive",
                "Chapter ID": "chapter-001", "Chapter Revision": "revision-abc",
            },
            "characters": [{
                "full_name": "Ghost", "aliases": [], "version": "", "notes": "", "included_in_book": True,
            }],
            "dialogue_rows": [{
                "Passage ID": "ps-ghost", "Chapter ID": "chapter-001",
                "Chapter Revision (Reference)": "revision-abc", "Passage Type": "Dialogue",
                "Dialogue Text": source, "GPT Assigned Character": "Ghost",
                "GPT Confidence (0–1)": "0.96", "Start (Reference)": 0, "End (Reference)": len(source),
            }],
        }
        passages = [{
            "passage_id": "ps-ghost", "chapter_id": "chapter-001", "chapter_number": 1,
            "chapter_title": "The Arrival", "chapter_revision": "revision-abc",
            "start": 0, "end": len(source), "text": source, "kind": "character_dialogue",
        }]
        plan = plan_character_workbook_import(
            document, series="Silver Archive", book_title="The Silver Archive",
            registry_rows=[{
                "primary_name": "Third Person", "series": "Silver Archive", "aliases": ["Ghost"],
            }],
            project_characters=[{
                "name": "Narrator", "series": "Silver Archive", "aliases": ["Ghost"],
            }],
            chapter_id="chapter-001", chapter_revision="revision-abc",
            current_passages=passages, current_assignments=[], deleted_registry_rows=[],
        )
        self.assertTrue(plan["ready"], plan["issues"])
        self.assertEqual([row["canonical_name"] for row in plan["characters"]], ["Ghost"])
        self.assertEqual(plan["assignments"][0]["speaker"], "Ghost")

    def test_import_plan_accepts_reserved_third_person_without_character_register_entry(self):
        source = "“Someone near the gate shouted, ‘Stop!’”"
        document = {
            "schema_version": 1,
            "info": {
                "Series Name": "Silver Archive",
                "Book Title": "The Silver Archive",
                "Chapter ID": "chapter-001",
                "Chapter Revision": "revision-abc",
            },
            "characters": [],
            "dialogue_rows": [{
                "Passage ID": "ps-third-person",
                "Chapter ID": "chapter-001",
                "Chapter Revision (Reference)": "revision-abc",
                "Passage Type": "Dialogue",
                "Dialogue Text": source,
                "GPT Assigned Character": "Third Person",
                "GPT Confidence (0–1)": "0.88",
                "Start (Reference)": 0,
                "End (Reference)": len(source),
            }],
        }
        passages = [{
            "passage_id": "ps-third-person", "chapter_id": "chapter-001",
            "chapter_number": 1, "chapter_title": "The Arrival",
            "chapter_revision": "revision-abc", "start": 0,
            "end": len(source), "text": source, "kind": "character_dialogue",
        }]
        plan = plan_character_workbook_import(
            document, series="Silver Archive", book_title="The Silver Archive",
            registry_rows=[], project_characters=[], chapter_id="chapter-001",
            chapter_revision="revision-abc", current_passages=passages,
            current_assignments=[], deleted_registry_rows=[],
        )
        self.assertTrue(plan["ready"], plan["issues"])
        self.assertEqual(plan["characters"], [])
        self.assertEqual(plan["assignments"][0]["speaker"], "Third Person")
        self.assertEqual(plan["assignments"][0]["speakers"], ["Third Person"])
        self.assertEqual(plan["summary"]["third_person_assignments"], 1)

    def test_gpt_can_reclassify_exact_nonspoken_dialogue_as_narration_without_using_third_person(self):
        source = "“I don’t even care about the game,” the narrator recalled."
        evidence = "Reported quotation embedded in the narrator’s account; it is not a live utterance in the active scene."
        document = {
            "schema_version": 1,
            "info": {
                "Series Name": "Silver Archive",
                "Book Title": "The Silver Archive",
                "Chapter ID": "chapter-001",
                "Chapter Revision": "revision-narration-proposal",
            },
            "_active_chapter_text": source,
            "characters": [],
            "dialogue_rows": [{
                "Passage ID": "ps-reported-quote",
                "Chapter ID": "chapter-001",
                "Chapter Revision (Reference)": "revision-narration-proposal",
                "Passage Type": "Dialogue",
                "Dialogue Text": source,
                "GPT Assigned Character": "Narrator",
                "GPT Confidence (0–1)": "",
                "GPT Assigned Characters (JSON)": "",
                "Evidence / Notes (GPT)": evidence,
                "GPT Proposed Passage Type": "Narration",
                "Start (Reference)": 0,
                "End (Reference)": len(source),
            }],
        }
        passage = {
            "passage_id": "ps-reported-quote",
            "chapter_id": "chapter-001",
            "chapter_number": 1,
            "chapter_title": "The Arrival",
            "chapter_revision": "revision-narration-proposal",
            "start": 0,
            "end": len(source),
            "text": source,
            "kind": "needs_speaker_review",
        }
        plan = plan_character_workbook_import(
            document,
            series="Silver Archive",
            book_title="The Silver Archive",
            registry_rows=[],
            project_characters=[],
            chapter_id="chapter-001",
            chapter_revision="revision-narration-proposal",
            current_passages=[passage],
            current_assignments=[],
        )
        self.assertTrue(plan["ready"], plan["issues"])
        self.assertTrue(plan["partial_ready"])
        self.assertEqual(plan["assignments"][0]["speaker"], "Narrator")
        self.assertTrue(plan["assignments"][0]["classification_only"])
        self.assertEqual(plan["summary"]["dialogue_assignments"], 0)
        self.assertEqual(plan["summary"]["narration_reclassifications"], 1)
        self.assertEqual(plan["passage_reclassifications"][0]["reason"], evidence)
        diagnostics = character_workbook_assignment_diagnostics(document, plan)
        self.assertEqual(diagnostics["verified_dialogue_assignments"], 0)
        self.assertEqual(diagnostics["verified_narration_reclassifications"], 1)

        manual = {
            "start": 0,
            "end": len(source),
            "text": source,
            "speaker": "Mira",
            "speakers": ["Mira"],
            "source": "manual",
        }
        protected = plan_character_workbook_import(
            document,
            series="Silver Archive",
            book_title="The Silver Archive",
            registry_rows=[],
            project_characters=[],
            chapter_id="chapter-001",
            chapter_revision="revision-narration-proposal",
            current_passages=[passage],
            current_assignments=[manual],
        )
        self.assertFalse(protected["ready"])
        self.assertEqual(protected["assignments"], [])
        self.assertEqual(protected["superseded_assignments"], [])
        self.assertTrue(any("protected manual/unknown speaker assignment" in issue for issue in protected["issues"]))

        for incorrect_speaker in ("Third Person", "Mira"):
            invalid_document = {
                **document,
                "dialogue_rows": [{
                    **document["dialogue_rows"][0],
                    "GPT Assigned Character": incorrect_speaker,
                }],
            }
            invalid = plan_character_workbook_import(
                invalid_document,
                series="Silver Archive",
                book_title="The Silver Archive",
                registry_rows=[],
                project_characters=[],
                chapter_id="chapter-001",
                chapter_revision="revision-narration-proposal",
                current_passages=[passage],
                current_assignments=[],
            )
            self.assertFalse(invalid["ready"])
            self.assertEqual(invalid["assignments"], [])
            self.assertTrue(any("proposes Narration" in issue for issue in invalid["issues"]))

        stale_document = {
            **document,
            "dialogue_rows": [{
                **document["dialogue_rows"][0],
                "Dialogue Text": "A different line with the same workbook identity.",
            }],
        }
        stale = plan_character_workbook_import(
            stale_document,
            series="Silver Archive",
            book_title="The Silver Archive",
            registry_rows=[],
            project_characters=[],
            chapter_id="chapter-001",
            chapter_revision="revision-narration-proposal",
            current_passages=[passage],
            current_assignments=[],
        )
        self.assertFalse(stale["ready"])
        self.assertEqual(stale["assignments"], [])
        self.assertTrue(any("could not be safely matched" in issue for issue in stale["issues"]))

    def test_import_plan_accepts_exact_unchanged_dialogue_to_narrator_reclassification(self):
        source = "She remembered the words: “You must leave before dawn.”"
        document = {
            "schema_version": 1,
            "info": {
                "Series Name": "Silver Archive",
                "Book Title": "The Silver Archive",
                "Chapter ID": "chapter-001",
                "Chapter Revision": "revision-abc",
            },
            "characters": [],
            "dialogue_rows": [{
                "Passage ID": "retired-dialogue-id",
                "Chapter ID": "chapter-001",
                "Chapter Revision (Reference)": "revision-abc",
                "Passage Type": "Dialogue",
                "Dialogue Text": source,
                "GPT Assigned Character": "",
                "GPT Confidence (0–1)": "",
                "Start (Reference)": 0,
                "End (Reference)": len(source),
            }],
            "_active_chapter_text": source,
        }
        passages = [{
            "passage_id": "current-narrator-id", "chapter_id": "chapter-001",
            "chapter_number": 1, "chapter_title": "The Arrival",
            "chapter_revision": "revision-abc", "start": 0,
            "end": len(source), "text": source, "kind": "narration",
            "source": "automatic_non_dialogue",
        }]
        stale_ai = {
            "start": 0, "end": len(source), "text": source,
            "speaker": "Legacy GPT speaker", "source": "ai",
        }
        plan = plan_character_workbook_import(
            document, series="Silver Archive", book_title="The Silver Archive",
            registry_rows=[], project_characters=[], chapter_id="chapter-001",
            chapter_revision="revision-abc", current_passages=passages,
            current_assignments=[stale_ai],
        )
        self.assertTrue(plan["ready"], plan["issues"])
        self.assertEqual(plan["assignments"], [])
        self.assertEqual(len(plan["passage_reclassifications"]), 1)
        self.assertEqual(plan["passage_reclassifications"][0]["passage_id"], "current-narrator-id")
        self.assertEqual(plan["passage_reclassifications"][0]["to_type"], "Narration")
        self.assertEqual(len(plan["superseded_assignments"]), 1)
        self.assertEqual(plan["superseded_assignments"][0]["source"], "ai")

        protected_manual = {
            "start": 0, "end": len(source), "text": source,
            "speaker": "Mira", "source": "manual",
        }
        blocked = plan_character_workbook_import(
            document, series="Silver Archive", book_title="The Silver Archive",
            registry_rows=[], project_characters=[], chapter_id="chapter-001",
            chapter_revision="revision-abc", current_passages=passages,
            current_assignments=[protected_manual],
        )
        self.assertFalse(blocked["ready"])
        self.assertEqual(blocked["superseded_assignments"], [])
        self.assertTrue(any("protected manual" in issue for issue in blocked["issues"]))

    def test_import_plan_accepts_changed_gpt_wording_as_a_separate_user_confirmed_proposal(self):
        original = "“Helo, Mira!”"
        proposed = "“Hello, Mira!”"
        document = {
            "schema_version": 1,
            "info": {
                "Series Name": "Silver Archive",
                "Book Title": "The Silver Archive",
                "Chapter ID": "chapter-001",
                "Chapter Revision": "revision-abc",
            },
            "characters": [{
                "full_name": "Mira", "aliases": [], "version": "",
                "notes": "", "included_in_book": True,
            }],
            "dialogue_rows": [{
                "Passage ID": "ps-mira",
                "Chapter ID": "chapter-001",
                "Chapter Revision (Reference)": "revision-abc",
                "Passage Type": "Dialogue",
                "Dialogue Text": original,
                "GPT Assigned Character": "Mira",
                "GPT Confidence (0–1)": "0.98",
                "Start (Reference)": 0,
                "End (Reference)": len(original),
                "GPT Proposed Source Text": proposed,
                "GPT Text Correction Reason": "Corrected an obvious transcription typo; the same character is speaking.",
            }],
            "_active_chapter_text": original,
        }
        passages = [{
            "passage_id": "ps-mira", "chapter_id": "chapter-001",
            "chapter_number": 1, "chapter_title": "The Arrival",
            "chapter_revision": "revision-abc", "start": 0,
            "end": len(original), "text": original, "kind": "character_dialogue",
        }]
        plan = plan_character_workbook_import(
            document, series="Silver Archive", book_title="The Silver Archive",
            registry_rows=[], project_characters=[], chapter_id="chapter-001",
            chapter_revision="revision-abc", current_passages=passages,
            current_assignments=[],
        )
        self.assertTrue(plan["ready"], plan["issues"])
        self.assertEqual(plan["assignments"][0]["speaker"], "Mira")
        self.assertEqual(plan["assignments"][0]["text"], original)
        self.assertEqual(len(plan["text_corrections"]), 1)
        self.assertEqual(plan["text_corrections"][0]["source_text"], original)
        self.assertEqual(plan["text_corrections"][0]["proposed_text"], proposed)

        invalid = dict(document)
        invalid["dialogue_rows"] = [dict(document["dialogue_rows"][0])]
        invalid["dialogue_rows"][0]["GPT Text Correction Reason"] = ""
        blocked = plan_character_workbook_import(
            invalid, series="Silver Archive", book_title="The Silver Archive",
            registry_rows=[], project_characters=[], chapter_id="chapter-001",
            chapter_revision="revision-abc", current_passages=passages,
            current_assignments=[],
        )
        self.assertFalse(blocked["ready"])
        self.assertTrue(any("no GPT Text Correction Reason" in issue for issue in blocked["issues"]))

    def test_complete_book_export_includes_text_proposal_columns_and_speaker_roles_sheet(self):
        source = "Narration introduces Mira. “Helo, Mira!”"
        dialogue = "“Helo, Mira!”"
        start = source.index(dialogue)
        chapters = [{
            "chapter_id": "chapter-001", "chapter_number": 1,
            "chapter_title": "The Arrival", "chapter_revision": "revision-abc",
            "text": source,
        }]
        passages = [
            {
                "passage_id": "ps-narration", "chapter_id": "chapter-001",
                "chapter_number": 1, "chapter_title": "The Arrival",
                "chapter_revision": "revision-abc", "start": 0,
                "end": source.index(" “"), "text": "Narration introduces Mira.",
                "kind": "narration",
            },
            {
                "passage_id": "ps-dialogue", "chapter_id": "chapter-001",
                "chapter_number": 1, "chapter_title": "The Arrival",
                "chapter_revision": "revision-abc", "start": start,
                "end": start + len(dialogue), "text": dialogue,
                "kind": "character_dialogue",
            },
        ]
        payload = create_complete_book_character_workbook_bytes(
            {
                "project_title": "The Silver Archive",
                "series_name": "Silver Archive",
                "source_correction_history": [{
                    "chapter_id": "chapter-001", "chapter_number": 1,
                    "chapter_title": "The Arrival", "passage_id": "old-passage-id",
                    "source_text": "“Helo, Mira!”", "approved_text": "“Hello, Mira!”",
                    "reason": "Corrected an obvious typo.", "applied_at": "2026-11-26T21:00:00+05:30",
                }],
            },
            chapters, passages,
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "complete-book.xlsx"
            path.write_bytes(payload)
            parsed = read_character_workbook(path)
        dialogue_row = next(row for row in parsed["dialogue_rows"] if row["Passage ID"] == "ps-dialogue")
        self.assertIn("GPT Proposed Source Text", dialogue_row)
        self.assertIn("GPT Text Correction Reason", dialogue_row)
        self.assertEqual(parsed["speaker_roles"][0]["Canonical Value"], "Third Person")
        self.assertIn("global third person fallback voice", parsed["speaker_roles"][0]["Application Routing"].casefold())
        self.assertEqual(parsed["source_correction_history"][0]["User-Approved Source Text"], "“Hello, Mira!”")



    def test_partial_import_plan_retains_verified_rows_when_other_dialogue_is_unresolved(self):
        source = '“Mira, listen!” “Rina, wait!”'
        first = '“Mira, listen!”'
        second = '“Rina, wait!”'
        first_start = source.index(first)
        second_start = source.index(second)
        revision = "revision-partial-001"
        document = {
            "schema_version": 1,
            "info": {
                "Series Name": "Silver Archive", "Book Title": "The Silver Archive",
                "Chapter ID": "chapter-001", "Chapter Revision": revision,
            },
            "_active_chapter_text": source,
            "characters": [{
                "full_name": "Mira", "aliases": [], "version": "",
                "notes": "Confirmed Character Register identity.", "included_in_book": True,
            }],
            "dialogue_rows": [
                {
                    "Passage ID": "ps-mira", "Chapter ID": "chapter-001",
                    "Chapter Revision (Reference)": revision, "Passage Type": "Dialogue",
                    "Dialogue Text": first, "GPT Assigned Character": "Mira",
                    "GPT Confidence (0–1)": "0.99",
                    "Start (Reference)": first_start, "End (Reference)": first_start + len(first),
                },
                {
                    "Passage ID": "retired-unmatched", "Chapter ID": "chapter-001",
                    "Chapter Revision (Reference)": revision, "Passage Type": "Dialogue",
                    "Dialogue Text": "old unrelated wording", "GPT Assigned Character": "Mira",
                    "GPT Confidence (0–1)": "0.91",
                    "Start (Reference)": 100, "End (Reference)": 120,
                },
            ],
        }
        passages = [
            {
                "passage_id": "ps-mira", "chapter_id": "chapter-001", "chapter_number": 1,
                "chapter_title": "The Opening", "chapter_revision": revision,
                "start": first_start, "end": first_start + len(first), "text": first,
                "kind": "character_dialogue", "assignment_state": "pending",
            },
            {
                "passage_id": "ps-rina", "chapter_id": "chapter-001", "chapter_number": 1,
                "chapter_title": "The Opening", "chapter_revision": revision,
                "start": second_start, "end": second_start + len(second), "text": second,
                "kind": "character_dialogue", "assignment_state": "pending",
            },
        ]
        plan = plan_character_workbook_import(
            document, series="Silver Archive", book_title="The Silver Archive",
            registry_rows=[], project_characters=[], chapter_id="chapter-001",
            chapter_revision=revision, current_passages=passages, current_assignments=[],
        )
        self.assertFalse(plan["ready"], plan["issues"])
        self.assertTrue(plan["partial_ready"])
        self.assertEqual([row["passage_id"] for row in plan["assignments"]], ["ps-mira"])
        self.assertEqual([row["canonical_name"] for row in plan["characters"]], ["Mira"])
        self.assertGreaterEqual(plan["partial_summary"]["skipped_issues"], 1)

    def test_complete_book_partial_plan_can_retain_exact_saved_assignments_without_rewriting(self):
        with tempfile.TemporaryDirectory() as tmp:
            _path, chapters, _passages, document = self._complete_book_fixture(Path(tmp))
            document["characters"] = [{
                "full_name": "Mira", "aliases": ["Captain Mira"], "version": "",
                "notes": "Confirmed in the book.", "included_in_book": True,
            }]
            p1_row = next(row for row in document["dialogue_rows"] if row["Passage ID"] == "p1-dialogue")
            p1_row["GPT Assigned Character"] = "Mira"
            p1_row["GPT Confidence (0–1)"] = "0.98"
            p2_row = next(row for row in document["dialogue_rows"] if row["Passage ID"] == "p2-dialogue")
            p2_row["GPT Assigned Character"] = "Mira"
            p2_row["GPT Confidence (0–1)"] = "0.97"
            p2_row["Dialogue Text"] = "This stale text is not the current source span."

            p1_passage = next(row for row in chapters[0]["current_passages"] if row["passage_id"] == "p1-dialogue")
            chapters[0]["current_assignments"] = [{
                "passage_id": p1_passage["passage_id"],
                "chapter_revision": p1_passage["chapter_revision"],
                "start": p1_passage["start"], "end": p1_passage["end"],
                "text": p1_passage["text"], "speaker": "Mira", "speakers": ["Mira"],
                "source": "manual", "multi_speaker_mode": "single",
                "series": "Silver Archive",
            }]
            progress = []
            plan = plan_complete_book_character_workbook_import(
                document, series="Silver Archive", book_title="The Silver Archive",
                registry_rows=[], project_characters=[], current_chapters=chapters,
                progress_callback=lambda value, stage, message: progress.append((value, stage, message)),
            )
            self.assertFalse(plan["ready"], plan["issues"])
            self.assertTrue(plan["partial_ready"])
            self.assertEqual(plan["assignments"], [])
            self.assertEqual(len(plan["preserved_assignments"]), 1)
            self.assertEqual(plan["preserved_assignments"][0]["passage_id"], "p1-dialogue")
            self.assertEqual(plan["preserved_assignments"][0]["speakers"], ["Mira"])
            self.assertEqual(plan["partial_summary"]["existing_assignments_preserved"], 1)
            self.assertEqual(plan["summary"]["existing_assignments_preserved"], 1)
            self.assertEqual(plan["summary"]["dialogue_assignments"], 0)
            self.assertTrue(any("exact source text" in issue.casefold() for issue in plan["issues"]))
            self.assertTrue(any(stage.startswith("Checking chapter") for _, stage, _ in progress))

    def test_complete_book_partial_plan_keeps_verified_chapter_assignments(self):
        with tempfile.TemporaryDirectory() as tmp:
            _path, chapters, _passages, document = self._complete_book_fixture(Path(tmp))
            document["characters"] = [{
                "full_name": "Mira", "aliases": ["Captain Mira"], "version": "",
                "notes": "Confirmed in the book.", "included_in_book": True,
            }]
            for row in document["dialogue_rows"]:
                if row["Passage ID"] == "p1-dialogue":
                    row["GPT Assigned Character"] = "Mira"
                    row["GPT Confidence (0–1)"] = "0.98"
                elif row["Passage ID"] == "p2-dialogue":
                    row["GPT Assigned Character"] = "Mira"
                    row["GPT Confidence (0–1)"] = "0.97"
                    row["Dialogue Text"] = "This is no longer the active source span."
            plan = plan_complete_book_character_workbook_import(
                document, series="Silver Archive", book_title="The Silver Archive",
                registry_rows=[], project_characters=[], current_chapters=chapters,
            )
            self.assertFalse(plan["ready"], plan["issues"])
            self.assertTrue(plan["partial_ready"])
            self.assertIn("p1-dialogue", [row["passage_id"] for row in plan["assignments"]])
            self.assertNotIn("p2-dialogue", [row["passage_id"] for row in plan["assignments"]])
            self.assertTrue(any(
                "does not match the active chapter's exact source text at its recorded offsets" in issue
                for issue in plan["issues"]
            ))
            self.assertNotIn(
                ("p2-dialogue", "p2-dialogue"),
                [(row["workbook_passage_id"], row["current_passage_id"]) for row in plan["passage_mappings"]],
            )
            self.assertEqual(plan["summary"]["dialogue_assignments"], 1)

if __name__ == "__main__":
    unittest.main()


class StageFRealWorkbookRegressionTests(unittest.TestCase):
    def _document_and_passages(self, source, passages_text, *, scalar_first=None, json_speakers=None):
        revision = "revision-stage-f-regression"
        rows, passages = [], []
        characters = [
            {"full_name": "Mira Laurent", "aliases": ["Mira"], "version": "", "notes": "", "included_in_book": True},
            {"full_name": "Rina Vale", "aliases": ["Rina"], "version": "", "notes": "", "included_in_book": True},
        ]
        cursor = 0
        for index, text in enumerate(passages_text, 1):
            start = source.index(text, cursor)
            end = start + len(text)
            cursor = end
            passage_id = "ps-stage-f-%d" % index
            rows.append({
                "Passage ID": passage_id, "Chapter ID": "chapter-001",
                "Chapter Revision (Reference)": revision, "Passage Type": "Dialogue",
                "Dialogue Text": text,
                "GPT Assigned Character": scalar_first if index == 1 and scalar_first is not None else ("Mira Laurent" if index == 1 else "Rina Vale"),
                "GPT Assigned Characters (JSON)": json_speakers if index == 1 and json_speakers is not None else "",
                "GPT Multi-Speaker Mode": "chorus" if index == 1 and json_speakers else "single",
                "GPT Confidence (0–1)": "0.97",
                "Start (Reference)": start, "End (Reference)": end,
            })
            passages.append({
                "passage_id": passage_id, "chapter_id": "chapter-001",
                "chapter_number": 1, "chapter_title": "Regression",
                "chapter_revision": revision, "start": start, "end": end,
                "text": text, "kind": "character_dialogue",
            })
        document = {
            "schema_version": 1,
            "info": {
                "Series Name": "Silver Archive", "Book Title": "The Silver Archive",
                "Chapter ID": "chapter-001", "Chapter Revision": revision,
            },
            "_active_chapter_text": source,
            "characters": characters,
            "dialogue_rows": rows,
        }
        return document, passages, revision

    def test_single_speaker_alias_and_json_canonical_name_resolve_to_same_identity(self):
        source = "“I am here.”"
        document, passages, revision = self._document_and_passages(
            source, [source], scalar_first="Mira", json_speakers='["Mira Laurent", "Rina Vale"]'
        )
        plan = plan_character_workbook_import(
            document, series="Silver Archive", book_title="The Silver Archive",
            registry_rows=[], project_characters=[], chapter_id="chapter-001",
            chapter_revision=revision, current_passages=passages, current_assignments=[],
        )
        self.assertTrue(plan["ready"], plan["issues"])
        self.assertEqual(plan["assignments"][0]["speakers"], ["Mira Laurent", "Rina Vale"])

    def test_scalar_and_json_names_for_different_characters_remain_rejected(self):
        source = "“I am here.”"
        document, passages, revision = self._document_and_passages(
            source, [source], scalar_first="Mira", json_speakers='["Rina Vale", "Mira Laurent"]'
        )
        plan = plan_character_workbook_import(
            document, series="Silver Archive", book_title="The Silver Archive",
            registry_rows=[], project_characters=[], chapter_id="chapter-001",
            chapter_revision=revision, current_passages=passages, current_assignments=[],
        )
        self.assertFalse(plan["ready"])
        self.assertEqual(plan["assignments"], [])
        self.assertTrue(any("same canonical character" in issue for issue in plan["issues"]))

    def test_parser_defers_scalar_json_agreement_until_character_aliases_are_available(self):
        row = {
            "GPT Assigned Character": "Captain Mira",
            "GPT Assigned Characters (JSON)": '["Mira Laurent", "Rina Vale"]',
        }
        self.assertEqual(_workbook_speaker_names(row), ["Mira Laurent", "Rina Vale"])
        token_map = {
            "captain mira": {"mira laurent|"},
            "mira laurent": {"mira laurent|"},
            "rina vale": {"rina vale|"},
        }
        self.assertEqual(_workbook_speaker_names(row, token_map=token_map), ["Mira Laurent", "Rina Vale"])

    def test_stale_ai_span_can_be_retired_when_exact_current_passages_cover_it(self):
        first, second = "“Mira.”", "“Rina.”"
        source = first + " \n " + second
        document, passages, revision = self._document_and_passages(source, [first, second])
        stale = {
            "start": 0, "end": len(source), "text": "old pre-segmentation source",
            "speaker": "Legacy AI", "speakers": ["Legacy AI"], "source": "ai",
        }
        plan = plan_character_workbook_import(
            document, series="Silver Archive", book_title="The Silver Archive",
            registry_rows=[], project_characters=[], chapter_id="chapter-001",
            chapter_revision=revision, current_passages=passages, current_assignments=[stale],
        )
        self.assertTrue(plan["ready"], plan["issues"])
        self.assertEqual(len(plan["superseded_assignments"]), 1)
        self.assertEqual(len(plan["assignments"]), 2)
        self.assertEqual([row["speaker"] for row in plan["assignments"]], ["Mira Laurent", "Rina Vale"])

    def test_stale_ai_span_with_uncovered_source_text_is_still_preserved(self):
        first, second = "“Mira.”", "“Rina.”"
        source = first + " spoken gap " + second
        document, passages, revision = self._document_and_passages(source, [first, second])
        passages = passages[:1]
        stale = {
            "start": 0, "end": len(source), "text": "old pre-segmentation source",
            "speaker": "Legacy AI", "speakers": ["Legacy AI"], "source": "ai",
        }
        plan = plan_character_workbook_import(
            document, series="Silver Archive", book_title="The Silver Archive",
            registry_rows=[], project_characters=[], chapter_id="chapter-001",
            chapter_revision=revision, current_passages=passages, current_assignments=[stale],
        )
        self.assertFalse(plan["ready"])
        self.assertEqual(plan["superseded_assignments"], [])
        self.assertTrue(any("not fully covered by exact current source passages" in issue for issue in plan["issues"]))


class CharacterWorkbookUniqueTextReanchorTests(unittest.TestCase):
    def test_complete_book_import_rebases_unique_exact_dialogue_after_id_offset_and_revision_change(self):
        with tempfile.TemporaryDirectory(prefix="ryu-unique-dialogue-reanchor-") as tmp:
            fixture = CharacterWorkbookRoundTripTests()
            _path, chapters, _passages, document = fixture._complete_book_fixture(Path(tmp))
            document["characters"] = [{
                "full_name": "Ruija", "aliases": [], "version": "",
                "notes": "Speaker identity supplied by the completed workbook.",
                "included_in_book": True,
            }]

            first_dialogue = next(
                row for row in document["dialogue_rows"]
                if row.get("Passage ID") == "p1-dialogue"
            )
            original_start = int(float(first_dialogue["Start (Reference)"]))
            original_end = int(float(first_dialogue["End (Reference)"]))
            first_dialogue["Passage ID"] = "retired-p1-dialogue-id"
            first_dialogue["Chapter Revision (Reference)"] = "older-segmentation-revision"
            first_dialogue["Start (Reference)"] = original_start + 1
            first_dialogue["End (Reference)"] = original_end + 1

            for row in document["dialogue_rows"]:
                if str(row.get("Passage Type") or "").casefold() == "dialogue":
                    row["GPT Assigned Character"] = "Ruija"
                    row["GPT Confidence (0–1)"] = "0.97"

            plan = plan_complete_book_character_workbook_import(
                document,
                series="Silver Archive",
                book_title="The Silver Archive",
                registry_rows=[],
                project_characters=[],
                current_chapters=chapters,
            )

            self.assertTrue(plan["ready"], plan["issues"])
            rebased = [
                row for row in plan["passage_rebases"]
                if row.get("workbook_passage_id") == "retired-p1-dialogue-id"
            ]
            self.assertEqual(len(rebased), 1)
            self.assertEqual(rebased[0]["current_passage_id"], "p1-dialogue")
            self.assertEqual(rebased[0]["chapter_id"], "chapter-001")
            self.assertEqual(rebased[0]["start"], original_start)
            self.assertEqual(rebased[0]["end"], original_end)

            first_assignment = next(
                row for row in plan["assignments"]
                if row.get("passage_id") == "p1-dialogue"
            )
            self.assertEqual(first_assignment["speaker"], "Ruija")
            self.assertEqual(first_assignment["text"], "“Mira, listen!”")

    def test_unique_text_reanchor_refuses_repeated_exact_dialogue(self):
        dialogue = "“Ruija, wait!”"
        source = dialogue + "\nThe corridor was quiet.\n" + dialogue
        first_start = source.find(dialogue)
        second_start = source.find(dialogue, first_start + 1)
        revision = "active-revision"
        document = {
            "schema_version": 1,
            "info": {
                "Series Name": "Silver Archive",
                "Book Title": "The Silver Archive",
                "Chapter ID": "chapter-001",
                "Chapter Revision": revision,
            },
            "_active_chapter_text": source,
            "characters": [{
                "full_name": "Ruija", "aliases": [], "version": "",
                "notes": "", "included_in_book": True,
            }],
            "dialogue_rows": [{
                "Passage ID": "retired-dialogue-id",
                "Chapter ID": "chapter-001",
                "Chapter Revision (Reference)": "older-revision",
                "Passage Type": "Dialogue",
                "Dialogue Text": dialogue,
                "GPT Assigned Character": "Ruija",
                "GPT Confidence (0–1)": "0.97",
                "Start (Reference)": 1,
                "End (Reference)": 1 + len(dialogue),
            }],
        }
        passages = [
            {
                "passage_id": "current-dialogue-1", "chapter_id": "chapter-001",
                "chapter_number": 1, "chapter_title": "The Opening",
                "chapter_revision": revision, "start": first_start,
                "end": first_start + len(dialogue), "text": dialogue,
                "kind": "character_dialogue",
            },
            {
                "passage_id": "current-dialogue-2", "chapter_id": "chapter-001",
                "chapter_number": 1, "chapter_title": "The Opening",
                "chapter_revision": revision, "start": second_start,
                "end": second_start + len(dialogue), "text": dialogue,
                "kind": "character_dialogue",
            },
        ]

        plan = plan_character_workbook_import(
            document, series="Silver Archive", book_title="The Silver Archive",
            registry_rows=[], project_characters=[], chapter_id="chapter-001",
            chapter_revision=revision, current_passages=passages,
            current_assignments=[],
        )

        self.assertFalse(plan["ready"])
        self.assertEqual(plan["assignments"], [])
        self.assertTrue(any(
            "occurs more than once" in issue for issue in plan["issues"]
        ))

    def test_unique_text_reanchor_refuses_text_that_is_not_a_complete_current_passage(self):
        dialogue = "“Ruija, wait!”"
        source = "Someone called. " + dialogue + " The corridor was quiet."
        revision = "active-revision"
        document = {
            "schema_version": 1,
            "info": {
                "Series Name": "Silver Archive",
                "Book Title": "The Silver Archive",
                "Chapter ID": "chapter-001",
                "Chapter Revision": revision,
            },
            "_active_chapter_text": source,
            "characters": [{
                "full_name": "Ruija", "aliases": [], "version": "",
                "notes": "", "included_in_book": True,
            }],
            "dialogue_rows": [{
                "Passage ID": "retired-dialogue-id",
                "Chapter ID": "chapter-001",
                "Chapter Revision (Reference)": "older-revision",
                "Passage Type": "Dialogue",
                "Dialogue Text": dialogue,
                "GPT Assigned Character": "Ruija",
                "GPT Confidence (0–1)": "0.97",
                "Start (Reference)": 1,
                "End (Reference)": 1 + len(dialogue),
            }],
        }
        passages = [{
            "passage_id": "current-merged-passage",
            "chapter_id": "chapter-001",
            "chapter_number": 1,
            "chapter_title": "The Opening",
            "chapter_revision": revision,
            "start": 0,
            "end": len(source),
            "text": source,
            "kind": "character_dialogue",
        }]

        plan = plan_character_workbook_import(
            document, series="Silver Archive", book_title="The Silver Archive",
            registry_rows=[], project_characters=[], chapter_id="chapter-001",
            chapter_revision=revision, current_passages=passages,
            current_assignments=[],
        )

        self.assertFalse(plan["ready"])
        self.assertEqual(plan["assignments"], [])
        self.assertTrue(any(
            "does not match one complete current passage boundary" in issue
            for issue in plan["issues"]
        ))


    def test_complete_book_reanchors_exact_passages_when_chapter_text_changes_elsewhere(self):
        with tempfile.TemporaryDirectory(prefix="ryu-changed-chapter-reanchor-") as tmp:
            fixture = CharacterWorkbookRoundTripTests()
            _path, chapters, _passages, document = fixture._complete_book_fixture(Path(tmp))
            document["characters"] = [{
                "full_name": "Ruija", "aliases": [], "version": "",
                "notes": "Speaker identity supplied by the completed workbook.",
                "included_in_book": True,
            }]
            for row in document["dialogue_rows"]:
                if str(row.get("Passage Type") or "").casefold() == "dialogue":
                    row["GPT Assigned Character"] = "Ruija"
                    row["GPT Confidence (0–1)"] = "0.97"

            chapter = chapters[0]
            prefix = "A newly inserted paragraph before the existing dialogue.\n"
            chapter["text"] = prefix + chapter["text"]
            chapter["chapter_revision"] = "revision-after-source-edit"
            for index, passage in enumerate(chapter["current_passages"], 1):
                passage["start"] = int(passage["start"]) + len(prefix)
                passage["end"] = int(passage["end"]) + len(prefix)
                passage["passage_id"] = "resegmented-" + str(passage["passage_id"])
                passage["chapter_revision"] = chapter["chapter_revision"]

            plan = plan_complete_book_character_workbook_import(
                document,
                series="Silver Archive",
                book_title="The Silver Archive",
                registry_rows=[],
                project_characters=[],
                current_chapters=chapters,
            )

            self.assertFalse(plan["ready"], plan["issues"])
            self.assertTrue(plan["partial_ready"])
            self.assertEqual(plan["summary"]["chapters_with_source_changes"], 1)
            self.assertTrue(any(
                "Chapter 1" in issue
                and "complete source text changed" in issue
                and "explicitly confirmed partial import" in issue
                for issue in plan["issues"]
            ))
            changed_chapter = next(
                row for row in plan["chapter_assignments"]
                if row["chapter_id"] == "chapter-001"
            )
            self.assertFalse(changed_chapter["source_verified"])
            self.assertTrue(changed_chapter["source_text_changed"])
            self.assertEqual(changed_chapter["passage_matching"], "exact_unique_source_spans")

            dialogue_assignment = next(
                row for row in plan["assignments"]
                if row["chapter_id"] == "chapter-001"
                and row["text"] == "“Mira, listen!”"
            )
            self.assertEqual(dialogue_assignment["passage_id"], "resegmented-p1-dialogue")
            self.assertEqual(dialogue_assignment["speaker"], "Ruija")
            self.assertEqual(dialogue_assignment["start"], len(prefix))

            current_ids = {row["passage_id"] for row in chapter["current_passages"]}
            self.assertTrue(current_ids.issuperset(
                row["current_passage_id"]
                for row in plan["passage_mappings"]
                if row["chapter_id"] == "chapter-001"
            ))


    def test_unique_exact_reanchor_accepts_old_row_revision_with_current_exact_boundary(self):
        dialogue = "“Ruija, wait!”"
        source_text = "A short lead-in. " + dialogue + " A short ending."
        start = source_text.index(dialogue)
        end = start + len(dialogue)
        active_revision = "active-revision"
        document = {
            "schema_version": 1,
            "info": {
                "Series Name": "Silver Archive",
                "Book Title": "The Silver Archive",
                "Chapter ID": "chapter-001",
                "Chapter Revision": active_revision,
            },
            "_active_chapter_text": source_text,
            "characters": [{
                "full_name": "Ruija", "aliases": [], "version": "",
                "notes": "", "included_in_book": True,
            }],
            "dialogue_rows": [{
                "Passage ID": "retired-dialogue-id",
                "Chapter ID": "chapter-001",
                "Chapter Revision (Reference)": "old-row-revision",
                "Passage Type": "Dialogue",
                "Dialogue Text": dialogue,
                "GPT Assigned Character": "Ruija",
                "GPT Confidence (0–1)": "0.97",
                "Start (Reference)": start + 1,
                "End (Reference)": end + 1,
            }],
        }
        passages = [{
            "passage_id": "current-dialogue-id",
            "chapter_id": "chapter-001",
            "chapter_number": 1,
            "chapter_title": "The Opening",
            "chapter_revision": active_revision,
            "start": start,
            "end": end,
            "text": dialogue,
            "kind": "character_dialogue",
        }]

        plan = plan_character_workbook_import(
            document, series="Silver Archive", book_title="The Silver Archive",
            registry_rows=[], project_characters=[], chapter_id="chapter-001",
            chapter_revision=active_revision, current_passages=passages,
            current_assignments=[],
        )

        self.assertTrue(plan["ready"], plan["issues"])
        self.assertEqual(plan["assignments"][0]["passage_id"], "current-dialogue-id")
        self.assertEqual(plan["assignments"][0]["speaker"], "Ruija")
        self.assertEqual(plan["passage_rebases"][0]["workbook_passage_id"], "retired-dialogue-id")
