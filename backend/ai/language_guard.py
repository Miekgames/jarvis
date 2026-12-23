"""The reply stays in the owner's language (3.0).

The owner, 2026-12-23, a reply from the local model: "Do you have any特别想知道关于未来科技的问题？不妨告诉我，我们可以探讨一下。"
-- it slid into Chinese part-way through a sentence (Qwen models do this now and then). Now the prompt says to
answer in the owner's language, and a reply that slips anyway is asked for once more; if the second one slips
too, the foreign part is taken out.

It only steps in when the owner didn't write in that script and didn't ask about a language ("translate …",
"how do you say … in Japanese", "what does 你好 mean").
"""
from __future__ import annotations

import re

LANGUAGE = ("- Answer in the language the user wrote in (English unless they wrote in another one). Never switch "
            "language part-way through, not even for a word, unless they ask for a translation.")

RETRY = ("Your last reply slipped into another language part-way through. Write the whole reply again in the "
         "language of my message (English unless I wrote in another one), with the same meaning. Don't mention "
         "the slip.")

SLIPPED = "Sorry, my answer came out in the wrong language. Ask me again?"

# Chinese, Japanese and Korean letters: what a model slides into. Their own punctuation goes with them.
_LETTERS = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uac00-\ud7af]")
_SENTENCES = re.compile(r"[^.!?\u3002\uff01\uff1f\n]*(?:[.!?\u3002\uff01\uff1f]+|\n|$)")
_CODE = re.compile(r"```.*?```|`[^`]*`", re.S)
_ASKED = re.compile(
    r"translat|chinese|mandarin|cantonese|japanese|korean|kanji|hanzi|hangul|hiragana|katakana|pinyin|"
    r"another language|other language|different language|how do (?:you|i) (?:say|write)|what does .{1,60} mean",
    re.I)


def drifted(reply: str, asked: str) -> bool:
    """Did the reply slip into Chinese, Japanese or Korean when the owner wrote in neither and asked for neither?"""
    said = _CODE.sub(" ", reply or "")
    if len(_LETTERS.findall(said)) < 2:
        return False
    return not (_LETTERS.search(asked or "") or _ASKED.search(asked or ""))


def scrub(reply: str) -> str:
    """The reply without the sentences that slipped (a sentence cut off half-way says nothing); "" when too little
    is left to make sense."""
    pieces = []
    for sentence in _SENTENCES.findall(reply or ""):
        ends_line = sentence.endswith("\n")
        if sentence.strip() and not _LETTERS.search(sentence):
            pieces.append(sentence.strip() + ("\n" if ends_line else " "))
        elif ends_line:
            pieces.append("\n")
    kept = re.sub(r"[ \t]+\n", "\n", "".join(pieces))
    kept = re.sub(r"\n{3,}", "\n\n", kept).strip()
    return kept if len(re.findall(r"[A-Za-z]{2,}", kept)) >= 3 else ""
