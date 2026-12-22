"""Search the company policies with BM25.

The policies are a few short Markdown files, so word matching with Arabic
normalisation finds the right section without an embedding model to download.
"""
import math
import re
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

POLICY_DIR = Path(__file__).resolve().parents[2] / "data" / "policies"
STOP = set("في من على الى إلى عن مع او أو و ثم هل كم كيف متى وين ايش ايه ما لا لو اذا إذا ان أن هذا هذه ذلك تلك هو هي انا أنا انت أنت كان يكون عند بعد قبل كل اي أي the a an is of to and or in my for".split())


def normalize(text: str) -> str:
    text = re.sub(r"[\u064B-\u0652\u0640]", "", text)          # harakat and tatweel
    text = re.sub(r"[إأآا]", "ا", text)
    return text.replace("ى", "ي").replace("ة", "ه").replace("ؤ", "و").replace("ئ", "ي").lower()


def tokens(text: str) -> list[str]:
    out = []
    for w in re.findall(r"[\w]+", normalize(text)):
        if w in STOP:
            continue
        for prefix in ("وال", "بال", "كال", "فال", "لل", "ال"):
            if w.startswith(prefix) and len(w) - len(prefix) >= 3:
                w = w[len(prefix):]
                break
        if len(w) > 4 and w.endswith(("ات", "ين", "ون")):
            w = w[:-2]
        if w:
            out.append(w)
    return out


@dataclass
class Section:
    source: str
    title: str
    text: str


def load_sections(folder: Path = POLICY_DIR) -> list[Section]:
    sections = []
    for path in sorted(folder.glob("*.md")):
        doc_title, current, lines = "", "", []
        for line in path.read_text(encoding="utf-8").splitlines() + ["## "]:
            if line.startswith("# "):
                doc_title = line[2:].strip()
            elif line.startswith("## "):
                if current and lines:
                    sections.append(Section(path.stem, f"{doc_title}: {current}", " ".join(lines).strip()))
                current, lines = line[3:].strip(), []
            elif line.strip():
                lines.append(line.strip())
    return sections


class Index:
    def __init__(self, sections: list[Section], k1=1.5, b=0.75):
        self.sections = sections
        self.docs = [tokens(s.title + " " + s.text) for s in sections]
        self.avg = sum(map(len, self.docs)) / max(len(self.docs), 1)
        df = Counter(t for d in self.docs for t in set(d))
        n = len(self.docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}
        self.k1, self.b = k1, b

    def search(self, query: str, k: int = 3) -> list[tuple[float, Section]]:
        q = tokens(query)
        scored = []
        for doc, section in zip(self.docs, self.sections):
            tf = Counter(doc)
            score = sum(self.idf.get(t, 0) * tf[t] * (self.k1 + 1) /
                        (tf[t] + self.k1 * (1 - self.b + self.b * len(doc) / self.avg)) for t in q if t in tf)
            if score > 0:
                scored.append((score, section))
        return sorted(scored, key=lambda x: -x[0])[:k]


@lru_cache(maxsize=1)
def index() -> Index:
    return Index(load_sections())


def search(query: str, k: int = 3) -> list[dict]:
    return [{"title": s.title, "text": s.text} for _, s in index().search(query, k)]
