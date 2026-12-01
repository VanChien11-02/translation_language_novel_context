"""Đẩy / kéo checkpoint và adapter lên repo Hugging Face riêng tư (để tiếp tục train ở nền tảng khác khi phiên bị ngắt).

`api` là huggingface_hub.HfApi (hoặc đối tượng giả khi test); `snapshot_download` là hàm cùng tên của huggingface_hub.
Cấu trúc trên repo:  <subdir>/checkpoint-<step>/...  (checkpoint đầy đủ gồm optimizer để tiếp tục train)
                     <subdir>/resume_meta.json       (dấu vân tay cấu hình + dữ liệu)
                     <subdir>/adapter/...            (adapter cuối cùng)
Chỉ giữ `keep_last` checkpoint mới nhất trên repo để khỏi tốn dung lượng.
"""
import os
import re

META_NAME = "resume_meta.json"


class HubSync:
    def __init__(self, api, repo_id, subdir, snapshot_download=None, private=True, keep_last=1):
        self.api, self.repo_id, self.subdir = api, repo_id, subdir.strip("/")
        self.snapshot_download, self.private, self.keep_last = snapshot_download, private, keep_last

    def ensure_repo(self):
        self.api.create_repo(self.repo_id, private=self.private, exist_ok=True)

    def remote_steps(self):
        pat = re.compile(rf"^{re.escape(self.subdir)}/checkpoint-(\d+)/")
        return sorted({int(m.group(1)) for f in self.api.list_repo_files(self.repo_id) if (m := pat.match(f))})

    def push_checkpoint(self, local_ckpt_dir, step, meta_dir=None):
        self.api.upload_folder(repo_id=self.repo_id, folder_path=local_ckpt_dir,
                               path_in_repo=f"{self.subdir}/checkpoint-{step}", commit_message=f"{self.subdir} checkpoint-{step}")
        if meta_dir and os.path.isfile(os.path.join(meta_dir, META_NAME)):
            self.api.upload_file(path_or_fileobj=os.path.join(meta_dir, META_NAME), path_in_repo=f"{self.subdir}/{META_NAME}",
                                 repo_id=self.repo_id, commit_message=f"{self.subdir} resume meta")
        steps = self.remote_steps()
        for old in steps[:-self.keep_last] if self.keep_last else []:
            self.api.delete_folder(path_in_repo=f"{self.subdir}/checkpoint-{old}", repo_id=self.repo_id,
                                   commit_message=f"xóa checkpoint-{old} cũ")

    def pull_latest(self, dest):
        """Tải checkpoint mới nhất + meta. Trả về (đường dẫn checkpoint, đường dẫn meta) hoặc None nếu chưa có."""
        steps = self.remote_steps()
        if not steps:
            return None
        s = steps[-1]
        self.snapshot_download(repo_id=self.repo_id, allow_patterns=[f"{self.subdir}/checkpoint-{s}/*", f"{self.subdir}/{META_NAME}"],
                               local_dir=dest)
        return os.path.join(dest, self.subdir, f"checkpoint-{s}"), os.path.join(dest, self.subdir, META_NAME)

    def push_file(self, path, name=None):
        if os.path.isfile(path):
            self.api.upload_file(path_or_fileobj=path, path_in_repo=f"{self.subdir}/{name or os.path.basename(path)}",
                                 repo_id=self.repo_id, commit_message=f"{self.subdir} {name or os.path.basename(path)}")

    def push_final(self, adapter_dir, results_path=None):
        self.api.upload_folder(repo_id=self.repo_id, folder_path=adapter_dir, path_in_repo=f"{self.subdir}/adapter",
                               commit_message=f"{self.subdir} adapter")
        if results_path and os.path.isfile(results_path):
            self.api.upload_file(path_or_fileobj=results_path, path_in_repo=f"{self.subdir}/results.json",
                                 repo_id=self.repo_id, commit_message=f"{self.subdir} results")


def make_push_callback(sync, base):
    """Callback cho Trainer: mỗi lần lưu checkpoint thì đẩy lên Hub. Lỗi mạng chỉ cảnh báo, không làm hỏng lần train."""
    class PushOnSave(base):
        def on_save(self, args, state, control, **kwargs):
            path = os.path.join(args.output_dir, f"checkpoint-{state.global_step}")
            try:
                if os.path.isdir(path):
                    sync.push_checkpoint(path, state.global_step, meta_dir=args.output_dir)
                    print(f"[hub] đã đẩy checkpoint-{state.global_step} lên {sync.repo_id}/{sync.subdir}")
            except Exception as e:                     # noqa: BLE001 - không để mất lần train vì lỗi mạng
                print(f"[hub] CẢNH BÁO: không đẩy được checkpoint-{state.global_step}: {e}. Bản local vẫn còn.")
            return control
    return PushOnSave()
