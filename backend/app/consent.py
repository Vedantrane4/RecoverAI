"""Deterministic consent validation for a pending read-back.

A business write needs an explicit approval of the read-back the customer just saw. A keyword inside
a longer sentence is never enough: "Are you sure?", "Don't confirm", "Yes but wait" and "Yes but only
after 9pm" all contain an approval word and must not authorise anything.

Approval is an allow-list judgement: every token of the reply must be an approval word or a
politeness/filler word, at least one must be an approval word, and nothing may signal a question,
a wait, uncertainty, a condition or a negation. Anything else withholds consent. The same check runs
on the original customer text whatever any model suggested, so a model can never authorise a write.

Verdicts: approve, deny, question, hold, uncertain, conditional, correction, opt_out, unclear.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from app.nlu import STOP, normalise

_MARK = r"[\u0900-\u097F\u0B80-\u0BFF]"
# Tokens keep Devanagari/Tamil combining marks together (\w would split them).
_TOKEN = re.compile(r"[^\s,.!?।;:\"“”()\[\]\-–—…/]+")

APPROVE_WORDS = {
    # English
    "yes", "yeah", "yea", "yep", "yup", "ya", "ok", "okay", "okk", "k", "kk", "sure", "correct", "right",
    "confirm", "confirmed", "fine", "perfect", "great", "good", "done", "absolutely", "definitely", "proceed",
    "agreed", "agree", "approve", "approved",
    # Hinglish
    "haan", "han", "haa", "ha", "haanji", "hanji", "ji", "sahi", "theek", "thik", "thick", "bilkul", "accha", "acha",
    "achha", "chalega", "pakka", "ekdum",
    # Hindi
    "हाँ", "हां", "हा", "जी", "ठीक", "सही", "बिल्कुल", "बिलकुल", "अच्छा", "चलेगा", "पक्का", "एकदम", "ओके",
    # Tamil
    "ஆம்", "ஆமாம்", "ஆமா", "சரி", "ஓகே", "சரியானது", "சரிதான்", "உறுதி",
}
FILLER_WORDS = {
    # English politeness and "do it" verbs that only repeat the read-back
    "please", "pls", "plz", "thanks", "thank", "thankyou", "ty", "you", "it", "that", "that's", "thats", "this",
    "is", "its", "it's", "sounds", "looks", "all", "very", "much", "so", "go", "ahead", "do", "book", "update",
    "send", "return", "switch", "the", "a", "sir", "madam", "maam", "ma'am", "dear", "then", "and",
    "yes", "me", "for", "with", "works", "work", "good", "great", "now", "kindly", "one", "same",
    # Hinglish
    "hai", "he", "ho", "kar", "karo", "kardo", "kariye", "karein", "kijiye", "kijie", "dijiye", "dijie", "de",
    "dena", "bhej", "bhejo", "bhejiye", "bhai", "bhaiya", "didi", "aap", "yahi", "wahi",
    "shukriya", "dhanyavad", "dhanyawad", "chalo", "toh", "to", "hain", "jaldi",
    # Hindi
    "है", "हैं", "कर", "करो", "करें", "कीजिए", "कीजिये", "दो", "दीजिए", "दीजिये", "दें", "भेजो", "भेज", "भेजिए",
    "धन्यवाद", "शुक्रिया", "यही", "वही", "जल्दी", "तो", "भाई", "भैया",
    # Tamil
    "நன்றி", "பண்ணுங்க", "பண்ணுங்கள்", "செய்யுங்கள்", "செய்யுங்க", "அனுப்புங்கள்", "அனுப்புங்க", "அப்படியே",
    "தயவுசெய்து", "அது", "இது", "சார்", "மேடம்", "ஓகே",
}
NEGATION_WORDS = {
    "no", "not", "nope", "nah", "never", "don't", "dont", "doesn't", "doesnt", "didn't", "won't", "wont",
    "can't", "cant", "cannot", "shouldn't", "isn't", "nahi", "nahin", "nai", "na", "mat", "cancel",
    "नहीं", "ना", "न", "मत", "இல்லை", "வேண்டாம்", "வேணாம்", "மாட்டேன்", "முடியாது", "இல்ல",
}
QUESTION_STARTERS = {
    "are", "is", "do", "does", "did", "can", "could", "will", "would", "should", "shall", "what", "why", "how",
    "when", "where", "which", "who", "kya", "kyun", "kyon", "kaise", "kab", "kahan", "kaun", "क्या", "क्यों",
    "कैसे", "कब", "कहाँ", "कौन", "ஏன்", "என்ன", "எப்படி", "எப்போது", "எங்கே", "யார்",
}
# Multi-word signals are matched on the normalised text with word edges (scripts without \b use look-arounds).
HOLD = [
    r"\bwait\w*", r"\bhold\b", r"\bhang on\b", r"\bminute\b", r"\bmoment\b", r"\bsec(ond)?\b", r"\blater\b",
    r"\bcheck\w*\b", r"\bthink\w*\b", r"\bask\w*\b", r"\blet me\b", r"\bgive me\b", r"\bnot yet\b",
    r"\bnot now\b", r"\bdetails first\b", r"\bfirst\b",
    r"\bruk\w*\b", r"\bzara\b", r"\bthoda\b", r"\bek min\w*\b", r"\bbaad (me|mein|main)\b", r"\bsoch\w*\b",
    r"\bpuch\w*\b", r"\bpooch\w*\b", r"\bpehle\b", r"\babhi nahi\b",
    "रुक", "रुको", "रुकिए", "रुकें", "ज़रा", "जरा", "थोड़ा", "बाद में", "सोच", "सोचना", "पूछ", "पहले", "अभी नहीं",
    "இருங்க", "இருங்கள்", "பொறுங்கள்", "பொறுங்க", "பொறு", "காத்திருங்கள்", "காத்திரு", "கொஞ்சம்", "அப்புறம்",
    "யோசி", "முதலில்",
]
UNCERTAIN = [
    r"\bnot sure\b", r"\bunsure\b", r"\bmaybe\b", r"\bperhaps\b", r"\bprobably\b", r"\bdon'?t know\b",
    r"\bno idea\b", r"\bi guess\b", r"\bpata nahi\b", r"\bpata nahin\b", r"\bshayad\b", r"\bmaloom nahi\b",
    r"\bmalum nahi\b", r"\bconfused\b", r"\bno problem\b", r"\bkoi baat nahi\b",
    "पता नहीं", "शायद", "मालूम नहीं", "தெரியவில்லை", "தெரியாது", "ஒருவேளை", "சந்தேகம்",
]
CONDITIONAL = [
    r"\bbut\b", r"\bonly\b", r"\bif\b", r"\bunless\b", r"\bexcept\b", r"\bprovided\b", r"\bafter\b", r"\bbefore\b",
    r"\bas long as\b", r"\blekin\b", r"\bpar\b", r"\bmagar\b", r"\bsirf\b", r"\bagar\b", r"\btabhi\b",
    "लेकिन", "पर", "मगर", "सिर्फ", "सिर्फ़", "अगर", "बशर्ते", "ஆனால்", "மட்டும்", "என்றால்", "பிறகு",
]


def _phrase(p: str) -> str:
    if re.search(_MARK, p):
        return rf"(?<![\u0900-\u097F\u0B80-\u0BFF]){p}(?![\u0900-\u097F\u0B80-\u0BFF])"
    return p


_HOLD, _UNCERTAIN, _CONDITIONAL = (re.compile("|".join(_phrase(p) for p in group)) for group in
                                   (HOLD, UNCERTAIN, CONDITIONAL))
_DIGIT_OR_FIELD = re.compile(r"\d")


@dataclass(frozen=True)
class Consent:
    verdict: str
    bare: bool = False  # the reply is only approval/negation words plus fillers

    @property
    def authorises(self) -> bool:
        return self.verdict == "approve"


def tokens(text: str) -> list[str]:
    return _TOKEN.findall(normalise(text))


def assess(text: str) -> Consent:
    raw = normalise(text)
    if re.search(STOP, raw):
        return Consent("opt_out")
    toks = tokens(text)
    if not toks:
        return Consent("unclear")
    negated = any(t in NEGATION_WORDS or t.endswith("n't") for t in toks)
    affirmed = any(t in APPROVE_WORDS for t in toks)
    known = all(t in APPROVE_WORDS or t in FILLER_WORDS or t in NEGATION_WORDS for t in toks)
    # "Do not confirm" is an instruction, not a question; "Do I need to confirm?" is a question.
    question = "?" in text or (toks[0] in QUESTION_STARTERS and not negated)
    if _UNCERTAIN.search(raw):
        return Consent("uncertain")
    if negated and "?" not in text:
        # "Don't confirm", "Actually no", "Don't do it", "नहीं", "வேண்டாம்": consent refused.
        return Consent("deny", bare=known)
    if question:
        return Consent("question")
    if _HOLD.search(raw):
        return Consent("hold")
    if _CONDITIONAL.search(raw) or _DIGIT_OR_FIELD.search(raw):
        return Consent("conditional")
    if affirmed and known and len(toks) <= 8:
        return Consent("approve", bare=True)
    if affirmed:
        return Consent("unclear")  # "yes my brother will take it": approval word plus something else
    return Consent("unclear")
