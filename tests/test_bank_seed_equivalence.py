"""种子数据单一数据源等价性：原 Python 行元组 → TOML 后逐表摘要一致。

摘要算法：``json.dumps(rows, ensure_ascii=False, separators=(",", ":"))`` 后 SHA-256。
冻结值取自合并前（125 个 ``seeds/books/book_*.py`` + 各 seeds 模块）的原始行元组，
任何行内容、顺序、类型的漂移都会被逐表拦下。

运行：.venv/Scripts/python.exe -m unittest tests.test_bank_seed_equivalence
"""

from __future__ import annotations

import hashlib
import json
import unittest
from pathlib import Path

from backend.bank_engine.seeds import (
    books,
    curriculum,
    curriculum_standards,
    dictionaries,
    exam_seed,
    migrated_textbook_seed,
    region_seed,
    school_seed,
    textbook_snapshot,
)

SEEDS_DIR = Path(books.__file__).parent
FROZEN: dict[str, tuple[int, str]] = {
    "books": (123, "4cd5735f2faa3e59b41f75cfa838bb95532382214339edd82066c502e0dd6ff7"),
    "chapters": (3426, "6f577ac4575d1a00f32ded3ab0149838bca5fe8b0558263b997d06441b3fe439"),
    "knowledge": (10927, "ce4185ba618f594e34c607d5873d4211de64af5e23fe5d24b576f590b00afe7f"),
    "snapshot_versions": (196, "567eb3d6c55a81fc516bb3e4e3a39b88d1c3aadde99099e500bf8e34203b7c2d"),
    "snapshot_books": (479, "6d46bff47859f41df6a05e80ab32010a8aa1f59cb5abea04182c5d9d06aa16cc"),
    "schools": (347, "0b2cabb6400e07f660dd82c3b52c116dab8e5a1201b74821dcdfefa2f021006f"),
    "subjects": (16, "9df74ce068a6209ec3b21a2016748c5ae1f354f58eea8560e280cdb3701c2c5d"),
    "grades": (12, "2b0d56f5773fdeecd7396355ade8a3e18f1417789621aa03295d0ad8399a5149"),
    "question_types": (5, "141621b12fd45d7dc819cc392f7c1c73341e60836353c0ea20f56b784dc0637a"),
    "solution_methods": (171, "055e898694265029f1db412c8a926a174eb230bcb3a1c86b6ebf9c7bd0525689"),
    "subject_thoughts": (32, "84adaaf1e6d4ec7c260d1b32a05c3a7d232f145e9c20c53ce79a9aaa9bfbce1c"),
    "core_competencies": (168, "8332d109ba7add3760e0134e4538c7e9409c3ee5edc38f27c59243317c344fc0"),
    "exam_types": (11, "378e792a97afe06afdb4c5c2d6aa5f16f8007b941bd41e962d5f6e80144107ed"),
    "exam_levels": (7, "b62bbea1a93399cfc435a9b9648aed8f2c0c9c6af4a73949b996b017eb888305"),
    "exam_orgs": (1, "6369b35f97446b6e17fe54beb9fb49fad628cbf1409b0622c2609ffdce5f80f8"),
    "exams": (1, "b544029a2407ebbd924d4cf250702935e0c4a76ffa0d42ec6422f1c52cf443be"),
    "exam_schools": (2, "2b6a7fd2d102b057c8fdfe56b15e5f54511fe0000ba31520a8ccded51851ff2d"),
    "qualities": (3, "ad6543936d7e2924b45094852e66888ad1f4663949118976a8d8630ff7e7185f"),
    "difficulties": (5, "01a0f5b1bce8d85048c4a278003cb56be5930592c459eccfaa78b02e103a35ea"),
    "migrated_books": (5, "e668d3dc1afa3f5c0292d3b6f94636defa8c0284d87de7504933d1bdf8e85503"),
    "migrated_chapters": (93, "9b8f26d887be4c4b1658c51cd3d6bb8a3881b303aab28101137cb9182a5bbaca"),
    "base_regions": (370, "9c874bc0e8f570e518f23649f7c43b67153945cfd2bc504f352685057eb6eb96"),
    "county_regions": (2844, "f375d8353cd152cb09176aa86df9a32a945e6967176b8825b328be3a763d15e5"),
    "provinces": (34, "d64e34290e469bcacbb538481107c876eb9042f4f0e93efc1c2da4da9e1a63e8"),
}


