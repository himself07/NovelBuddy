"""Text processing: chapter/scene splitting, tokenisation, embeddings."""

from __future__ import annotations

import hashlib
import math
import re
import unicodedata

try:  # jieba is optional: FTS still works with character bigrams
    import jieba

    jieba.setLogLevel(20)
    _HAS_JIEBA = True
except Exception:  # pragma: no cover - optional dependency
    _HAS_JIEBA = False


CHAPTER_RE = re.compile(
    r"^[ \t　]*((?:第[零〇一二三四五六七八九十百千万两0-9]{1,8}[章回节卷])"
    r"[ \t　]*[^\n]{0,50}|(?:Chapter|CHAPTER)[ \t]+\d+[^\n]{0,50})[ \t]*$",
    re.MULTILINE,
)

SENTENCE_RE = re.compile(r"[^。！？!?…\n]*[。！？!?…]+|[^。！？!?…\n]+$")

STOPWORDS = {
    "的", "了", "是", "在", "我", "你", "他", "她", "它", "这", "那", "就",
    "都", "也", "和", "与", "而", "但", "却", "着", "过", "把", "被", "让",
    "给", "对", "从", "到", "中", "上", "下", "个", "一", "不", "很", "又",
    "还", "说", "道", "有", "没", "没有", "一个", "什么", "自己", "他们",
    "我们", "你们", "这个", "那个", "如果", "因为", "所以", "然后", "已经",
    "可以", "只是", "还是", "这样", "那样", "知道", "看着", "起来", "出来",
    "一声", "一片", "心中", "顿时", "仿佛", "似乎", "这个", "时候",
}

CJK = r"一-鿿"


def word_count(text: str) -> int:
    """Chinese web-novel convention: every CJK character is one 字."""
    if not text:
        return 0
    cjk = len(re.findall(f"[{CJK}]", text))
    latin = len(re.findall(r"[A-Za-z0-9]+", text))
    return cjk + latin


def normalize_text(text: str) -> str:
    text = unicodedata.normalize("NFC", text or "")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace(" ", " ")
    return text.strip("\n")


def indent_paragraphs(text: str) -> str:
    """Add the standard two full-width spaces to every paragraph."""
    out = []
    for line in text.split("\n"):
        stripped = line.strip(" 　\t")
        if not stripped:
            out.append("")
        elif stripped.startswith("　　"):
            out.append(stripped)
        else:
            out.append("　　" + stripped)
    return "\n".join(out)


def split_chapters(text: str) -> list[dict[str, str]]:
    text = normalize_text(text)
    matches = list(CHAPTER_RE.finditer(text))
    if len(matches) < 2:
        return _split_by_length(text)

    chapters: list[dict[str, str]] = []
    for i, m in enumerate(matches):
        start = m.start()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        title = m.group(1).strip()
        body = text[m.end():end].strip("\n")
        if body:
            chapters.append({"title": title, "content": body})
    if not chapters:
        return _split_by_length(text)
    return chapters


def _split_by_length(text: str, target: int = 3600) -> list[dict[str, str]]:
    text = normalize_text(text)
    if not text:
        return []
    paragraphs = [p for p in re.split(r"\n\s*\n", text) if p.strip()]
    if not paragraphs:
        paragraphs = [text]
    chunks: list[str] = []
    buf: list[str] = []
    size = 0
    for p in paragraphs:
        buf.append(p)
        size += len(p)
        if size >= target:
            chunks.append("\n\n".join(buf))
            buf, size = [], 0
    if buf:
        chunks.append("\n\n".join(buf))
    if len(chunks) == 1 and len(text) > 6000:
        chunks = [text[i:i + target] for i in range(0, len(text), target)]
    return [
        {"title": f"第{i + 1}节", "content": c.strip()}
        for i, c in enumerate(chunks)
    ]


def split_scenes(chapter_text: str, min_chars: int = 260, max_chars: int = 1500) -> list[str]:
    """Group paragraphs into scene-sized units suitable for one 爽点 check."""
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", chapter_text) if p.strip()]
    if not paragraphs:
        return []
    scenes: list[str] = []
    buf: list[str] = []
    size = 0
    for p in paragraphs:
        # A single huge paragraph gets hard-split at sentence boundaries.
        if len(p) > max_chars:
            if buf:
                scenes.append("\n\n".join(buf))
                buf, size = [], 0
            scenes.extend(_hard_split(p, max_chars))
            continue
        buf.append(p)
        size += len(p)
        if size >= min_chars:
            scenes.append("\n\n".join(buf))
            buf, size = [], 0
    if buf:
        if scenes and size < min_chars // 2:
            scenes[-1] = scenes[-1] + "\n\n" + "\n\n".join(buf)
        else:
            scenes.append("\n\n".join(buf))
    return scenes


