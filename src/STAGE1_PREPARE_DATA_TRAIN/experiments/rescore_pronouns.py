"""Review pronouns in a Stage 1 Kaggle result using the original labeled validation pack."""
import argparse
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path
import sys
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "shared"))
import train_utils as tu


def rescore(result_zip, pack):
    with ZipFile(result_zip) as result:
        metadata = json.loads(result.read("metadata.json"))
        rows = [json.loads(line) for line in result.read("translations.jsonl").splitlines()]
    prompt_files = sorted({f"prompts/{row['prompt']}.json" for row in rows})
    sources = ["records.json", "settings.json", "labeled.json", "model_adapter.py", "train_utils.py",
               "prompt_template.py", "pronoun_qa.py", "para_mode.py", *prompt_files]
    files = {name: (pack / name).read_bytes() for name in sources}
    hashes = {name: sha256(data).hexdigest() for name, data in files.items()}
    encoded = json.dumps(hashes, sort_keys=True, separators=(",", ":")).encode()
    if sha256(encoded).hexdigest() != metadata["pack"]:
        raise ValueError("Bộ dữ liệu không khớp lần chạy Kaggle đầy đủ.")

    def key(row):
        return row["split"], row["ch"], row["start"], row["variant"]

    expected = {key(row): row for row in json.loads(files["records.json"])}
    if len(rows) != len(expected) or {key(row) for row in rows} != expected.keys():
        raise ValueError("Thiếu lượt chạy hoặc có bản ghi trùng.")
    if any(row["prompt"] != expected[key(row)]["prompt"] for row in rows):
        raise ValueError("Prompt trong kết quả khác bộ dữ liệu gốc.")

    labeled = tu.index_labeled_paras(json.loads(files["labeled.json"]))
    scores = defaultdict(list)
    for row in rows:
        if row["split"] != "val":
            continue
        record = json.loads(files[f"prompts/{row['prompt']}.json"])
        score = tu.score_output(record, row["output"], labeled_index=labeled)
        del score["output"]
        scores[row["variant"]].append(score)
    return {"pack": metadata["pack"], "summary": {v: tu.summarize(s) for v, s in scores.items()},
            "val": scores}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--result", type=Path, required=True)
    parser.add_argument("--pack", type=Path, required=True, help="Thư mục bộ thử nghiệm đã giải nén")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.out.suffix != ".json":
        parser.error("--out phải là tệp JSON mới")
    review = rescore(args.result, args.pack)
    with args.out.open("x", encoding="utf-8") as file:
        json.dump(review, file, ensure_ascii=False, indent=2)
    for variant, summary in review["summary"].items():
        print(variant, {key: value for key, value in summary.items() if key.startswith("pronoun_")})


if __name__ == "__main__":
    main()
