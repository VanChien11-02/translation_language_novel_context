import os
import sys
import unittest
from argparse import Namespace
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from src.STAGE2_FINE_TUNE_MODEL.training import trainer


class TrainModelTests(unittest.TestCase):
    def test_new_adapter_uses_the_loader_selected_for_each_preset(self):
        args = Namespace(
            init_adapter=None, max_seq=64, require_full_bundle=False, rank=8, seed=13,
            push_to_hub=None, resume=None, save_steps=0, save_total_limit=2,
            batch=1, grad_accum=8, epochs=1, max_steps=8, lr=2e-4, packing=False,
        )
        for model_key, expected_options in (
            ("gemma-4-e4b", {"finetune_vision_layers": False, "finetune_language_layers": True}),
            ("qwen3-4b", {"use_gradient_checkpointing": "unsloth"}),
        ):
            with self.subTest(model=model_key), TemporaryDirectory() as out:
                preset = trainer.MA.PRESETS[model_key]
                base_model, model = Mock(), Mock()
                tok = Mock(return_value={"input_ids": [[1, 2]]})
                loader = Mock()
                loader.from_pretrained.return_value = base_model, tok
                loader.get_peft_model.return_value = model
                sft = Mock()
                sft.train_dataset = MagicMock()
                sft.train_dataset.__len__.return_value = 1
                sft.train.return_value = SimpleNamespace(training_loss=0.1, global_step=8)
                modules = {
                    "torch": SimpleNamespace(cuda=Mock(max_memory_allocated=lambda: 0)),
                    "datasets": SimpleNamespace(Dataset=Mock()),
                    "trl": SimpleNamespace(SFTConfig=Mock(), SFTTrainer=Mock(return_value=sft)),
                    "unsloth.chat_templates": SimpleNamespace(
                        train_on_responses_only=Mock(return_value=sft)),
                }
                utils = Mock()
                utils.build_texts.return_value = ["Sample"]
                cfg = trainer.MA.FAMILIES[preset["family"]]
                with patch.dict(sys.modules, modules), patch.object(trainer.MA, "install"), \
                        patch.object(trainer.MA, "text_tokenizer", return_value=tok), \
                        patch.object(trainer, "token_lengths", return_value=[2]):
                    result, _, metrics, _ = trainer.train_model(
                        args, preset["name"], preset, loader, Mock(), utils, cfg, out,
                        model_key, [{"style": "unlabeled"}],
                    )
                self.assertIs(result, model)
                self.assertEqual(loader.get_peft_model.call_args.args, (base_model,))
                options = loader.get_peft_model.call_args.kwargs
                self.assertEqual(options["r"], args.rank)
                for key, value in expected_options.items():
                    self.assertEqual(options[key], value)
                sft.train.assert_called_once_with(resume_from_checkpoint=None)
                self.assertEqual(metrics["optimizer_steps"], 8)
                model.save_pretrained.assert_called_once_with(os.path.join(out, "adapter"))
