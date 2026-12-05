"""划线笔记：按文档存放在旁的 sidecar JSON（``<文档>.mdpad.json``）。

标注不写进 Markdown 源文件：锚点在渲染后的 DOM 里定位，重渲染后由前端重放。
这里只负责读写与校验，锚点解析在 ``preview.py`` 的 JS 里。
"""
import json
import os

SIDECAR_SUFFIX = ".mdpad.json"
VERSION = 1
COLORS = ("yellow", "green", "blue")
DEFAULT_COLOR = "yellow"


def sidecar_path(doc_path):
    """标注文件路径：与文档同目录、同名前缀（``笔记.md.mdpad.json``）。"""
    return doc_path + SIDECAR_SUFFIX


def _as_int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def normalize(records):
    """丢掉结构不合法的记录，补齐缺省字段（旧版本/手改文件容错）。"""
    if not isinstance(records, list):
        return []
    out = []
    for raw in records:
        if not isinstance(raw, dict):
            continue
        quote = raw.get("quote")
        if not isinstance(quote, str) or not quote:
            continue
        color = raw.get("color")
        out.append({
            "id": str(raw.get("id") or ""),
            "block_line": _as_int(raw.get("block_line"), 0),
            "offset": max(0, _as_int(raw.get("offset"), 0)),
            "quote": quote,
            "prefix": str(raw.get("prefix") or ""),
            "suffix": str(raw.get("suffix") or ""),
            "color": color if color in COLORS else DEFAULT_COLOR,
            "note": str(raw.get("note") or ""),
            "created": float(raw.get("created") or 0.0),
        })
    return out


def load_sidecar(doc_path):
    """读取文档的标注；文件不存在返回空列表，内容损坏抛 ValueError。"""
    path = sidecar_path(doc_path)
    if not os.path.isfile(path):
        return []
    with open(path, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    if isinstance(data, dict):
        data = data.get("annotations", [])
    return normalize(data)


def save_sidecar(doc_path, records):
    """原子写入标注；没有标注时删掉 sidecar（不留空文件）。

    先写 ``.tmp`` 再 ``os.replace``：写到一半被杀不会留下半截 JSON。
    """
    path = sidecar_path(doc_path)
    records = normalize(records)
    if not records:
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        return
    payload = {
        "version": VERSION,
        "doc": os.path.basename(doc_path),
        "annotations": records,
    }
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    os.replace(tmp_path, path)
