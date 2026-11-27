"""Language-independent tokenization and token estimation."""

import math
import re
from typing import Dict, List

# scripts written without spaces between words: Thai, Lao, Myanmar, Khmer, kana, Han, Hangul-free CJK ranges
_UNSPACED = (
    "฀-໿က-႟ក-៿぀-ヿㇰ-ㇿ㐀-䶿一-鿿"
    "豈-﫿\U00020000-\U0003134f"
)
_UNSPACED_RUN = re.compile(f"[{_UNSPACED}]+")
# a word is letters/digits plus the combining marks many scripts need (vowel signs, accents)
_WORD = re.compile(r"[^\W_](?:[^\W_]|[̀-֑ͯ-ׇً-ٟऀ-෿])*|_+")


def tokenize(text: str) -> List[str]:
    """
    Case-folded search terms. Text in scripts without spaces is split into overlapping character pairs,
    so it can be matched without a language-specific segmenter.
    """
    terms: List[str] = []
    folded = text.casefold()
    for run in _UNSPACED_RUN.findall(folded):
        terms += [run] if len(run) == 1 else [run[i:i + 2] for i in range(len(run) - 1)]
    terms += _WORD.findall(_UNSPACED_RUN.sub(" ", folded))
    return terms


class HeuristicTokenCounter:
    """
    Estimates model tokens without a tokenizer, erring on the high side: unspaced-script characters count
    one each; other text counts the larger of 1.3 per word and 1 per 4 characters. Pass your model's own
    ``TokenCounter`` for exact budgets.
    """

    def count_text(self, text: str, *, model: str = "") -> int:
        if not text:
            return 0
        unspaced = sum(len(run) for run in _UNSPACED_RUN.findall(text))
        rest = _UNSPACED_RUN.sub(" ", text)
        words = rest.split()
        estimate = max(len(words) * 1.3, sum(map(len, words)) / 4)
        return max(1, unspaced + math.ceil(estimate))

    def count_messages(self, messages: List[Dict[str, str]], *, model: str = "") -> int:
        return sum(4 + self.count_text(m.get("content", ""), model=model) for m in messages)
