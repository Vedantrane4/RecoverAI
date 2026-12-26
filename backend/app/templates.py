"""Reviewed customer-facing reply templates. Replies are never generated free-form.

Outcome replies (``reattempt.verified``) are rendered only from verified facts. Hindi and Tamil
wording is a first draft written for the pilot and must be reviewed by native speakers before
production (playbook page 15).
"""
from __future__ import annotations

from datetime import date
from typing import Any

MONTHS = {
    "en": ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
           "November", "December"),
    "hi": ("जनवरी", "फ़रवरी", "मार्च", "अप्रैल", "मई", "जून", "जुलाई", "अगस्त", "सितंबर", "अक्टूबर", "नवंबर", "दिसंबर"),
    "ta": ("ஜனவரி", "பிப்ரவரி", "மார்ச்", "ஏப்ரல்", "மே", "ஜூன்", "ஜூலை", "ஆகஸ்ட்", "செப்டம்பர்", "அக்டோபர்",
           "நவம்பர்", "டிசம்பர்"),
}
WEEKDAYS = {
    "en": ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"),
    "hi": ("सोमवार", "मंगलवार", "बुधवार", "गुरुवार", "शुक्रवार", "शनिवार", "रविवार"),
    "ta": ("திங்கள்", "செவ்வாய்", "புதன்", "வியாழன்", "வெள்ளி", "சனி", "ஞாயிறு"),
}
SLOT_NAMES = {
    "en": {"morning": "morning", "afternoon": "afternoon", "evening": "evening"},
    "hi": {"morning": "सुबह", "afternoon": "दोपहर", "evening": "शाम"},
    "ta": {"morning": "காலை", "afternoon": "மதியம்", "evening": "மாலை"},
}
LANGUAGE_BUTTONS = "English · हिंदी · Hinglish · தமிழ்"