def _digest(rows) -> tuple[int, str]:
    blob = json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return len(rows), hashlib.sha256(blob).hexdigest()


class SeedDataEquivalenceTest(unittest.TestCase):
    def test_toml_sources_are_single_source(self) -> None:
        self.assertTrue((SEEDS_DIR / "books.toml").is_file())
        self.assertEqual(list(SEEDS_DIR.glob("books/book_*.py")), [])

    def test_every_table_matches_frozen_digest(self) -> None:
        tables = {
            "books": books.BOOK_ROWS,
            "chapters": books.CHAPTER_ROWS,
            "knowledge": books.KNOWLEDGE_ROWS,
            "snapshot_versions": textbook_snapshot.SNAPSHOT_VERSION_ROWS,
            "snapshot_books": textbook_snapshot.SNAPSHOT_BOOK_ROWS,
            "schools": school_seed.SCHOOL_ROWS,
            "subjects": curriculum.SUBJECT_ROWS,
            "grades": curriculum.GRADE_ROWS,
            "question_types": curriculum.QUESTION_TYPE_ROWS,
            "solution_methods": curriculum.SOLUTION_METHOD_ROWS,
            "subject_thoughts": curriculum_standards.SUBJECT_THOUGHT_ROWS,
            "core_competencies": curriculum_standards.CORE_COMPETENCY_ROWS,
            "exam_types": exam_seed.EXAM_TYPE_ROWS,
            "exam_levels": exam_seed.EXAM_LEVEL_ROWS,
            "exam_orgs": exam_seed.EXAM_ORG_ROWS,
            "exams": exam_seed.EXAM_ROWS,
            "exam_schools": exam_seed.EXAM_SCHOOL_ROWS,
            "qualities": dictionaries.QUALITY_SEED_ROWS,
            "difficulties": dictionaries.DIFFICULTY_SEED_ROWS,
            "migrated_books": migrated_textbook_seed.MIGRATED_BOOK_ROWS,
            "migrated_chapters": migrated_textbook_seed.MIGRATED_CHAPTER_ROWS,
            "base_regions": region_seed.BASE_REGION_ROWS,
            "county_regions": region_seed.COUNTY_ROWS,
            "provinces": tuple((n, c, tuple(ch)) for n, c, ch in region_seed.PROVINCE_TREE),
        }
        for name, (expected_count, expected_hash) in FROZEN.items():
            with self.subTest(table=name):
                self.assertEqual(_digest(tables[name]), (expected_count, expected_hash))

    def test_spot_checks_keep_original_values(self) -> None:
        primary = next(row for row in books.BOOK_ROWS if row[2] == "pmath_g1a")
        self.assertEqual(primary[:3], (1413, "人教版小学数学一年级上册", "pmath_g1a"))
        first_chapter = next(row for row in books.CHAPTER_ROWS if row[4] == 1413)
        self.assertEqual(first_chapter[1], "第一单元 准备课")
        self.assertIsNone(first_chapter[5])
        self.assertEqual(region_seed.BASE_REGION_ROWS[368][1:3], ("全国", "000000"))
        self.assertEqual(region_seed.COUNTY_ROWS[0][:3], (371, "东城区", "110101"))
        self.assertEqual(region_seed.COUNTY_ROWS[-1][2][:2], "65")
        self.assertEqual(school_seed.SCHOOL_ROWS[0][1], "黑山县第二高级中学")
        self.assertEqual(curriculum.CURRICULUM_COUNTS["dict_subject_thoughts"], 32)


if __name__ == "__main__":
    unittest.main()