def _hard_split(text: str, max_chars: int) -> list[str]:
    sentences = split_sentences(text)
    out, buf, size = [], [], 0
    for s in sentences:
        buf.append(s)
        size += len(s)
        if size >= max_chars:
            out.append("".join(buf))
            buf, size = [], 0
    if buf:
        out.append("".join(buf))
    return [s for s in out if s.strip()]


def split_sentences(text: str) -> list[str]:
    parts = [m.group(0) for m in SENTENCE_RE.finditer(text or "")]
    return [p for p in parts if p.strip()]


# --------------------------------------------------------------------------
# Tokenisation for SQLite FTS5
# --------------------------------------------------------------------------

def tokenize(text: str) -> list[str]:
    text = (text or "").lower()
    if _HAS_JIEBA:
        raw = jieba.lcut_for_search(text)
    else:
        raw = []
        buf = []
        for ch in text:
            if re.match(f"[{CJK}]", ch):
                buf.append(ch)
            else:
                if buf:
                    raw.append("".join(buf))
                    raw = raw  # keep list
                    pass
                buf = []
        if buf:
            raw.append("".join(buf))
        # character bigrams keep recall acceptable without jieba
        raw += [text[i:i + 2] for i in range(len(text) - 1)]
    tokens: list[str] = []
    for tok in raw:
        tok = tok.strip()
        if not tok or tok in STOPWORDS:
            continue
        if re.fullmatch(r"[\W_]+", tok):
            continue
        if len(tok) == 1 and not re.match(f"[{CJK}]", tok):
            continue
        tokens.append(tok)
    # Preserve order but drop duplicates for index compactness.
    seen: set[str] = set()
    unique = []
    for t in tokens:
        if t not in seen:
            seen.add(t)
            unique.append(t)
    return unique


def fts_text(text: str) -> str:
    return " ".join(tokenize(text))


def fts_query(text: str) -> str:
    tokens = tokenize(text)
    if not tokens:
        return ""
    # OR for recall; BM25 still ranks docs containing more terms higher.
    escaped = [t.replace('"', '') for t in tokens]
    return " OR ".join(f'"{t}"' for t in escaped if t)


# --------------------------------------------------------------------------
# Embeddings (local hashing fallback)
# --------------------------------------------------------------------------

EMBED_DIM = 384


def local_embedding(text: str, dim: int = EMBED_DIM) -> list[float]:
    """Signed hashing embedding over char unigrams/bigrams/words.

    Not a semantic model, but deterministic, dependency-free and good enough
    to make the third recall tier useful offline.
    """
    text = (text or "").strip()
    vec = [0.0] * dim
    if not text:
        return vec

    def add(gram: str, weight: float) -> None:
        digest = hashlib.md5(gram.encode("utf-8")).digest()
        idx = int.from_bytes(digest[:4], "little") % dim
        sign = 1.0 if digest[4] % 2 else -1.0
        vec[idx] += sign * weight

    for i in range(len(text) - 1):
        gram = text[i:i + 2]
        if re.match(f"[{CJK}]", gram[0]) or re.match(f"[{CJK}]", gram[1]):
            add(gram, 1.0)
    for ch in text:
        if re.match(f"[{CJK}]", ch):
            add(ch, 0.3)
    for tok in tokenize(text):
        add(tok, 1.4)

    norm = math.sqrt(sum(v * v for v in vec))
    if norm == 0:
        return vec
    return [v / norm for v in vec]


def cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    return sum(x * y for x, y in zip(a, b))


def pack_vector(vec: list[float]) -> bytes:
    import array

    return array.array("f", vec).tobytes()


def unpack_vector(blob: bytes) -> list[float]:
    import array

    arr = array.array("f")
    arr.frombytes(blob)
    return list(arr)


# --------------------------------------------------------------------------
# Lightweight entity / quote helpers
# --------------------------------------------------------------------------

ENTITY_RE = re.compile(
    f"([{CJK}]{{2,4}}(?:门|宗|城|家|族|阁|殿|山|府|派|会|盟|帮|堂|院|楼|宫))"
)


def extract_entities(text: str, limit: int = 3) -> list[str]:
    counts: dict[str, int] = {}
    for m in ENTITY_RE.finditer(text or ""):
        name = m.group(1)
        if name in {"整个", "这座", "那座"}:
            continue
        counts[name] = counts.get(name, 0) + 1
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], -len(kv[0])))
    return [name for name, _ in ranked[:limit]]


def truncate(text: str, limit: int) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip("，、。；： ") + "…"
