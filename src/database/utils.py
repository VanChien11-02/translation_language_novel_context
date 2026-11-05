"""Hàm tiện ích cho database, CSV, JSON, hash, v.v."""
import csv
import hashlib
import json
import os
import re as regex

# mã hóa SHA256 của một chuỗi
def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def stable_hash(data) -> str:
    # sort key --> sắp xếp các key trong dict để đảm bảo tính ổn định của hash
    json_str = json.dumps(data, ensure_ascii=False, sort_keys=True, default=str)
    return sha256_text(json_str)

def position(ch, para): # trả về số nguyên đại diện cho vị trí (chapter, para) để so sánh thứ tự
    return int(ch) * 100000 + int(para)
    # position(2, 15)  # 200015
    # position(10, 3)  # 1000003


def blank(v):
    if v is None or str(v).strip() == "":
        return True
    return False


def nz(v): # chuẩn hóa giá trị, trả về None nếu rỗng, hoặc chuỗi đã strip
    if blank(v) == True:
        return None
    else:
        return str(v).strip()


def read_csv(path):
    if not os.path.exists(path):
        return []
    
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = []
        for r in csv.DictReader(f):
            new_row = {}
            for k, v in r.items():
                if k is None:
                    k = ""
                if v is None:
                    v = ""

                new_k = k.strip()
                new_v = v.strip()

                new_row[new_k] = new_v  # strip các key và value
        
            rows.append(new_row)

    new_rows = []
    for row in rows:
        if not any(row.values()): # nếu tất cả các value đều rỗng
            continue  # bỏ qua các dòng rỗng
        else:
            new_rows.append(row)

    rows = new_rows

    return rows


def write_csv(path, rows, fields):
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for row in rows:
            # viết các row, nếu thiếu key thì điền giá trị rỗng ""
            w.writerow({k: row.get(k, "") for k in fields})


def parse_names(label):
    str_name = []
    for x in str(label).split(","):
        clean = x.strip()
        if clean: # khác rỗng = true
            str_name.append(clean)
    # return [x.strip() for x in str(label).split(",") if x.strip()]
    return str_name


def word_rx(term, flags=regex.I): # i = ignore case (ko phân biệt hoa thường)
    # regex.escape(term) để tránh lỗi khi term chứa ký tự đặc biệt trong regex +, *, ?, ., ^, $, (, ), [, ], {, }, |, \,...
    # trước và sau term ko đc là số hoặc chữ 
    return regex.compile(r"(?<![A-Za-z0-9])" + regex.escape(term) + r"(?![A-Za-z0-9])", flags)


def split_into_chunks(text: str, max_chars: int = 2400) -> list[str]:
    """Cố giữ nguyên đoạn văn; nếu quá dài mới cắt tại khoảng trắng.
    Đây là chiến lược đơn giản cho MVP, không phải scene-aware segmentation.
    """
    text = text.strip()
    if not text:
        return []
    
    paragraphs = regex.split(r'\n\s*\n', text) # tách các đoạn văn bằng 2 dòng trống
    parts = []
    
    for p in paragraphs:
        p = p.strip()
        if not p:
            continue
        if len(p) <= max_chars:
            parts.append(p)
        else:
            words = p.split() # list = ['word1', 'word2', ...]
            buffer = '' # tạm giữ các từ cho đến khi đạt max_chars
            for word in words:
                if len(word) > max_chars: # hiếm có từ siêu dài, ví dụ URL, cần xử lý thủ công
                    raise ValueError('Có một từ dài hơn max_chars, cần xử lý thủ công.')
                if (len(buffer) > 0) and (len(buffer) + 1 + len(word) > max_chars): # +1 cho khoảng trắng, buffer không rỗng
                    parts.append(buffer)
                    buffer = word
                else: # buffer rỗng hoặc vẫn còn chỗ cho từ mới
                    buffer = (buffer + ' ' + word).strip()
            
            if len(buffer) > 0: # còn từ trong buffer sau khi xử lý tất cả từ
                parts.append(buffer)

    chunks = []
    cur = ''
    for part in parts:
        # new_val = (cur + '\n\n' + part) if cur else part
        if len(cur) > 0:
            new_val = cur + '\n\n' + part
        else:
            new_val = part
        
        if len(new_val) > max_chars and len(cur) > 0:
            chunks.append(cur)
            cur = part
        else:
            cur = new_val

    if len(cur) > 0:
        chunks.append(cur)
    return chunks