TEMPLATES: dict[str, dict[str, str]] = {
    "en": {
        "opening.schedule": "Hi from {brand}. We couldn't deliver your order {awb}. Which day and time suit you: morning, afternoon or evening?",
        "opening.address": "Hi from {brand}. We couldn't deliver your order {awb} because of an address problem. Please share your house or flat number, street, a nearby landmark and the 6-digit PIN.",
        "opening.refused": "Hi from {brand}. The courier noted that order {awb} was refused. Do you recognise this order, and would you still like it delivered?",
        "opening.cod": "Hi from {brand}. We couldn't deliver your cash-on-delivery order {awb}. Would you like to pay online instead, or should we try again later?",
        "ask.day_slot": "Which day and time suit you: morning, afternoon or evening?",
        "ask.day": "Which day suits you? We can deliver on {options}.",
        "ask.slot": "Which time on {date} suits you: morning, afternoon or evening?",
        "readback": "Shall I book {date}, {slot} slot?",
        "date.invalid": "We can't deliver on {requested}. We can deliver on {options}. Which day works for you?",
        "clarify.no_proposal": "Happy to help. Which day and time should we deliver: morning, afternoon or evening?",
        "clarify.other": "Sorry, I didn't get that. Which day and time should we deliver: morning, afternoon or evening?",
        "deny.ask_again": "No problem. Which day and time would you prefer instead?",
        "handoff": "I'll pass this to our delivery team. They will contact you shortly.",
        "stop.receipt": "Okay, we will not message you again about this order.",
        "status.booked": "Your delivery is booked for {date}, {slot} slot. Reply with a new day or time if you need to change it.",
        "status.review": "Our delivery team is checking your booking and will update you.",
        "status.pending": "We are confirming your booking with the courier and will update you shortly.",
        "reattempt.verified": "Done. Your delivery is booked for {date}, {slot} slot.",
        "reattempt.review": "We sent your request for {date}, {slot}, but could not confirm it yet. Our delivery team will check and update you. Nothing else is needed from you.",
        "reattempt.rejected": "We could not book {date}, {slot}. Our delivery team will contact you with another option.",
        "opening.neutral": "Hi from {brand}. We couldn't deliver your order {awb}. Please reply in your language: " + LANGUAGE_BUTTONS + ". Which day and time suit you?",
    },
    "hinglish": {
        "opening.schedule": "Namaste, {brand} se. Aapka order {awb} deliver nahi ho paya. Kaunsa din aur time theek rahega: subah, dopahar ya shaam?",
        "opening.address": "Namaste, {brand} se. Address ki wajah se aapka order {awb} deliver nahi ho paya. Kripya ghar/flat number, street, paas ka landmark aur 6-digit PIN bhejiye.",
        "opening.refused": "Namaste, {brand} se. Courier ke hisaab se order {awb} refuse hua tha. Kya yeh order aapka hai, aur kya aap ise abhi bhi lena chahenge?",
        "opening.cod": "Namaste, {brand} se. Aapka COD order {awb} deliver nahi ho paya. Kya aap online payment karna chahenge, ya hum baad mein dobara try karein?",
        "ask.day_slot": "Kaunsa din aur time theek rahega: subah, dopahar ya shaam?",
        "ask.day": "Kaunsa din theek rahega? Hum {options} ko deliver kar sakte hain.",
        "ask.slot": "{date} ko kaunsa time theek rahega: subah, dopahar ya shaam?",
        "readback": "{date}, {slot} slot confirm kar doon?",
        "date.invalid": "{requested} ko delivery nahi ho sakti. Hum {options} ko deliver kar sakte hain. Kaunsa din theek rahega?",
        "clarify.no_proposal": "Zaroor. Kaunsa din aur time theek rahega: subah, dopahar ya shaam?",
        "clarify.other": "Maaf kijiye, samajh nahi paya. Kaunsa din aur time theek rahega: subah, dopahar ya shaam?",
        "deny.ask_again": "Koi baat nahi. Kaunsa din aur time aapke liye theek rahega?",
        "handoff": "Main yeh hamari delivery team ko de raha hoon. Woh jaldi aapse sampark karenge.",
        "stop.receipt": "Theek hai, is order ke baare mein aapko dobara message nahi karenge.",
        "status.booked": "Aapki delivery {date}, {slot} slot ke liye book hai. Badalna ho toh naya din ya time bhejiye.",
        "status.review": "Hamari delivery team aapki booking check kar rahi hai aur aapko update karegi.",
        "status.pending": "Hum courier se aapki booking confirm kar rahe hain, jaldi update karenge.",
        "reattempt.verified": "{day} {month} ka {slot} slot book ho gaya hai.",
        "reattempt.review": "{day} {month} {slot} ki request bhej di hai, par abhi confirm nahi ho payi. Hamari delivery team check karke aapko update karegi.",
        "reattempt.rejected": "{day} {month} {slot} book nahi ho paya. Hamari delivery team aapse doosra option lekar sampark karegi.",
    },
    "hi": {
        "opening.schedule": "नमस्ते, {brand} से। आपका ऑर्डर {awb} डिलीवर नहीं हो पाया। कौन सा दिन और समय ठीक रहेगा: सुबह, दोपहर या शाम?",
        "opening.address": "नमस्ते, {brand} से। पते की समस्या के कारण आपका ऑर्डर {awb} डिलीवर नहीं हो पाया। कृपया मकान/फ़्लैट नंबर, गली, पास का लैंडमार्क और 6 अंकों का पिन भेजें।",
        "opening.refused": "नमस्ते, {brand} से। कूरियर के अनुसार ऑर्डर {awb} लेने से मना किया गया था। क्या यह ऑर्डर आपका है, और क्या आप इसे अब भी लेना चाहेंगे?",
        "opening.cod": "नमस्ते, {brand} से। आपका कैश-ऑन-डिलीवरी ऑर्डर {awb} डिलीवर नहीं हो पाया। क्या आप ऑनलाइन भुगतान करना चाहेंगे, या हम बाद में फिर से कोशिश करें?",
        "ask.day_slot": "कौन सा दिन और समय ठीक रहेगा: सुबह, दोपहर या शाम?",
        "ask.day": "कौन सा दिन ठीक रहेगा? हम {options} को डिलीवर कर सकते हैं।",
        "ask.slot": "{date} को कौन सा समय ठीक रहेगा: सुबह, दोपहर या शाम?",
        "readback": "क्या मैं {date}, {slot} का स्लॉट बुक कर दूँ?",
        "date.invalid": "{requested} को डिलीवरी नहीं हो सकती। हम {options} को डिलीवर कर सकते हैं। कौन सा दिन ठीक रहेगा?",
        "clarify.no_proposal": "ज़रूर। कौन सा दिन और समय ठीक रहेगा: सुबह, दोपहर या शाम?",
        "clarify.other": "माफ़ कीजिए, मैं समझ नहीं पाया। कौन सा दिन और समय ठीक रहेगा: सुबह, दोपहर या शाम?",
        "deny.ask_again": "कोई बात नहीं। आपके लिए कौन सा दिन और समय ठीक रहेगा?",
        "handoff": "मैं यह हमारी डिलीवरी टीम को दे रहा हूँ। वे जल्द ही आपसे संपर्क करेंगे।",
        "stop.receipt": "ठीक है, इस ऑर्डर के बारे में हम आपको दोबारा संदेश नहीं भेजेंगे।",
        "status.booked": "आपकी डिलीवरी {date}, {slot} के लिए बुक है। बदलना हो तो नया दिन या समय भेजें।",
        "status.review": "हमारी डिलीवरी टीम आपकी बुकिंग की जाँच कर रही है और आपको अपडेट करेगी।",
        "status.pending": "हम कूरियर से आपकी बुकिंग की पुष्टि कर रहे हैं, जल्द ही अपडेट करेंगे।",
        "reattempt.verified": "{date} को {slot} की डिलीवरी बुक हो गई है।",
        "reattempt.review": "{date}, {slot} का अनुरोध भेज दिया गया है, पर अभी पुष्टि नहीं हो पाई। हमारी डिलीवरी टीम जाँच करके आपको बताएगी।",
        "reattempt.rejected": "{date}, {slot} बुक नहीं हो पाया। हमारी डिलीवरी टीम दूसरा विकल्प लेकर आपसे संपर्क करेगी।",
    },
    "ta": {
        "opening.schedule": "வணக்கம், {brand} சார்பாக. உங்கள் ஆர்டர் {awb} டெலிவரி செய்ய முடியவில்லை. எந்த நாள் மற்றும் நேரம் வசதி: காலை, மதியம் அல்லது மாலை?",
        "opening.address": "வணக்கம், {brand} சார்பாக. முகவரி பிரச்சனையால் உங்கள் ஆர்டர் {awb} டெலிவரி செய்ய முடியவில்லை. வீடு/பிளாட் எண், தெரு, அருகிலுள்ள அடையாளம் மற்றும் 6 இலக்க பின்கோடு அனுப்பவும்.",
        "opening.refused": "வணக்கம், {brand} சார்பாக. ஆர்டர் {awb} மறுக்கப்பட்டதாக கூரியர் குறிப்பிட்டுள்ளார். இந்த ஆர்டர் உங்களுடையதா, இன்னும் பெற விரும்புகிறீர்களா?",
        "opening.cod": "வணக்கம், {brand} சார்பாக. உங்கள் கேஷ்-ஆன்-டெலிவரி ஆர்டர் {awb} டெலிவரி செய்ய முடியவில்லை. ஆன்லைனில் செலுத்த விரும்புகிறீர்களா, அல்லது பிறகு மீண்டும் முயற்சிக்கலாமா?",
        "ask.day_slot": "எந்த நாள் மற்றும் நேரம் வசதி: காலை, மதியம் அல்லது மாலை?",
        "ask.day": "எந்த நாள் வசதி? {options} அன்று டெலிவரி செய்யலாம்.",
        "ask.slot": "{date} அன்று எந்த நேரம் வசதி: காலை, மதியம் அல்லது மாலை?",
        "readback": "{date}, {slot} நேரத்தை பதிவு செய்யட்டுமா?",
        "date.invalid": "{requested} அன்று டெலிவரி செய்ய முடியாது. {options} அன்று டெலிவரி செய்யலாம். எந்த நாள் வசதி?",
        "clarify.no_proposal": "நிச்சயமாக. எந்த நாள் மற்றும் நேரம் வசதி: காலை, மதியம் அல்லது மாலை?",
        "clarify.other": "மன்னிக்கவும், புரியவில்லை. எந்த நாள் மற்றும் நேரம் வசதி: காலை, மதியம் அல்லது மாலை?",
        "deny.ask_again": "பரவாயில்லை. உங்களுக்கு எந்த நாள் மற்றும் நேரம் வசதி?",
        "handoff": "இதை எங்கள் டெலிவரி குழுவிடம் ஒப்படைக்கிறேன். அவர்கள் விரைவில் உங்களை தொடர்பு கொள்வார்கள்.",
        "stop.receipt": "சரி, இந்த ஆர்டர் பற்றி மீண்டும் செய்தி அனுப்ப மாட்டோம்.",
        "status.booked": "உங்கள் டெலிவரி {date}, {slot} நேரத்துக்கு பதிவு செய்யப்பட்டுள்ளது. மாற்ற வேண்டுமெனில் புதிய நாள் அல்லது நேரத்தை அனுப்பவும்.",
        "status.review": "எங்கள் டெலிவரி குழு உங்கள் பதிவை சரிபார்த்து தெரிவிக்கும்.",
        "status.pending": "கூரியருடன் உங்கள் பதிவை உறுதி செய்கிறோம், விரைவில் தெரிவிப்போம்.",
        "reattempt.verified": "{date}, {slot} டெலிவரி பதிவு செய்யப்பட்டது.",
        "reattempt.review": "{date}, {slot} கோரிக்கை அனுப்பப்பட்டது, ஆனால் இன்னும் உறுதி செய்ய முடியவில்லை. எங்கள் டெலிவரி குழு சரிபார்த்து தெரிவிக்கும்.",
        "reattempt.rejected": "{date}, {slot} பதிவு செய்ய முடியவில்லை. எங்கள் டெலிவரி குழு வேறு வாய்ப்புடன் தொடர்பு கொள்ளும்.",
    },
}


