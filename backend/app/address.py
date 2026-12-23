"""Local, protected address extraction. Addresses never leave this process except in the TMS
/address write (and the customer's own read-back). Nothing here is logged.

    parse_address("Flat 8, Lake Road, near the library, Pune 41102.", known_city="Pune")
    -> line1="Flat 8, Lake Road", landmark="library", city="Pune", pincode=None, bad_pincode="41102"

Rules: a PIN is exactly six ASCII digits (native digits are normalised first); a 5- or 7-digit
number is a rejected PIN. A segment introduced or followed by near / opposite / ke paas / के पास /
அருகில் is the landmark. The verified city is kept unless the customer names a different known city.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

NATIVE_DIGITS = str.maketrans("०१२३४५६७८९௦௧௨௩௪௫௬௭௮௯", "01234567890123456789")
PIN_CANDIDATE = re.compile(r"(?<![\d/])(\d{5,7})(?![\d/])")
LANDMARK_PREFIX = re.compile(
    r"^((the\s+)?(new\s+)?landmark(\s+is)?\s*[:\-]?\s*|near(by)?\s+(to\s+)?(the\s+)?|opp(osite)?\.?\s+(to\s+)?(the\s+)?|behind\s+(the\s+)?"
    r"|beside\s+(the\s+)?|next\s+to\s+(the\s+)?|close\s+to\s+(the\s+)?|in\s+front\s+of\s+(the\s+)?)", re.I)
LANDMARK_SUFFIX = re.compile(r"\s*(ke\s+paas|ke\s+pass|ke\s+saamne|ke\s+samne|ke\s+peeche|के\s+पास|के\s+सामने"
                             r"|के\s+पीछे|அருகில்|எதிரில்|பக்கத்தில்|அருகே)\s*$", re.I)
STREET_WORDS = re.compile(r"\b(road|rd|street|st|lane|marg|nagar|colony|society|sector|block|apartment|apartments"
                          r"|apts|flat|house|h\.?\s?no|floor|tower|building|bldg|phase|plot|gali|mohalla|chowk)\b"
                          r"|रोड|गली|नगर|फ्लैट|मकान|सेक्टर|தெரு|சாலை|நகர்|வீடு", re.I)
KNOWN_CITIES = {c.lower() for c in (
    "Mumbai Delhi New Delhi Bengaluru Bangalore Hyderabad Ahmedabad Chennai Kolkata Pune Jaipur Surat Lucknow "
    "Kanpur Nagpur Indore Thane Bhopal Visakhapatnam Patna Vadodara Ghaziabad Ludhiana Agra Nashik Faridabad "
    "Meerut Rajkot Varanasi Srinagar Aurangabad Dhanbad Amritsar Navi Mumbai Allahabad Prayagraj Ranchi Howrah "
    "Coimbatore Jabalpur Gwalior Vijayawada Jodhpur Madurai Raipur Kota Guwahati Chandigarh Solapur Mysuru "
    "Mysore Gurugram Gurgaon Noida Tiruchirappalli Trichy Salem Kochi Thiruvananthapuram Bhubaneswar Dehradun "
    "Puducherry Mangaluru Tirupati Vellore Tiruppur Erode Hubli").split(" ")} | {
    "new delhi", "navi mumbai", "पुणे", "मुंबई", "दिल्ली", "बेंगलुरु", "चेन्नई", "जयपुर", "लखनऊ",
    "சென்னை", "கோயம்புத்தூர்", "மதுரை", "புனே", "பெங்களூரு", "மும்பை"}


@dataclass
class ParsedAddress:
    line1: str | None = None
    landmark: str | None = None
    city: str | None = None
    pincode: str | None = None
    bad_pincode: str | None = None

    @property
    def landmark_only(self) -> bool:
        return bool(self.landmark) and not (self.line1 or self.pincode or self.bad_pincode or self.city)

    @property
    def empty(self) -> bool:
        return not (self.line1 or self.landmark or self.city or self.pincode or self.bad_pincode)


def _clean(segment: str) -> str:
    return re.sub(r"\s+", " ", segment).strip(" .,;:-")


def _landmark(segment: str) -> str | None:
    s = _clean(segment)
    s = re.sub(r"^(no|nahi|nahin|actually|sorry)\b[\s,.]*", "", s, flags=re.I)  # "no, landmark is ..."
    stripped = s
    for _ in range(3):  # "landmark is near the temple" -> "temple"
        stripped = LANDMARK_PREFIX.sub("", stripped)
    stripped = LANDMARK_SUFFIX.sub("", stripped)
    if stripped != s and _clean(stripped):
        return _clean(stripped)
    return None


CHATTY = re.compile(r"\b(wrong|galat|sahi|correct|my|mera|meri|new|naya|nayi|updated?|please|pls|sorry|haan|han|ji"
                    r"|yes|ok|okay|is|hai|hain|the|address|pata)\b|पता|गलत|सही|मेरा|नया|முகவரி|தவறு|சரி", re.I)
FILLER = {"please", "pls", "plz", "kindly", "deliver", "delivery", "send", "ship", "bring", "to", "at", "it", "is", "its",
          "it's", "the", "my", "new", "address", "correct", "correct:", "updated", "update", "use", "here", "this",
          "one", "now", "deliver:", "address:", "bhej", "bhejo", "do", "par", "pe", "yahan", "mera", "naya", "pata"}
NATIVE_WORD = re.compile(r"^[\u0900-\u097F\u0B80-\u0BFF]+$")


def _addressy(segment: str) -> bool:
    return bool(re.search(r"\d", segment) or STREET_WORDS.search(segment))


def parse_address(text: str, *, known_city: str | None = None) -> ParsedAddress:
    raw = unicodedata.normalize("NFC", text).translate(NATIVE_DIGITS)
    # Drop leading chat sentences ("The address is wrong.", "पता गलत है।") and "label:" prefixes.
    sentences = [s for s in re.split(r"(?<=[.!?।])\s+", raw) if s.strip()]
    while len(sentences) > 1 and not _addressy(sentences[0]) and not LANDMARK_PREFIX.search(sentences[0].strip()):
        sentences = sentences[1:]
    raw = " ".join(sentences)
    raw = re.sub(r"^[^\d:,]{0,40}:\s*", "", raw) if re.match(r"^[^\d:,]{0,40}:", raw) else raw
    out = ParsedAddress()
    pins = PIN_CANDIDATE.findall(raw)
    if pins:
        last = pins[-1]
        if len(last) == 6:
            out.pincode = last
        else:
            out.bad_pincode = last
        raw = PIN_CANDIDATE.sub(" ", raw)
    raw = re.sub(r"\b(pin\s*code|pincode|pin)\b\s*[:\-]?", " ", raw, flags=re.I)
    segments = [_clean(s) for s in re.split(r"[,\n;]+", raw)]
    segments = [s for s in segments if s and not re.fullmatch(r"(my )?(new )?address( is)?|naya pata|पता", s, re.I)]
    rest: list[str] = []
    for seg in segments:
        lm = _landmark(seg)
        if lm and out.landmark is None:
            out.landmark = lm
            continue
        rest.append(seg)
    # A trailing city in another script (no digits, no street words) is a city mention, not part of line1;
    # the verified city is kept unless the customer names a known different city.
    if len(rest) > 1 and NATIVE_WORD.match(rest[-1].replace(" ", "")) and not _addressy(rest[-1]):
        rest = rest[:-1]
    if rest:
        tail = rest[-1]
        # "Pune" / "Pune city" at the end is a city only if it is a known city (otherwise a locality).
        candidate = re.sub(r"\s+city$", "", tail, flags=re.I)
        if candidate.lower() in KNOWN_CITIES or (known_city and candidate.lower() == known_city.lower()):
            out.city = candidate
            rest = rest[:-1]
        else:
            words = tail.split()
            if len(words) >= 2 and words[-1].lower() in KNOWN_CITIES and not STREET_WORDS.search(words[-1]):
                out.city = words[-1]
                rest[-1] = " ".join(words[:-1])
    if rest:  # "please deliver to Flat 8" -> "Flat 8": filler words before the house part
        words = rest[0].split()
        while len(words) > 1 and words[0].lower().strip(".,:") in FILLER:
            words = words[1:]
        rest[0] = " ".join(words)
    rest = [s for s in rest if s and (_addressy(s) or not CHATTY.search(s))]
    while rest and not _addressy(rest[0]) and CHATTY.search(rest[0]):
        rest = rest[1:]
    line1 = ", ".join(rest)
    if line1 and _addressy(line1):  # line1 needs a house number or a street word
        out.line1 = line1
    return out
