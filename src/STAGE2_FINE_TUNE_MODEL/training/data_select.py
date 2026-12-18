"""Chọn dữ liệu train theo chương + trộn lại một phần dữ liệu cũ (replay) khi train tiếp.

  parse_chapters("31-50")        -> {31, ..., 50}
  parse_chapters("1-3,10,25-27") -> {1,2,3,10,25,26,27}
  select_train(records, chapters, replay_frac, seed)
      new   = bản ghi thuộc `chapters`
      old   = bản ghi còn lại; lấy ngẫu nhiên round(replay_frac * len(old)) bản (cố định theo seed)
"""
import random


def parse_chapters(spec):
    out = set()
    for part in str(spec).replace(" ", "").split(","):
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            a, b = int(a), int(b)
            assert a <= b, f"khoảng chương sai: {part}"
            out.update(range(a, b + 1))
        else:
            out.add(int(part))
    return out


def select_train(records, chapters=None, replay_frac=0.0, seed=13):
    if not chapters:
        return list(records), dict(new=len(records), replay=0, old_pool=0)
    assert 0.0 <= replay_frac <= 1.0, "--replay-frac phải trong [0, 1]"
    new = [r for r in records if r["chapter"] in chapters]
    old = [r for r in records if r["chapter"] not in chapters]
    k = round(replay_frac * len(old))
    replay = random.Random(seed).sample(old, k) if k else []
    chosen = new + replay
    random.Random(seed + 1).shuffle(chosen)
    return chosen, dict(new=len(new), replay=len(replay), old_pool=len(old))