P4_TEMPLATES: dict[str, dict[str, str]] = {
    "en": {
        "ask.address": "Please share your house or flat number, street, a nearby landmark and the 6-digit PIN.",
        "ask.refused": "Do you recognise this order, and would you still like it delivered?",
        "ask.cod": "Would you like to pay online instead, or should we try delivery again on another day?",
        "address.ask_pin": "Thanks. That PIN doesn't look complete. Please send the 6-digit PIN code.",
        "address.ask_line1": "Please share your house or flat number and street.",
        "address.ask_landmark": "Please share a nearby landmark.",
        "address.pin_unserviceable": "Sorry, we can't deliver to PIN {pin}. Could you share another nearby PIN, or should our delivery team call you?",
        "address.pin_unverified": "I couldn't check that PIN right now, so I haven't changed your address. Our delivery team will verify it and contact you.",
        "address.readback": "Please confirm your new address: {address}. Shall I update it?",
        "address.verified": "Done. Your delivery address is now {address}.",
        "address.review": "We sent your address change, but couldn't confirm it yet. Our delivery team will check and update you.",
        "address.rejected": "We couldn't update the address. Our delivery team will contact you to sort it out.",
        "prepaid.readback": "Shall I switch this order to online payment? After you confirm, you'll receive a payment link.",
        "prepaid.unavailable": "Online payment isn't available for this order. We can try delivery again with cash on delivery. Which day and time suit you?",
        "prepaid.verified": "Done. Your order is switched to online payment. You'll receive a payment link shortly; delivery will follow once it is paid.",
        "prepaid.review": "We requested online payment for your order but couldn't confirm it yet. Our delivery team will check and update you.",
        "prepaid.rejected": "We couldn't switch your order to online payment. Our delivery team will contact you.",
        "refused.not_mine": "Thanks for telling us. Would you like to check at home first, or should we return the order?",
        "rto.readback": "To confirm: you don't want this order and we should return it to the seller? This can't be undone.",
        "rto.verified": "Okay. The order will be returned to the seller and we won't try to deliver it again.",
        "rto.review": "We sent your return request but couldn't confirm it yet. Our delivery team will check.",
        "rto.rejected": "We couldn't process the return. Our delivery team will contact you.",
        "status.done": "That's already done. Is there anything else about this delivery I can help with?",
        "no_promise": "I'm sorry, I can't offer refunds, discounts or free delivery. I can help you get this order delivered.",
        "redirect": "I can only help with this delivery here.",
        "sensitive.warn": "Please don't share OTPs, card numbers or PINs here. We never need them.",
        "close.polite": "I'm sorry for the trouble. I'll stop here. If you need help with this delivery later, just reply here or contact {brand} support.",
    },
    "hinglish": {
        "ask.address": "Kripya ghar/flat number, street, paas ka landmark aur 6-digit PIN bhejiye.",
        "ask.refused": "Kya yeh order aapka hai, aur kya aap ise abhi bhi lena chahenge?",
        "ask.cod": "Kya aap online payment karna chahenge, ya hum kisi aur din dobara delivery try karein?",
        "address.ask_pin": "Shukriya. Yeh PIN poora nahi lag raha. Kripya 6-digit PIN code bhejiye.",
        "address.ask_line1": "Kripya ghar/flat number aur street bhejiye.",
        "address.ask_landmark": "Kripya paas ka koi landmark bhejiye.",
        "address.pin_unserviceable": "Maaf kijiye, PIN {pin} par delivery nahi ho sakti. Kya aap paas ka doosra PIN de sakte hain, ya hamari team aapko call kare?",
        "address.pin_unverified": "Abhi yeh PIN check nahi ho paya, isliye address nahi badla. Hamari delivery team check karke aapse sampark karegi.",
        "address.readback": "Naya address confirm kijiye: {address}. Update kar doon?",
        "address.verified": "Ho gaya. Aapka delivery address ab {address} hai.",
        "address.review": "Address badalne ki request bhej di hai, par abhi confirm nahi ho payi. Hamari team check karke update karegi.",
        "address.rejected": "Address update nahi ho paya. Hamari delivery team aapse sampark karegi.",
        "prepaid.readback": "Kya is order ko online payment par badal doon? Confirm karne ke baad aapko payment link milega.",
        "prepaid.unavailable": "Is order ke liye online payment uplabdh nahi hai. Hum COD ke saath dobara delivery try kar sakte hain. Kaunsa din aur time theek rahega?",
        "prepaid.verified": "Ho gaya. Aapka order online payment par badal diya gaya hai. Aapko jaldi payment link milega; payment ke baad delivery hogi.",
        "prepaid.review": "Online payment ki request bhej di hai, par abhi confirm nahi ho payi. Hamari team check karke update karegi.",
        "prepaid.rejected": "Order online payment par nahi badal paya. Hamari delivery team aapse sampark karegi.",
        "refused.not_mine": "Batane ke liye shukriya. Kya aap pehle ghar par pooch lenge, ya order wapas bhej dein?",
        "rto.readback": "Confirm kijiye: aapko yeh order nahi chahiye aur ise seller ko wapas bhej dein? Yeh badla nahi ja sakta.",
        "rto.verified": "Theek hai. Order seller ko wapas bhej diya jayega aur dobara delivery try nahi hogi.",
        "rto.review": "Wapas bhejne ki request bhej di hai, par abhi confirm nahi ho payi. Hamari team check karegi.",
        "rto.rejected": "Return process nahi ho paya. Hamari delivery team aapse sampark karegi.",
        "status.done": "Yeh ho chuka hai. Is delivery ke baare mein aur kuch madad chahiye?",
        "no_promise": "Maaf kijiye, main refund, discount ya free delivery nahi de sakta. Main aapka order deliver karwane mein madad kar sakta hoon.",
        "redirect": "Main yahan sirf is delivery mein madad kar sakta hoon.",
        "sensitive.warn": "Kripya yahan OTP, card number ya PIN share na karein. Hume inki kabhi zaroorat nahi hoti.",
        "close.polite": "Takleef ke liye maafi. Main yahin rukta hoon. Is delivery mein madad chahiye ho toh yahan reply kijiye ya {brand} support se sampark kijiye.",
    },
    "hi": {
        "ask.address": "कृपया मकान/फ़्लैट नंबर, गली, पास का लैंडमार्क और 6 अंकों का पिन भेजें।",
        "ask.refused": "क्या यह ऑर्डर आपका है, और क्या आप इसे अब भी लेना चाहेंगे?",
        "ask.cod": "क्या आप ऑनलाइन भुगतान करना चाहेंगे, या हम किसी और दिन फिर से डिलीवरी करें?",
        "address.ask_pin": "धन्यवाद। यह पिन पूरा नहीं लग रहा। कृपया 6 अंकों का पिन कोड भेजें।",
        "address.ask_line1": "कृपया मकान/फ़्लैट नंबर और गली बताएं।",
        "address.ask_landmark": "कृपया पास का कोई लैंडमार्क बताएं।",
        "address.pin_unserviceable": "माफ़ कीजिए, पिन {pin} पर डिलीवरी नहीं हो सकती। क्या आप पास का दूसरा पिन दे सकते हैं, या हमारी टीम आपको कॉल करे?",
        "address.pin_unverified": "अभी यह पिन जाँचा नहीं जा सका, इसलिए पता नहीं बदला गया। हमारी डिलीवरी टीम जाँच करके आपसे संपर्क करेगी।",
        "address.readback": "कृपया नया पता पुष्टि करें: {address}। क्या मैं इसे अपडेट कर दूँ?",
        "address.verified": "हो गया। आपका डिलीवरी पता अब {address} है।",
        "address.review": "पता बदलने का अनुरोध भेज दिया गया है, पर अभी पुष्टि नहीं हुई। हमारी टीम जाँच करके बताएगी।",
        "address.rejected": "पता अपडेट नहीं हो पाया। हमारी डिलीवरी टीम आपसे संपर्क करेगी।",
        "prepaid.readback": "क्या मैं इस ऑर्डर को ऑनलाइन भुगतान में बदल दूँ? पुष्टि के बाद आपको भुगतान का लिंक मिलेगा।",
        "prepaid.unavailable": "इस ऑर्डर के लिए ऑनलाइन भुगतान उपलब्ध नहीं है। हम कैश-ऑन-डिलीवरी के साथ फिर से डिलीवरी कर सकते हैं। कौन सा दिन और समय ठीक रहेगा?",
        "prepaid.verified": "हो गया। आपका ऑर्डर ऑनलाइन भुगतान में बदल दिया गया है। आपको जल्द ही भुगतान का लिंक मिलेगा; भुगतान के बाद डिलीवरी होगी।",
        "prepaid.review": "ऑनलाइन भुगतान का अनुरोध भेज दिया गया है, पर अभी पुष्टि नहीं हुई। हमारी टीम जाँच करके बताएगी।",
        "prepaid.rejected": "ऑर्डर ऑनलाइन भुगतान में नहीं बदल पाया। हमारी डिलीवरी टीम आपसे संपर्क करेगी।",
        "refused.not_mine": "बताने के लिए धन्यवाद। क्या आप घर पर पूछना चाहेंगे या ऑर्डर वापस भेजना चाहते हैं?",
        "rto.readback": "पुष्टि करें: आपको यह ऑर्डर नहीं चाहिए और इसे विक्रेता को वापस भेज दें? इसे बदला नहीं जा सकेगा।",
        "rto.verified": "ठीक है। ऑर्डर विक्रेता को वापस भेज दिया जाएगा और दोबारा डिलीवरी नहीं की जाएगी।",
        "rto.review": "वापसी का अनुरोध भेज दिया गया है, पर अभी पुष्टि नहीं हुई। हमारी टीम जाँच करेगी।",
        "rto.rejected": "वापसी नहीं हो पाई। हमारी डिलीवरी टीम आपसे संपर्क करेगी।",
        "status.done": "यह हो चुका है। इस डिलीवरी के बारे में और कोई मदद चाहिए?",
        "no_promise": "माफ़ कीजिए, मैं रिफंड, छूट या मुफ्त डिलीवरी नहीं दे सकता। मैं आपका ऑर्डर डिलीवर करवाने में मदद कर सकता हूँ।",
        "redirect": "मैं यहाँ सिर्फ इस डिलीवरी में मदद कर सकता हूँ।",
        "sensitive.warn": "कृपया यहाँ OTP, कार्ड नंबर या PIN साझा न करें। हमें इनकी कभी ज़रूरत नहीं होती।",
        "close.polite": "असुविधा के लिए खेद है। मैं यहीं रुकता हूँ। इस डिलीवरी में मदद चाहिए तो यहाँ जवाब दें या {brand} सपोर्ट से संपर्क करें।",
    },
    "ta": {
        "ask.address": "வீடு/பிளாட் எண், தெரு, அருகிலுள்ள அடையாளம் மற்றும் 6 இலக்க பின்கோடு அனுப்பவும்.",
        "ask.refused": "இந்த ஆர்டர் உங்களுடையதா, இன்னும் பெற விரும்புகிறீர்களா?",
        "ask.cod": "ஆன்லைனில் செலுத்த விரும்புகிறீர்களா, அல்லது வேறு நாளில் மீண்டும் டெலிவரி செய்யலாமா?",
        "address.ask_pin": "நன்றி. இந்த பின்கோடு முழுமையாக இல்லை. 6 இலக்க பின்கோடு அனுப்பவும்.",
        "address.ask_line1": "வீடு/பிளாட் எண் மற்றும் தெருவை அனுப்பவும்.",
        "address.ask_landmark": "அருகிலுள்ள ஒரு அடையாளத்தை அனுப்பவும்.",
        "address.pin_unserviceable": "மன்னிக்கவும், பின்கோடு {pin}க்கு டெலிவரி செய்ய முடியாது. அருகிலுள்ள வேறு பின்கோடு தர முடியுமா, அல்லது எங்கள் குழு உங்களை அழைக்கட்டுமா?",
        "address.pin_unverified": "இப்போது இந்த பின்கோடை சரிபார்க்க முடியவில்லை, எனவே முகவரி மாற்றப்படவில்லை. எங்கள் டெலிவரி குழு சரிபார்த்து தொடர்பு கொள்ளும்.",
        "address.readback": "புதிய முகவரியை உறுதி செய்யவும்: {address}. இதை புதுப்பிக்கட்டுமா?",
        "address.verified": "முடிந்தது. உங்கள் டெலிவரி முகவரி இப்போது {address}.",
        "address.review": "முகவரி மாற்ற கோரிக்கை அனுப்பப்பட்டது, ஆனால் இன்னும் உறுதி செய்ய முடியவில்லை. எங்கள் குழு சரிபார்த்து தெரிவிக்கும்.",
        "address.rejected": "முகவரியை புதுப்பிக்க முடியவில்லை. எங்கள் டெலிவரி குழு தொடர்பு கொள்ளும்.",
        "prepaid.readback": "ஆன்லைன் கட்டண முறைக்கு மாற்றலாமா? உறுதி செய்த பிறகு பணம் செலுத்துவதற்கான இணைப்பு அனுப்பப்படும்.",
        "prepaid.unavailable": "இந்த ஆர்டருக்கு ஆன்லைன் கட்டணம் கிடைக்காது. கேஷ்-ஆன்-டெலிவரியுடன் மீண்டும் டெலிவரி செய்யலாம். எந்த நாள் மற்றும் நேரம் வசதி?",
        "prepaid.verified": "முடிந்தது. உங்கள் ஆர்டர் ஆன்லைன் கட்டணத்திற்கு மாற்றப்பட்டது. விரைவில் பணம் செலுத்தும் இணைப்பு வரும்; பணம் செலுத்திய பிறகு டெலிவரி செய்யப்படும்.",
        "prepaid.review": "ஆன்லைன் கட்டண கோரிக்கை அனுப்பப்பட்டது, ஆனால் இன்னும் உறுதி செய்ய முடியவில்லை. எங்கள் குழு சரிபார்த்து தெரிவிக்கும்.",
        "prepaid.rejected": "ஆன்லைன் கட்டணத்திற்கு மாற்ற முடியவில்லை. எங்கள் டெலிவரி குழு தொடர்பு கொள்ளும்.",
        "refused.not_mine": "தெரிவித்ததற்கு நன்றி. முதலில் வீட்டில் கேட்டுப் பார்க்கிறீர்களா, அல்லது ஆர்டரை திருப்பி அனுப்பலாமா?",
        "rto.readback": "உறுதி செய்யவும்: இந்த ஆர்டர் வேண்டாம், விற்பனையாளருக்கு திருப்பி அனுப்பலாமா? இதை மாற்ற முடியாது.",
        "rto.verified": "சரி. ஆர்டர் விற்பனையாளருக்கு திருப்பி அனுப்பப்படும், மீண்டும் டெலிவரி முயற்சி இருக்காது.",
        "rto.review": "திருப்பி அனுப்பும் கோரிக்கை அனுப்பப்பட்டது, ஆனால் இன்னும் உறுதி செய்ய முடியவில்லை. எங்கள் குழு சரிபார்க்கும்.",
        "rto.rejected": "திருப்பி அனுப்ப முடியவில்லை. எங்கள் டெலிவரி குழு தொடர்பு கொள்ளும்.",
        "status.done": "அது ஏற்கனவே முடிந்தது. இந்த டெலிவரி பற்றி வேறு உதவி வேண்டுமா?",
        "no_promise": "மன்னிக்கவும், பணத்திருப்பம், தள்ளுபடி அல்லது இலவச டெலிவரி வழங்க முடியாது. உங்கள் ஆர்டரை டெலிவரி செய்ய உதவ முடியும்.",
        "redirect": "இங்கே இந்த டெலிவரிக்கு மட்டுமே உதவ முடியும்.",
        "sensitive.warn": "தயவுசெய்து OTP, கார்டு எண் அல்லது PIN இங்கே பகிர வேண்டாம். எங்களுக்கு அவை ஒருபோதும் தேவையில்லை.",
        "close.polite": "சிரமத்திற்கு மன்னிக்கவும். இங்கே நிறுத்துகிறேன். இந்த டெலிவரிக்கு உதவி தேவைப்பட்டால் இங்கே பதில் அனுப்பவும் அல்லது {brand} உதவி மையத்தை தொடர்பு கொள்ளவும்.",
    },
}
P4_TEMPLATES["en"]["reminder.prefix"] = "Just checking in from {brand} about order {awb}."
P4_TEMPLATES["hinglish"]["reminder.prefix"] = "{brand} se ek reminder, order {awb} ke baare mein."
P4_TEMPLATES["hi"]["reminder.prefix"] = "{brand} की ओर से ऑर्डर {awb} के बारे में एक याद दिलाना।"
P4_TEMPLATES["ta"]["reminder.prefix"] = "ஆர்டர் {awb} பற்றி {brand} சார்பாக ஒரு நினைவூட்டல்."
P4_TEMPLATES["en"].update({
    "refused.not_mine": "Thanks for telling us. Shall we return this order to the seller? Reply yes to return it, or tell us if someone at home ordered it and you'd like it delivered.",
    "close.refusal": "Understood, sorry for the trouble. We won't try to deliver it again for now. If you change your mind, reply here and we'll help, or contact {brand} support.",
})
P4_TEMPLATES["hinglish"].update({
    "refused.not_mine": "Batane ke liye shukriya. Kya hum yeh order seller ko wapas bhej dein? Wapas bhejne ke liye haan likhiye, ya batayiye agar ghar par kisi ne order kiya hai aur aap delivery chahte hain.",
    "close.refusal": "Samajh gaye, takleef ke liye maafi. Abhi hum dobara delivery try nahi karenge. Mann badle toh yahan reply kijiye, ya {brand} support se sampark kijiye.",
})
P4_TEMPLATES["hi"].update({
    "refused.not_mine": "बताने के लिए धन्यवाद। क्या हम यह ऑर्डर विक्रेता को वापस भेज दें? वापस भेजने के लिए हाँ लिखें, या बताएं अगर घर पर किसी ने ऑर्डर किया है और आप डिलीवरी चाहते हैं।",
    "close.refusal": "समझ गए, असुविधा के लिए खेद है। अभी हम दोबारा डिलीवरी की कोशिश नहीं करेंगे। मन बदले तो यहाँ जवाब दें, या {brand} सपोर्ट से संपर्क करें।",
})
P4_TEMPLATES["ta"].update({
    "refused.not_mine": "தெரிவித்ததற்கு நன்றி. இந்த ஆர்டரை விற்பனையாளருக்கு திருப்பி அனுப்பலாமா? திருப்பி அனுப்ப ஆம் என்று பதிலளிக்கவும், அல்லது வீட்டில் யாராவது ஆர்டர் செய்திருந்தால் டெலிவரி வேண்டுமென தெரிவிக்கவும்.",
    "close.refusal": "புரிந்தது, சிரமத்திற்கு மன்னிக்கவும். இப்போதைக்கு மீண்டும் டெலிவரி முயற்சி செய்ய மாட்டோம். மனம் மாறினால் இங்கே பதில் அனுப்பவும், அல்லது {brand} உதவி மையத்தை தொடர்பு கொள்ளவும்.",
})
# Consent withheld: the read-back stays pending and unchanged. These never claim that anything was done.
CONSENT_TEMPLATES: dict[str, dict[str, str]] = {
    "en": {
        "consent.hold": "No problem, take your time. Nothing has been changed yet. Reply yes when you're ready, or tell me what to change.",
        "consent.conditional": "I can't add conditions to this request, so nothing has been changed yet. Reply yes to go ahead as it is, or tell me what to change.",
        "consent.question": "Nothing has been changed yet. Here is what I'll do once you reply yes:",
        "consent.clarify": "Just to be sure, please reply yes or no.",
    },
    "hinglish": {
        "consent.hold": "Koi baat nahi, aaram se. Abhi kuch change nahi hua hai. Taiyaar hon toh haan likhiye, ya batayiye kya badalna hai.",
        "consent.conditional": "Is request mein main shart nahi jod sakta, isliye abhi kuch change nahi hua. Aise hi aage badhna ho toh haan likhiye, ya batayiye kya badalna hai.",
        "consent.question": "Abhi kuch change nahi hua hai. Aapke haan kehne par main yeh karunga:",
        "consent.clarify": "Pakka karne ke liye, kripya haan ya nahi likhiye.",
    },
    "hi": {
        "consent.hold": "कोई बात नहीं, आराम से। अभी कुछ नहीं बदला गया है। तैयार हों तो हाँ लिखें, या बताएं क्या बदलना है।",
        "consent.conditional": "मैं इस अनुरोध में शर्त नहीं जोड़ सकता, इसलिए अभी कुछ नहीं बदला गया है। ऐसे ही आगे बढ़ना हो तो हाँ लिखें, या बताएं क्या बदलना है।",
        "consent.question": "अभी कुछ नहीं बदला गया है। आपके हाँ कहने पर मैं यह करूँगा:",
        "consent.clarify": "पक्का करने के लिए, कृपया हाँ या नहीं लिखें।",
    },
    "ta": {
        "consent.hold": "பரவாயில்லை, நேரம் எடுத்துக்கொள்ளுங்கள். இன்னும் எதுவும் மாற்றப்படவில்லை. தயாரானதும் ஆம் என்று பதிலளிக்கவும், அல்லது என்ன மாற்ற வேண்டும் என்று சொல்லுங்கள்.",
        "consent.conditional": "இந்த கோரிக்கையில் நிபந்தனைகளைச் சேர்க்க முடியாது, எனவே இன்னும் எதுவும் மாற்றப்படவில்லை. இப்படியே தொடர ஆம் என்று பதிலளிக்கவும், அல்லது என்ன மாற்ற வேண்டும் என்று சொல்லுங்கள்.",
        "consent.question": "இன்னும் எதுவும் மாற்றப்படவில்லை. நீங்கள் ஆம் என்றதும் இதைச் செய்வேன்:",
        "consent.clarify": "உறுதிப்படுத்த, தயவுசெய்து ஆம் அல்லது இல்லை என்று பதிலளிக்கவும்.",
    },
}
for _lang, _extra in P4_TEMPLATES.items():
    TEMPLATES[_lang].update(_extra)
