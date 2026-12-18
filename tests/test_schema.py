"""Offline checks on the SQL Server scripts delivered to operators."""
import re
import unittest
from pathlib import Path

SQL = Path(__file__).resolve().parents[1] / "sql"


def script(name):
    return (SQL / name).read_text(encoding="utf-8-sig")


class SchemaScripts(unittest.TestCase):
    def test_stage4_migration_is_also_in_full_schema(self):
        migration = script("stage4_review.sql").strip()
        self.assertIn(migration, script("ContextTranslate_full.sql"))
        self.assertIn("ADD PromptSettings NVARCHAR(MAX) NULL", migration)

    def test_diagnostics_use_selected_database_and_explicit_columns(self):
        for name in ("query.sql", "test_stage_1.sql", "audit_usage.sql"):
            with self.subTest(name=name):
                source = script(name)
                self.assertNotRegex(source, r"(?im)^\s*USE\s+|SELECT\s+\*")
                self.assertNotRegex(source, r"(?im)^\s*(?:DROP|UPDATE|DELETE|INSERT|ALTER|TRUNCATE)\b")
                self.assertIn("DB_NAME()", source)

    def test_issue_view_retains_five_diagnostics(self):
        view = script("ContextTranslate_full.sql").split("VIEW dbo.vw_ParagraphIssues AS")[1].split("\nGO")[0]
        self.assertEqual(view.count("dbo.ChapterParagraphs"), 2)
        for issue in ("speech_or_thought_without_speaker", "chapter_number_mismatch",
                      "confirmed_without_target", "merged_target_placeholder", "para_index_gap"):
            self.assertIn("'" + issue + "'", view)

    def test_optional_tables_preserve_full_installation(self):
        sql = script("ContextTranslate_full.sql")
        self.assertEqual(len(re.findall(r"CREATE TABLE dbo\.", sql)), 20)
        self.assertNotIn("dbo.ChapterScenes", sql)
        self.assertRegex(sql, r"SceneBreak\s+BIT")
        self.assertRegex(sql, r"SceneState\s+NVARCHAR")
        self.assertEqual(set(re.findall(
            r"IF OBJECT_ID\('dbo\.(\w+)','U'\) IS NULL\s+AND .*?SESSION_CONTEXT", sql)),
            {"CharacterRelationships", "ContextFacts"})
