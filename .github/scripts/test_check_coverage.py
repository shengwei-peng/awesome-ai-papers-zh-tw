"""Self-test for check_coverage.py (stdlib only): python3 -m unittest discover -s .github/scripts"""

import io
import tempfile
import unittest
import urllib.error
from datetime import date
from pathlib import Path
from unittest import mock

import check_coverage as cc

TODAY = date(2026, 10, 13)


def fake_hf(lists: dict[date, list[str]]):
    return lambda day: lists.get(day, [])


class TranslatedIdsTest(unittest.TestCase):
    def test_reads_arxiv_ids_from_markdown_file_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ["2610.00001_A_Paper.md", "2610.00002_B.md", "notes.txt"]:
                (Path(tmp) / name).write_text("x")

            self.assertEqual(cc.translated_ids(Path(tmp)), {"2610.00001", "2610.00002"})


class CheckTest(unittest.TestCase):
    def test_passes_when_the_settled_day_is_fully_translated(self):
        hf = fake_hf({date(2026, 10, 10): ["a", "b"], date(2026, 10, 12): ["c"]})

        problems = cc.check(TODAY, hf, translated={"a", "b", "c"}, max_missing=0)

        self.assertEqual(problems, [])

    def test_reports_missing_papers_from_the_settled_day(self):
        hf = fake_hf({date(2026, 10, 10): ["a", "b", "c"], date(2026, 10, 12): ["d"]})

        problems = cc.check(TODAY, hf, translated={"a", "d"}, max_missing=0)

        self.assertEqual(len(problems), 1)
        self.assertIn("2026-10-10", problems[0])
        self.assertIn("2/3", problems[0])
        self.assertIn("b, c", problems[0])

    def test_tolerates_up_to_max_missing(self):
        hf = fake_hf({date(2026, 10, 10): ["a", "b"], date(2026, 10, 12): ["c"]})

        self.assertEqual(cc.check(TODAY, hf, translated={"a", "c"}, max_missing=1), [])

    def test_flags_a_run_that_did_not_happen_at_all(self):
        # Yesterday is still being re-swept, but zero coverage means the translator never ran
        hf = fake_hf({date(2026, 10, 12): ["x", "y"]})

        problems = cc.check(TODAY, hf, translated=set(), max_missing=0)

        self.assertEqual(len(problems), 1)
        self.assertIn("2026-10-12", problems[0])
        self.assertIn("none of 2", problems[0])

    def test_partial_coverage_of_yesterday_is_fine(self):
        hf = fake_hf({date(2026, 10, 12): ["x", "y"]})

        self.assertEqual(cc.check(TODAY, hf, translated={"x"}, max_missing=0), [])

    def test_days_without_papers_are_fine(self):
        self.assertEqual(cc.check(TODAY, fake_hf({}), translated=set(), max_missing=0), [])

    def test_a_given_date_is_held_to_the_settled_standard(self):
        hf = fake_hf({date(2026, 10, 1): ["a", "b"]})

        problems = cc.check(TODAY, hf, translated={"a"}, max_missing=0, only=date(2026, 10, 1))

        self.assertEqual(len(problems), 1)
        self.assertIn("2026-10-01", problems[0])


class HfIdsTest(unittest.TestCase):
    def test_a_date_hf_has_not_opened_yet_has_no_papers(self):
        body = b'{"error":"\\"date\\" must be less than or equal to \\"2026-10-12T00:00:00.000Z\\""}'
        error = urllib.error.HTTPError("url", 400, "Bad Request", {}, io.BytesIO(body))
        with mock.patch.object(cc.urllib.request, "urlopen", side_effect=error):
            self.assertEqual(cc.hf_ids(date(2026, 10, 13)), [])

    def test_other_http_errors_propagate(self):
        error = urllib.error.HTTPError("url", 500, "Server Error", {}, io.BytesIO(b"boom"))
        with mock.patch.object(cc.urllib.request, "urlopen", side_effect=error):
            with self.assertRaises(urllib.error.HTTPError):
                cc.hf_ids(date(2026, 10, 1))



GOOD_PAPER = "# 標題\n\n" + "".join(f"## {name}\n\n{'內容' * 30}\n\n---\n\n" for name in cc.REQUIRED_SECTIONS)


class QualityTest(unittest.TestCase):
    def _problems(self, files: dict[str, str]) -> list[str]:
        with tempfile.TemporaryDirectory() as tmp:
            for name, text in files.items():
                (Path(tmp) / name).write_text(text, encoding="utf-8")
            return cc.quality_problems(Path(tmp))

    def test_complete_paper_passes(self):
        self.assertEqual(self._problems({"2610.00001_A.md": GOOD_PAPER}), [])

    def test_flags_leaked_model_reasoning(self):
        leaked = GOOD_PAPER.replace("## 摘要翻譯\n\n", "## 摘要翻譯\n\n<mm:think>The user wants...</mm:think>\n")

        problems = self._problems({"2610.00001_A.md": leaked})

        self.assertEqual(len(problems), 1)
        self.assertIn("2610.00001_A.md", problems[0])
        self.assertIn("reasoning", problems[0])

    def test_quoted_think_tags_in_paper_content_are_fine(self):
        quoted = GOOD_PAPER.replace("## 深度分析\n\n", "## 深度分析\n\n模型輸出 `<think>...</think>` 推理軌跡。")

        self.assertEqual(self._problems({"2610.00001_A.md": quoted}), [])

    def test_model_subheadings_do_not_split_a_section(self):
        nested = GOOD_PAPER.replace("## 實務應用指南\n\n", "## 實務應用指南\n\n## 適用場景\n")

        self.assertEqual(self._problems({"2610.00001_A.md": nested}), [])

    def test_flags_missing_and_empty_sections(self):
        no_qa = GOOD_PAPER.replace("## 論文問答", "## 其他")
        empty_tldr = GOOD_PAPER.replace(f"## ⚡ TL;DR\n\n{'內容' * 30}", "## ⚡ TL;DR\n\n")

        problems = self._problems({"2610.00001_A.md": no_qa, "2610.00002_B.md": empty_tldr})

        self.assertEqual(len(problems), 2)
        self.assertIn("論文問答", problems[0])
        self.assertIn("⚡ TL;DR", problems[1])

    def test_main_fails_on_quality_problems_even_with_full_coverage(self):
        with mock.patch.object(cc, "check", return_value=[]), \
                mock.patch.object(cc, "quality_problems", return_value=["2610.00001_A.md: leaked model reasoning"]), \
                mock.patch.object(cc, "translated_ids", return_value=set()):
            self.assertEqual(cc.main(["check_coverage.py"]), 1)


if __name__ == "__main__":
    unittest.main()
