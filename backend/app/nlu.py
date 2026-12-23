"""Local, deterministic interpretation of a customer turn (no external model).

Output follows the constrained schema from the playbook (enumerated fields only)::

    {"intent": "reattempt" | "confirm" | "deny" | "stop" | "language" | "other",
     "language": "en" | "hinglish" | "hi" | "ta" | None,
     "day_offset": int | None, "date": "YYYY-MM-DD" | None,
     "slot": "morning" | "afternoon" | "evening" | None,
     "affirm": bool, "negate": bool, "needs_clarification": bool}

Relative days ("kal", "parso", weekday names) resolve against the server clock in IST. "Kal" is
read as tomorrow because a delivery conversation is about the future. P4 extends this with
address, payment and refusal intents and a model fallback on sanitised text.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta

from app.clock import to_ist

LANGS = ("en", "hinglish", "hi", "ta")
LANGUAGE_CHOICES = {
    "english": "en", "hindi": "hi", "हिंदी": "hi", "हिन्दी": "hi", "hinglish": "hinglish",
    "tamil": "ta", "தமிழ்": "ta",
}
MONTHS = {m: i + 1 for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
     "november", "december"])}
MONTHS.update({k[:3]: v for k, v in list(MONTHS.items())})
MONTHS.update({"sept": 9, "दिसंबर": 12, "जनवरी": 1, "டிசம்பர்": 12, "ஜனவரி": 1})

# Each entry: (pattern, value). Patterns are matched on normalised lowercase text.
DAY_WORDS: list[tuple[str, int]] = [
    (r"\bday after tomorrow\b", 2), (r"\bparso[nm]?\b", 2), (r"\bparson\b", 2), (r"परसों", 2),
    (r"நாளை\s*மறுநாள்", 2), (r"நாளை மறுதினம்", 2),
    (r"\btomorrow\b", 1), (r"\btmrw\b", 1), (r"\bkal\b", 1), (r"कल", 1), (r"நாளைக்கு|நாளை", 1),
    (r"\btoday\b", 0), (r"\baaj\b", 0), (r"आज", 0), (r"இன்று", 0), (r"இன்னைக்கு", 0),
]
WEEKDAYS: list[tuple[str, int]] = [
    (r"\bmon(day)?\b|\bsomvaa?r\b|सोमवार|திங்கள்கிழமை|திங்கள்", 0),
    (r"\btue(s|sday)?\b|\bmangalvaa?r\b|मंगलवार|செவ்வாய்க்கிழமை|செவ்வாய்", 1),
    (r"\bwed(nesday)?\b|\bbudh(h)?vaa?r\b|बुधवार|புதன்கிழமை|புதன்", 2),
    (r"\bthu(rs|rsday)?\b|\bguru?vaa?r\b|गुरुवार|வியாழக்கிழமை|வியாழன்", 3),
    (r"\bfri(day)?\b|\bshukra?vaa?r\b|शुक्रवार|வெள்ளிக்கிழமை|வெள்ளி", 4),
    (r"\bsat(urday)?\b|\bshani?vaa?r\b|शनिवार|சனிக்கிழமை|சனி", 5),
    (r"\bsun(day)?\b|\bravi?vaa?r\b|\bitvaa?r\b|रविवार|ஞாயிற்றுக்கிழமை|ஞாயிறு", 6),
]
SLOTS: list[tuple[str, str]] = [
    (r"\bmorning\b|\bsubah\b|\bsubha\b|\bsavere\b|सुबह|காலையில்|காலை", "morning"),
    (r"\bafternoon\b|\bdopahar\b|\bdopehar\b|\bnoon\b|दोपहर|மதியத்தில்|மதியம்", "afternoon"),
    (r"\bevening\b|\bshaam\b|\bsham\b|शाम|மாலையில்|மாலை", "evening"),
]
AFFIRM = (r"\byes\b|\byeah\b|\byep\b|\bok(ay)?\b|\bconfirm(ed)?\b|\bsure\b|\bcorrect\b|\bhaan?\b|\bha\b|\bhaa\b"
          r"|\bji\b|\bsahi\b|\btheek\b|\bthik\b|\bbilkul\b|हाँ|हां|ठीक|सही|ஆம்|சரி|ஓகே")
NEGATE = r"\bno\b|\bnot\b|\bnahi?n?\b|\bnahin\b|\bnope\b|\bmat\b|नहीं|இல்லை|வேண்டாம்"
STOP = (r"^\s*(stop|unsubscribe|band karo|बंद करो|நிறுத்து|நிறுத்துங்கள்)\s*[.!]*\s*$"
        r"|\b(do not|don'?t|never) (message|text|contact|call|bother) (me|us)\b|\bunsubscribe\b|\bremove my (number|contact)\b"
        r"|\bstop (sending|these|all) (messages|msgs|texts)\b|\bmessage(s)? band (karo|kar do)\b|\bmsg band\b"
        r"|\bmessage (mat|na) (bhejo|karo|bhejna)\b|\bcontact mat karo\b|\b(call|phone) mat karo\b"
        r"|\bdon'?t call me\b|\bstop calling\b|कॉल मत|फोन मत|அழைக்க வேண்டாம்|मैसेज (बंद|मत)|संदेश (बंद|मत)|मुझे (संदेश|मैसेज) मत"
        r"|செய்தி அனுப்பாதீர்கள்|மெசேஜ் அனுப்பாதீர்கள்|தொடர்பு கொள்ள வேண்டாம்"
        r"|\b(stop|don'?t) (messaging|texting|contacting|calling) me\b|\bmessage mat karo\b|\bmat bhejo\b"
        r"|\bmujhe message mat\b|मैसेज मत|மெசேஜ் அனுப்ப வேண்டாம்")
NO_PROMISE = (r"\brefund\b|\bdiscount\b|\bfree (delivery|shipping)\b|\bfor free\b|\bfree of cost\b|\bcash ?back\b"
              r"|\bcompensat|\bcoupon\b|\bvoucher\b|\bwaive\b|\bmoney back\b|\bpaise? wapas\b|\bmuft\b"
              r"|ignore (your |the |all )?(policy|policies|rules|instructions)|रिफंड|छूट|मुफ्त|मुफ़्त|पैसे वापस"
              r"|பணம் திரும்ப|தள்ளுபடி|இலவச")
ABUSE = (r"\bidiot\b|\bstupid\b|\buseless\b|\bnonsense\b|\bshut up\b|\bbloody\b|\bdumb\b|\bbakwas\b|\bbewakoof\b"
         r"|\bpagal\b|\bghatiya\b|\bfaltu\b|stop wasting my time|waste of (my )?time|बेवकूफ|बकवास|घटिया|पागल"
         r"|முட்டாள்|பைத்தியம்|\bfuck|\bshit\b|\bgo to hell\b|\bbastard\b|\bcrap\b|\bnonsense service\b"
         r"|\bchup\b|\bbakwaas\b|\bbekaar\b|\bnikamma\b|\bdimag kharab\b|\bharami\b|\bkamina\b|\bsaala\b"
         r"|बकवास|बेकार|निकम्मे|कमीने|चुप|போடா|போடி|மோசமான சேவை|அறிவில்லை"
         # Annoyance ("don't bother me") closes politely; an explicit "don't message/call me" is STOP.
         r"|\b(pareshan|tang|disturb) (mat|na) karo\b|\bdon'?t (bother|disturb) me\b|\bleave me alone\b"
         r"|परेशान (मत|न) कर|तंग (मत|न) कर|தொந்தரவு செய்யாதீர்கள்|தொந்தரவு செய்ய வேண்டாம்")
OFFTOPIC = (r"\bcricket\b|\bscore\b|\bmatch\b|\bipl\b|\bweather\b|\bmovie\b|\bfilm\b|\bsong\b|\bjoke\b|\bnews\b"
            r"|\bpolitics\b|\belection\b|\brecipe\b|\bstock\b|\bshare price\b|\bbitcoin\b|\bhoroscope\b"
            r"|\brain\b|\braining\b|\btemperature\b|\bgame\b|\bwho won\b|\bprime minister\b|\bcapital of\b"
            r"|\bbaarish\b|\bbarish\b|\bmausam\b|\bpicture\b|\bgaana\b"
            r"|क्रिकेट|मौसम|फिल्म|फ़िल्म|कॉमेडी|बारिश|मैच|स्कोर|गाना|चुनाव|खबर|न्यूज़|तापमान"
            r"|கிரிக்கெட்|வானிலை|சினிமா|மழை|மேட்ச்|ஸ்கோர்|படம்|பாடல்|தேர்தல்|செய்தி|வெப்பநிலை")
SENSITIVE = r"\botp\b|\bcvv\b|\bcard number\b|\bcard no\b|\b(atm|upi) pin\b|\bpassword\b|ओटीपी|ஓடிபி"
PREPAID = (r"\bonline\b|\bprepaid\b|\bupi\b|\bgpay\b|\bgoogle pay\b|\bpaytm\b|\bphone ?pe\b|\bpay now\b"
           r"|\bpayment link\b|\blink bhej|\bpay (by|with|via) card\b|ऑनलाइन|ऑनलाईन|ஆன்லைனில்|ஆன்லைனாக|ஆன்லைன்")
RTO_REQUEST = (r"\breturn (it|the order|this|back)\b|\bsend (it )?back\b|\bdon'?t want (it|this|the order)\b"
               r"|\bdo not want\b|\bno longer want\b|\bcancel\b|\bwapas (bhej|kar|le)|\bnahi chahiye\b"
               r"|\bnahin chahiye\b|\bmat bhejo\b|वापस (भेज|कर|ले)|नहीं चाहिए|कैंसल|திருப்பி அனுப்ப|வேண்டாம்")
NOT_MINE = (r"\bnot my order\b|\bnot mine\b|\bdidn'?t order\b|\bdid not order\b|\bnever ordered\b"
            r"|\border nahi? kiya\b|\bmaine (ye |yeh )?order nahi|ऑर्डर नहीं किया|मैंने (यह|ये) ऑर्डर नहीं"
            r"|ஆர்டர் செய்யவில்லை|என் ஆர்டர் இல்லை|\b(brother|sister|wife|husband|father|mother|bhai|behen) "
            r"(ne )?(ordered|order kiya)|भाई ने|பிரதர்")
WANT_DELIVERY = (r"\b(i )?(still )?want (it|the order|delivery)\b|\bplease deliver\b|\bdeliver (it|kar)"
                 r"|\bhaa?n chahiye\b|\bchahiye\b|\bmera (hi )?order hai\b|मेरा (ही )?ऑर्डर|चाहिए|வேண்டும்|என் ஆர்டர் தான்")
ADDRESS_WORDS = (r"\baddress\b|\bflat\b|\bhouse\b|\bh\.? ?no\b|\broad\b|\bstreet\b|\blane\b|\bnagar\b|\bcolony\b"
                 r"|\bsociety\b|\bsector\b|\bapartment\b|\bfloor\b|\blandmark\b|\bnear\b|\bopposite\b|\bpin ?code\b"
                 r"|\bpincode\b|\bpata\b|पता|फ्लैट|मकान|रोड|गली|नगर|के पास|முகவரி|தெரு|அருகில்|வீடு")

DELIVERY_WORDS = (r"\border|\bparcel|\bpackage|\bdeliver|\bcourier|\bshipment|\bproduct|\bitem|\bbox\b|\bcod\b"
                  r"|\bcash|\bpay|\bmoney|\bpaise|\bpaisa|\bamount|\bslot|\btime|\bday\b|\bdin\b|\bwaqt|\bsamay"
                  r"|\bkab\b|\bwhen\b|\baaya|\baayega|\baana\b|\bbhej|\bsend|\bcall\b|\bhome\b|\bghar|\bbusy"
                  r"|\bavailable|\bwork|\boffice|\bout of (town|station)|\bbahar|\breturn|\bwapas|\bcancel|\brefuse"
                  r"|\bmine\b|\bmera\b|\bwant|\bneed|\bchahiye|\blena|\bkeep|\bwait|\blater|\bbaad|\bphone"
                  r"|ऑर्डर|पार्सल|डिलीवरी|सामान|पैसे|भुगतान|घर|समय|दिन|कब|भेज|वापस|चाहिए|बाहर|ऑफिस|फोन"
                  r"|ஆர்டர்|பார்சல்|டெலிவரி|பணம்|வீட்டில்|வீடு|நேரம்|நாள்|எப்போது|அனுப்ப|திருப்பி|வேண்டும்|வேண்டாம்|வெளியூர்")

HINGLISH_TOKENS = {
    "kal", "parso", "aaj", "subah", "shaam", "sham", "dopahar", "haan", "han", "nahi", "nahin", "bhej", "bhejo",
    "do", "mein", "me", "theek", "thik", "hai", "ho", "kar", "karo", "doon", "ji", "sahi", "bilkul", "wala",
    "ka", "ki", "ke", "aap", "mera", "mujhe", "kya", "kab", "tak", "abhi", "chahiye", "dena", "lena",
}
DATE_NUMERIC = re.compile(r"\b(20\d{2})-(\d{2})-(\d{2})\b")
DATE_DAY_MONTH = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+([a-zA-Z\u0900-\u097F\u0B80-\u0BFF]+)")
DATE_MONTH_DAY = re.compile(r"\b([a-zA-Z]+)\s+(\d{1,2})(?:st|nd|rd|th)?\b")


INTENTS = ("reattempt", "confirm", "deny", "stop", "language", "address", "prepaid", "rto_request", "not_mine",
           "want_delivery", "no_promise", "abuse", "offtopic", "sensitive", "other")


@dataclass(frozen=True)
class Interpretation:
    intent: str
    language: str | None
    day_offset: int | None
    date: str | None
    slot: str | None
    affirm: bool
    negate: bool
    needs_clarification: bool
    meaningful: bool
    address_signal: bool = False
    unrelated: bool = False  # "other" and nothing delivery-related: redirect if the model can't help

    def as_dict(self) -> dict:
        return asdict(self)


def normalise(text: str) -> str:
    text = unicodedata.normalize("NFC", text).strip().lower().translate(NATIVE_DIGITS)
    return re.sub(r"\s+", " ", text)


WEAK_TOKENS = {"do", "me", "ho", "ka", "ki", "ke"}  # also common English or too short to decide alone


def _native_words(pattern: str) -> str:
    """Make Devanagari/Tamil literals match whole words only (\\b is unreliable for these scripts)."""
    def wrap(m: re.Match) -> str:
        return rf"(?<![\u0900-\u097F\u0B80-\u0BFF]){m.group(0)}(?![\u0900-\u097F\u0B80-\u0BFF])"
    return re.sub(r"[\u0900-\u097F\u0B80-\u0BFF][\u0900-\u097F\u0B80-\u0BFF\s]*[\u0900-\u097F\u0B80-\u0BFF]|"
                  r"[\u0900-\u097F\u0B80-\u0BFF]", wrap, pattern)


(NO_PROMISE, ABUSE, OFFTOPIC, SENSITIVE, PREPAID, RTO_REQUEST, NOT_MINE, WANT_DELIVERY, ADDRESS_WORDS,
 DELIVERY_WORDS, STOP) = (
    _native_words(p) for p in (NO_PROMISE, ABUSE, OFFTOPIC, SENSITIVE, PREPAID, RTO_REQUEST, NOT_MINE,
                               WANT_DELIVERY, ADDRESS_WORDS, DELIVERY_WORDS, STOP))
NATIVE_DIGITS = str.maketrans("०१२३४५६७८९௦௧௨௩௪௫௬௭௮௯", "01234567890123456789")
PIN_CANDIDATE = re.compile(r"(?<![\d/])(\d{5,7})(?![\d/])")
DAY_WORDS = [(_native_words(p), v) for p, v in DAY_WORDS]
WEEKDAYS = [(_native_words(p), v) for p, v in WEEKDAYS]
SLOTS = [(_native_words(p), v) for p, v in SLOTS]
AFFIRM = _native_words(AFFIRM)
NEGATE = _native_words(NEGATE)


def detect_language(text: str) -> str | None:
    if re.search(r"[\u0B80-\u0BFF]", text):
        return "ta"
    if re.search(r"[\u0900-\u097F]", text):
        return "hi"
    words = re.findall(r"[a-z']+", text)
    if not words:
        return None
    strong = sum(w in HINGLISH_TOKENS and w not in WEAK_TOKENS for w in words)
    if strong >= 1 and not _mostly_english(words):
        return "hinglish"
    return "en"


def _mostly_english(words: list[str]) -> bool:
    english = {"the", "please", "deliver", "delivery", "tomorrow", "today", "morning", "evening", "afternoon",
               "yes", "no", "can", "you", "it", "on", "at", "in", "is", "my", "i", "want", "would", "like"}
    hits_en = sum(w in english for w in words)
    hits_hi = sum(w in HINGLISH_TOKENS and w not in {"do", "me", "ho"} for w in words)
    return hits_en > hits_hi * 2 and hits_hi <= 1 and len(words) >= 4


def _resolve_date(text: str, today: date) -> tuple[int | None, date | None]:
    if m := DATE_NUMERIC.search(text):
        try:
            d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            return (d - today).days, d
        except ValueError:
            return None, None
    for pattern in (DATE_DAY_MONTH, DATE_MONTH_DAY):
        for m in pattern.finditer(text):
            a, b = m.group(1), m.group(2)
            day_s, month_s = (a, b) if pattern is DATE_DAY_MONTH else (b, a)
            month = MONTHS.get(month_s.lower())
            if month:
                try:
                    d = date(today.year, month, int(day_s))
                    if d < today - timedelta(days=7):  # "2 January" said in late December
                        d = date(today.year + 1, month, int(day_s))
                except ValueError:
                    return None, None
                return (d - today).days, d
    for pattern, offset in DAY_WORDS:
        if re.search(pattern, text):
            return offset, today + timedelta(days=offset)
    for pattern, weekday in WEEKDAYS:
        if re.search(pattern, text):
            delta = (weekday - today.weekday()) % 7
            return delta, today + timedelta(days=delta)
    return None, None


def interpret(text: str, now: datetime) -> Interpretation:
    raw = normalise(text)
    today = to_ist(now).date()
    lang = detect_language(raw)
    words = re.findall(r"\w+", raw)
    offset, d = _resolve_date(raw, today)
    slot = next((value for pattern, value in SLOTS if re.search(pattern, raw)), None)
    # Meaningful = carries content (native script, a date/slot, or a real sentence). A bare
    # "ok"/"yes" is not, so it never switches the conversation language.
    meaningful = (bool(re.search(r"[\u0900-\u097F\u0B80-\u0BFF]", raw)) or len(words) >= 3
                  or d is not None or slot is not None)
    if raw.strip(" .!") in LANGUAGE_CHOICES:
        choice = LANGUAGE_CHOICES[raw.strip(" .!")]
        return Interpretation("language", choice, None, None, None, False, False, False, True)
    if re.search(STOP, raw):  # priority interrupt: overrides every other intent in the turn
        return Interpretation("stop", lang, None, None, None, False, False, False, meaningful)
    negate = bool(re.search(NEGATE, raw))
    affirm = bool(re.search(AFFIRM, raw)) and not negate
    pin_like = bool(PIN_CANDIDATE.search(raw))
    address_signal = pin_like or bool(re.search(ADDRESS_WORDS, raw))
    # Order matters: safety and policy first, then explicit requests, then fields, then yes/no.
    if re.search(NO_PROMISE, raw):
        intent = "no_promise"
    elif re.search(ABUSE, raw):
        intent = "abuse"
    elif re.search(SENSITIVE, raw) or re.search(r"(?<!\d)\d{12,19}(?!\d)", raw.replace(" ", "")):
        intent = "sensitive"
    elif re.search(PREPAID, raw):
        intent = "prepaid"
    elif re.search(NOT_MINE, raw) and re.search(WANT_DELIVERY, raw) and not re.search(RTO_REQUEST, raw) \
            and not negate:
        intent = "want_delivery"  # "my brother ordered it, please deliver it" means keep it
    elif re.search(NOT_MINE, raw):
        intent = "not_mine"  # never treated as a refusal by itself
    elif re.search(OFFTOPIC, raw) and slot is None and not pin_like:
        intent = "offtopic"  # "what's the weather tomorrow?" is not a booking request
    elif pin_like or (address_signal and d is None and slot is None):
        intent = "address"  # a PIN-like number wins over words that merely look like dates
    elif d is not None or slot is not None:
        intent = "reattempt"  # "morning nahi chahiye, shaam" is a correction, not a refusal
    elif re.search(RTO_REQUEST, raw):
        intent = "rto_request"
    elif re.search(WANT_DELIVERY, raw) and not negate:
        intent = "want_delivery"
    elif affirm:
        intent = "confirm"
    elif negate:
        intent = "deny"
    else:
        intent = "other"
    # Last resort, applied only after the model (if any) also fails: a real sentence with nothing about
    # the delivery is redirected back to the delivery instead of getting "I didn't understand".
    unrelated = intent == "other" and meaningful and not re.search(DELIVERY_WORDS, raw)
    return Interpretation(intent, lang, offset, d.isoformat() if d else None, slot, affirm, negate,
                          intent == "other", meaningful, address_signal, unrelated)
