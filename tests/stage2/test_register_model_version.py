import json
import os
import tempfile
import unittest

from src.STAGE2_FINE_TUNE_MODEL.integration import register_model_version as M

RESULTS = dict(model="qwen3-4b", hf_name="unsloth/Qwen3-4B-bnb-4bit", family="qwen3", template_version="v2", n_train=900,
               optimizer_steps=113, train_loss=0.61, train_seconds=4000, tokens={"max": 2621}, bundle_sha256={"train.jsonl": "ab"},
               args=dict(rank=16, lr=1e-4, epochs=1.0, batch=1, grad_accum=8, max_seq=4096, seed=13, packing=False,
                         styles="labeled,unlabeled", train_chapters="31-50", replay_frac=0.25, init_adapter="/a", temperature=0.3,
                         top_p=0.9, top_k=0, rep_penalty=1.05, no_repeat_ngram=0, greedy=False, sample_seed=1),
               eval={"unlabeled": {"para_ok_rate": 1.0}}, libs={"unsloth": "x"}, finished="2026-11-19T00:00:00Z")
SAMPLE = dict(set="unlabeled", chapter=10, para_start=1, flags=[], mean_sim=0.7, pron_bad=[{"id": "P1"}, {"id": "P2"}],
              gold_pron_bad=["P1"], output="[P1] a\n[P2] b", gold="[P1] a\n[P2] b")


class Row(unittest.TestCase):
    def test_columns_and_json(self):
        row = M.build_row(RESULTS, "hf://u/r/qwen/adapter", "deadbeef", [SAMPLE], activate=False, note="thử")
        self.assertEqual((row["BaseModel"], row["TemplateVersion"], row["IsActive"]), ("unsloth/Qwen3-4B-bnb-4bit", "v2", 0))
        hp, ev = json.loads(row["Hyperparams"]), json.loads(row["EvalResult"])
        self.assertEqual((hp["r"], hp["lr"], hp["train_chapters"], hp["adapter_sha256"], hp["note"]), (16, 1e-4, "31-50", "deadbeef", "thử"))
        self.assertEqual(ev["summary"]["unlabeled"]["para_ok_rate"], 1.0)
        self.assertEqual(ev["quality"]["unlabeled"]["pron_violations_net"], 1)      # P1 bị trừ vì gold cũng bị báo
        self.assertEqual(ev["quality"]["unlabeled"]["chapters"], [10])

    def test_limits_enforced(self):
        with self.assertRaises(ValueError):
            M.build_row(RESULTS, "x" * 401)
        with self.assertRaises(ValueError):
            M.build_row(dict(RESULTS, template_version=""), "p")

    def test_statements_without_and_with_activate(self):
        st = M.statements(M.build_row(RESULTS, "p"))
        self.assertEqual([s.split()[0] for s, _ in st], ["INSERT", "SELECT"])
        self.assertEqual(st[0][1][-1], 0)
        st = M.statements(M.build_row(RESULTS, "p", activate=True))
        self.assertEqual([s.split()[0] for s, _ in st], ["UPDATE", "INSERT", "SELECT"])
        self.assertEqual(st[1][1][-1], 1)
        self.assertEqual(st[0][0].count("?"), 0)

    def test_insert_is_parameterized(self):
        sql, params = M.statements(M.build_row(RESULTS, "p'; DROP TABLE x;--"))[0]
        self.assertEqual(sql.count("?"), len(params))
        self.assertNotIn("DROP", sql)


class Cli(unittest.TestCase):
    def make_run(self):
        d = tempfile.mkdtemp()
        json.dump(RESULTS, open(os.path.join(d, "results.json"), "w"))
        open(os.path.join(d, "samples.jsonl"), "w").write(json.dumps(SAMPLE) + "\n")
        return d

    def test_dry_run_does_not_touch_db(self):
        d = self.make_run()
        self.assertEqual(M.main(["--run-dir", d, "--adapter-path", "hf://u/r/a"]), 0)

    def test_expect_template_mismatch_exits(self):
        with self.assertRaises(SystemExit):
            M.main(["--run-dir", self.make_run(), "--adapter-path", "p", "--expect-template", "v1"])

    def test_activate_requires_yes_when_executing(self):
        os.environ["CT_DB_CONN"] = "x"
        with self.assertRaises(SystemExit) as cm:
            M.main(["--run-dir", self.make_run(), "--adapter-path", "p", "--activate", "--execute"])
        self.assertIn("--yes", str(cm.exception))

    def test_sha256(self):
        d = tempfile.mkdtemp()
        open(os.path.join(d, "adapter_model.safetensors"), "wb").write(b"abc")
        self.assertEqual(M.sha256_file(os.path.join(d, "adapter_model.safetensors")),
                         "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")


if __name__ == "__main__":
    unittest.main()
