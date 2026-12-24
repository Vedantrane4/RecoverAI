"""Bonus: one outbound voice call for a customer who has not replied (Twilio). Off by default.

Safety, enforced here and re-checked at dial time under the conversation lock:
* Only with ``VOICE_ENABLED=true`` and Twilio credentials.
* Calls **only** ``VOICE_TEST_TO_NUMBER`` (a consented, verified test phone), never the customer's number.
* At most one call per shipment (unique job), only while the customer is silent, not opted out, not owned
  by a person and the conversation is still active; a daily call budget caps the total.
* The spoken text contains the brand and the last 4 AWB digits only: no name, phone or address.
* Twilio credentials go in HTTP basic auth to api.twilio.com only, and are never logged.
"""
from __future__ import annotations

import logging
from datetime import timedelta
from xml.sax.saxutils import escape

import httpx

from app.models import Conversation, NdrEvent

logger = logging.getLogger("recoverai.voice")
TWILIO_CALLS = "https://api.twilio.com/2010-04-01/Accounts/{sid}/Calls.json"

SCRIPT = {
    "en": ("en-IN", "Polly.Aditi", "Hello, this is {brand}. We could not deliver your order ending {last4}. "
           "Please reply in the chat message we sent you to choose a new delivery time. Thank you."),
    "hinglish": ("hi-IN", "Polly.Aditi", "Namaste, {brand} se baat ho rahi hai. Aapka order, jiske aakhri ank {last4} hain, "
                 "deliver nahi ho paya. Kripya hamare chat message ka jawab dekar naya samay chuniye. Dhanyavaad."),
    "hi": ("hi-IN", "Polly.Aditi", "नमस्ते, {brand} से बात हो रही है। आपका ऑर्डर, जिसके आखिरी अंक {last4} हैं, डिलीवर नहीं हो पाया। "
           "कृपया हमारे चैट संदेश का जवाब देकर नया समय चुनें। धन्यवाद।"),
    "ta": ("ta-IN", "Google.ta-IN-Standard-A", "வணக்கம், {brand} சார்பாக அழைக்கிறோம். கடைசி இலக்கங்கள் {last4} கொண்ட உங்கள் ஆர்டரை "
           "டெலிவரி செய்ய முடியவில்லை. புதிய நேரத்தை தேர்வு செய்ய நாங்கள் அனுப்பிய செய்திக்கு பதில் அனுப்பவும். நன்றி."),
}


def twiml(conv: Conversation, event: NdrEvent) -> str:
    lang_code, voice, text = SCRIPT.get(conv.language or "en", SCRIPT["en"])
    digits = "".join(c for c in event.awb if c.isdigit())[-4:] or "0000"
    spoken = text.format(brand=escape(event.brand or "your store"), last4=" ".join(digits))
    return (f'<Response><Say voice="{voice}" language="{lang_code}">{spoken}</Say><Pause length="1"/>'
            f'<Say voice="{voice}" language="{lang_code}">{spoken}</Say></Response>')


class VoiceDialer:
    def __init__(self, *, account_sid: str, auth_token: str, from_number: str, test_to_number: str,
                 max_per_day: int = 5, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._sid, self._token = account_sid, auth_token
        self.from_number, self.to_number = from_number, test_to_number
        self.max_per_day = max_per_day
        self._http = httpx.AsyncClient(timeout=15.0, transport=transport, follow_redirects=False)

    async def place(self, xml: str) -> str:
        """Place one call to the configured test number. Returns the Twilio call SID."""
        r = await self._http.post(TWILIO_CALLS.format(sid=self._sid), auth=(self._sid, self._token),
                                  data={"To": self.to_number, "From": self.from_number, "Twiml": xml})
        if r.status_code not in (200, 201):
            code = (r.json() if r.headers.get("content-type", "").startswith("application/json") else {}).get("code")
            logger.warning("voice call rejected: HTTP %d code=%s", r.status_code, code)
            raise RuntimeError(f"twilio_http_{r.status_code}")
        return str(r.json().get("sid", ""))


VOICE_AFTER = timedelta(minutes=40)  # between the 20-minute reminder and the 60-minute handoff