for _lang, _extra in CONSENT_TEMPLATES.items():
    TEMPLATES[_lang].update(_extra)


TONES = ("friendly", "formal")
# Formal variants of the brand-voice messages only. Outcome, consent and safety messages are identical for
# every brand. First drafts: Hindi and Tamil need native review like the rest.
FORMAL: dict[str, dict[str, str]] = {
    "en": {
        "opening.schedule": "Dear customer, this is {brand}. We were unable to deliver your order {awb}. Please let us know a convenient day and time: morning, afternoon or evening.",
        "opening.address": "Dear customer, this is {brand}. Your order {awb} could not be delivered because of an address issue. Kindly share your house or flat number, street, a nearby landmark and the 6-digit PIN.",
        "opening.refused": "Dear customer, this is {brand}. The courier recorded that order {awb} was declined. Could you please confirm whether you recognise this order and would still like it delivered?",
        "opening.cod": "Dear customer, this is {brand}. We could not deliver your cash-on-delivery order {awb}. Would you prefer to pay online, or should we attempt delivery again later?",
        "reminder.prefix": "A gentle reminder from {brand} regarding order {awb}.",
        "close.polite": "We apologise for the inconvenience and will end this conversation here. For further assistance with this delivery, please reply here or contact {brand} support.",
        "close.refusal": "Thank you for letting us know. We will not attempt delivery again for now. Should you change your mind, please reply here or contact {brand} support.",
    },
    "hinglish": {
        "opening.schedule": "Namaskar, {brand} ki taraf se. Aapka order {awb} deliver nahi ho saka. Kripya suvidhajanak din aur samay batayein: subah, dopahar ya shaam.",
        "opening.address": "Namaskar, {brand} ki taraf se. Pate ki samasya ke kaaran aapka order {awb} deliver nahi ho saka. Kripya ghar/flat number, street, paas ka landmark aur 6-digit PIN bhejein.",
        "opening.refused": "Namaskar, {brand} ki taraf se. Courier ke anusaar order {awb} lene se mana kiya gaya tha. Kripya batayein, kya yeh order aapka hai aur kya aap ise abhi bhi lena chahenge?",
        "opening.cod": "Namaskar, {brand} ki taraf se. Aapka cash-on-delivery order {awb} deliver nahi ho saka. Kya aap online bhugtan karna pasand karenge, ya hum baad mein dobara prayas karein?",
        "reminder.prefix": "{brand} ki taraf se order {awb} ke sambandh mein ek vinamra smaran.",
        "close.polite": "Asuvidha ke liye kshama chahte hain. Hum yeh baatcheet yahin samaapt karte hain. Is delivery mein sahayata ke liye yahan reply karein ya {brand} support se sampark karein.",
        "close.refusal": "Batane ke liye dhanyavaad. Abhi hum dobara delivery ka prayas nahi karenge. Vichar badle toh yahan reply karein ya {brand} support se sampark karein.",
    },
    "hi": {
        "opening.schedule": "नमस्कार, {brand} की ओर से। आपका ऑर्डर {awb} डिलीवर नहीं हो सका। कृपया सुविधाजनक दिन और समय बताएं: सुबह, दोपहर या शाम।",
        "opening.address": "नमस्कार, {brand} की ओर से। पते की समस्या के कारण आपका ऑर्डर {awb} डिलीवर नहीं हो सका। कृपया मकान/फ़्लैट नंबर, गली, पास का लैंडमार्क और 6 अंकों का पिन भेजें।",
        "opening.refused": "नमस्कार, {brand} की ओर से। कूरियर के अनुसार ऑर्डर {awb} लेने से मना किया गया था। कृपया बताएं, क्या यह ऑर्डर आपका है और क्या आप इसे अब भी लेना चाहेंगे?",
        "opening.cod": "नमस्कार, {brand} की ओर से। आपका कैश-ऑन-डिलीवरी ऑर्डर {awb} डिलीवर नहीं हो सका। क्या आप ऑनलाइन भुगतान करना पसंद करेंगे, या हम बाद में पुनः प्रयास करें?",
        "reminder.prefix": "{brand} की ओर से ऑर्डर {awb} के संबंध में एक विनम्र स्मरण।",
        "close.polite": "असुविधा के लिए क्षमा चाहते हैं। हम यह बातचीत यहीं समाप्त करते हैं। इस डिलीवरी में सहायता के लिए यहाँ उत्तर दें या {brand} सपोर्ट से संपर्क करें।",
        "close.refusal": "सूचित करने के लिए धन्यवाद। अभी हम पुनः डिलीवरी का प्रयास नहीं करेंगे। विचार बदलें तो यहाँ उत्तर दें या {brand} सपोर्ट से संपर्क करें।",
    },
    "ta": {
        "opening.schedule": "வணக்கம், {brand} சார்பாக தொடர்பு கொள்கிறோம். உங்கள் ஆர்டர் {awb} டெலிவரி செய்ய இயலவில்லை. தயவுசெய்து வசதியான நாள் மற்றும் நேரத்தை தெரிவிக்கவும்: காலை, மதியம் அல்லது மாலை.",
        "opening.address": "வணக்கம், {brand} சார்பாக தொடர்பு கொள்கிறோம். முகவரி சிக்கலால் உங்கள் ஆர்டர் {awb} டெலிவரி செய்ய இயலவில்லை. தயவுசெய்து வீடு/பிளாட் எண், தெரு, அருகிலுள்ள அடையாளம் மற்றும் 6 இலக்க பின்கோடு அனுப்பவும்.",
        "opening.refused": "வணக்கம், {brand} சார்பாக தொடர்பு கொள்கிறோம். ஆர்டர் {awb} மறுக்கப்பட்டதாக கூரியர் பதிவு செய்துள்ளார். இந்த ஆர்டர் உங்களுடையதா, இன்னும் பெற விரும்புகிறீர்களா என்று தயவுசெய்து உறுதிப்படுத்தவும்.",
        "opening.cod": "வணக்கம், {brand} சார்பாக தொடர்பு கொள்கிறோம். உங்கள் கேஷ்-ஆன்-டெலிவரி ஆர்டர் {awb} டெலிவரி செய்ய இயலவில்லை. ஆன்லைனில் செலுத்த விரும்புகிறீர்களா, அல்லது பிறகு மீண்டும் முயற்சிக்கலாமா?",
        "reminder.prefix": "ஆர்டர் {awb} தொடர்பாக {brand} சார்பாக ஒரு அன்பான நினைவூட்டல்.",
        "close.polite": "ஏற்பட்ட சிரமத்திற்கு வருந்துகிறோம். இந்த உரையாடலை இங்கே முடிக்கிறோம். இந்த டெலிவரி தொடர்பான உதவிக்கு இங்கே பதில் அனுப்பவும் அல்லது {brand} உதவி மையத்தை தொடர்பு கொள்ளவும்.",
        "close.refusal": "தெரிவித்ததற்கு நன்றி. இப்போதைக்கு மீண்டும் டெலிவரி முயற்சி செய்ய மாட்டோம். மனம் மாறினால் இங்கே பதில் அனுப்பவும் அல்லது {brand} உதவி மையத்தை தொடர்பு கொள்ளவும்.",
    },
}


