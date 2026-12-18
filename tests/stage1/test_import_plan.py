from unittest import TestCase
from unittest.mock import Mock, patch
from pipeline import import_plan as db


class ImportPlan(TestCase):
    def setUp(self):
        self.conn = Mock()
        cur = self.conn.cursor.return_value
        cur.execute.return_value = cur
        cur.fetchone.return_value = ("ContextTranslate", "local")
        self.enterContext(patch.object(db.stage1, "connect", return_value=self.conn))
        self.enterContext(patch.object(db.stage1, "check_schema", return_value=[]))
        self.enterContext(patch.object(db.ingest, "get_book_id", return_value=1))
        self.enterContext(patch.object(db.ingest, "existing_state", side_effect=lambda c,b,n: (4,4) if n == 1 else (0,0)))
        self.insert = self.enterContext(patch.object(db.ingest, "ingest", return_value=[(2,"insert",1,"")]))
        self.hash = self.enterContext(patch.object(db, "fingerprint", return_value=({}, "hash")))
        self.result = dict(command="ingest", source_hash="hash", metrics={}, issues=[], steps=[], applied=False)
        self.cfg = dict(include_reviewed=False, replay_db="ContextTranslate_Replay")

    def execute(self, apply, previous=None):
        db.execute(self.cfg, self.result, [], {1: [], 2: [{}]}, apply, previous)

    def test_preview_and_apply_preserve_existing(self):
        self.execute(False)
        self.insert.assert_not_called()
        self.conn.commit.assert_not_called()
        self.execute(True, self.result["db_plan"])
        self.assertEqual(self.insert.call_args.args[2], {2: [{}]})
        self.conn.commit.assert_called_once()

    def test_stale_plan_never_writes(self):
        with self.assertRaisesRegex(ValueError, "thay đổi"):
            self.execute(True, {"database": "other"})
        self.insert.assert_not_called()

    def test_seed_changed_before_commit_rolls_back(self):
        self.hash.return_value = ({}, "changed")
        with self.assertRaisesRegex(ValueError, "seed"):
            self.execute(True)
        self.conn.rollback.assert_called_once()
        self.conn.commit.assert_not_called()

    def test_main_database_never_accepts_replay(self):
        self.result["command"] = "replay"
        with self.assertRaisesRegex(ValueError, "DB riêng"):
            self.execute(True)
        self.insert.assert_not_called()
        self.conn.commit.assert_not_called()
