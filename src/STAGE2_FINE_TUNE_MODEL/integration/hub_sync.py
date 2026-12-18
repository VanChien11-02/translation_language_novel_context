"""Đẩy / kéo checkpoint và adapter lên repo Hugging Face riêng tư (để tiếp tục train ở nền tảng khác khi phiên bị ngắt).

`api` là huggingface_hub.HfApi (hoặc đối tượng giả khi test); `snapshot_download` là hàm cùng tên của huggingface_hub.
Cấu trúc trên repo:  <subdir>/checkpoint-<step>/...  (optimizer, trạng thái trainer và resume_meta.json)
                     <subdir>/adapter/...            (adapter cuối cùng)
Giữ `keep_last` checkpoint mới nhất trong cây file hiện tại của repo.
"""
import os
import re
import shutil

META_NAME = "resume_meta.json"


class HubSync:
    def __init__(self, api, repo_id, subdir, snapshot_download=None, private=True, keep_last=1):
        self.api, self.repo_id, self.subdir = api, repo_id, subdir.strip("/")
        self.snapshot_download, self.private, self.keep_last = snapshot_download, private, keep_last

    def ensure_repo(self):
        self.api.create_repo(self.repo_id, private=self.private, exist_ok=True)
        if self.private and not self.api.repo_info(self.repo_id).private:
            raise ValueError("Checkpoint yêu cầu repo Hugging Face riêng tư.")

    def _checkpoint_metadata(self):
        files = set(self.api.list_repo_files(self.repo_id))
        pattern = re.compile(rf"^{re.escape(self.subdir)}/checkpoint-(\d+)/trainer_state\.json$")
        legacy_meta = f"{self.subdir}/{META_NAME}"
        metadata = {}
        for path in files:
            match = pattern.fullmatch(path)
            if match:
                local_meta = f"{path.rsplit('/', 1)[0]}/{META_NAME}"
                if local_meta in files or legacy_meta in files:
                    metadata[int(match[1])] = local_meta if local_meta in files else legacy_meta
        return metadata

    def remote_steps(self):
        return sorted(self._checkpoint_metadata())

    def push_checkpoint(self, local_ckpt_dir, step, meta_dir=None):
        if meta_dir:
            shutil.copyfile(os.path.join(meta_dir, META_NAME), os.path.join(local_ckpt_dir, META_NAME))
        self.api.upload_folder(repo_id=self.repo_id, folder_path=local_ckpt_dir,
                               path_in_repo=f"{self.subdir}/checkpoint-{step}", commit_message=f"{self.subdir} checkpoint-{step}")
        steps = self.remote_steps()
        for old in steps[:-self.keep_last] if self.keep_last else []:
            self.api.delete_folder(path_in_repo=f"{self.subdir}/checkpoint-{old}", repo_id=self.repo_id,
                                   commit_message=f"xóa checkpoint-{old} cũ")

    def pull_latest(self, dest):
        """Tải checkpoint mới nhất + meta. Trả về (đường dẫn checkpoint, đường dẫn meta) hoặc None nếu chưa có."""
        metadata = self._checkpoint_metadata()
        if not metadata:
            return None
        step = max(metadata)
        checkpoint = f"{self.subdir}/checkpoint-{step}"
        self.snapshot_download(repo_id=self.repo_id, allow_patterns=[f"{checkpoint}/*", metadata[step]],
                               local_dir=dest)
        return os.path.join(dest, checkpoint), os.path.join(dest, metadata[step])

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
            if not getattr(state, "is_world_process_zero", True):
                return control
            path = os.path.join(args.output_dir, f"checkpoint-{state.global_step}")
            try:
                if os.path.isdir(path):
                    sync.push_checkpoint(path, state.global_step, meta_dir=args.output_dir)
                    print(f"[hub] đã đẩy checkpoint-{state.global_step} lên {sync.repo_id}/{sync.subdir}")
            except Exception as e:                     # noqa: BLE001 - không để mất lần train vì lỗi mạng
                print(f"[hub] CẢNH BÁO: không đẩy được checkpoint-{state.global_step}: {e}. Bản local vẫn còn.")
            return control
    return PushOnSave()