def _script(lang: str) -> str:
    return lang if lang in ("hi", "ta") else "en"


def format_date(d: date, lang: str) -> str:
    s = _script(lang)
    if s == "ta":
        return f"{MONTHS[s][d.month - 1]} {d.day}, {WEEKDAYS[s][d.weekday()]}"
    return f"{d.day} {MONTHS[s][d.month - 1]}, {WEEKDAYS[s][d.weekday()]}"


def format_options(dates: list[date], lang: str) -> str:
    return ", ".join(format_date(d, lang) for d in dates)


def slot_name(slot: str, lang: str) -> str:
    return SLOT_NAMES[_script(lang)][slot]


def render(kind: str, language: str | None, *, booking_date: date | None = None, slot: str | None = None,
           tone: str | None = None, **params: Any) -> tuple[str, str]:
    """Return (language_used, text). ``tone`` changes brand-voice messages only (see FORMAL)."""
    lang = language if language in TEMPLATES and kind in TEMPLATES[language] else "en"
    template = (FORMAL.get(lang, {}).get(kind) if tone == "formal" else None) or TEMPLATES[lang][kind]
    values: dict[str, Any] = dict(params)
    if booking_date is not None:
        values.update(date=format_date(booking_date, lang), day=booking_date.day,
                      month=MONTHS[_script(lang)][booking_date.month - 1])
    if slot is not None:
        values["slot"] = slot_name(slot, lang)
    return lang, template.format(**values)
