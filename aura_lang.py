"""aura_lang.py - Hindi / English / mixed, by command.

Say "speak in Hindi" (or "हिंदी में बोलो", "Hindi mein baat karo"), "speak in English", or "talk in both" (mirrors whichever language you use).
  * listening : Deepgram Nova-3 switches to Hindi ("hi") or multilingual ("multi"), English stays en-IN
  * replying  : the model is told which language to use; Hindi is always written in Devanagari so the voice pronounces it properly
  * voice     : a Hindi neural voice (hi-IN-SwaraNeural, female) is chosen automatically for Devanagari text
  * commands  : Hindi and Hinglish commands ("क्रोम खोलो", "chrome kholo", "आवाज़ बढ़ाओ") are turned into English commands for the router
  * emotion   : Hindi feelings (वाह!, अरे!, माफ़ करना, हम्म...) change rate / pitch / volume just like the English ones
"""
import os
import re

import aura_config as cfg

HI_VOICE = os.getenv("AURA_HI_VOICE", "hi-IN-SwaraNeural")
HI_VOICE_ALT = "hi-IN-MadhurNeural"
_DEVA = re.compile(r"[\u0900-\u097F]")
_MODE = {"v": (cfg._S.get("lang_mode") if hasattr(cfg, "_S") else None) or os.getenv("AURA_LANG", "auto")}   # auto = reply in the language you spoke
if _MODE["v"] not in ("en", "hi", "auto"):
    _MODE["v"] = "auto"
HI_MODEL = os.getenv("AURA_HI_MODEL", "llama-3.3-70b-versatile")      # the small 8B model writes poor Hindi; the 70B one is far better
_last = {"user": "en"}                                      # language of the user's latest sentence (auto mode)


# ------------------------------------------------------------------ state
def mode():
    return _MODE["v"]


def set_mode(m):
    _MODE["v"] = m if m in ("en", "hi", "auto") else "auto"
    try:
        cfg.save_setting("lang_mode", _MODE["v"])
    except Exception:
        pass
    return _MODE["v"]


def stt_code():
    """Deepgram language for the current mode."""
    return {"hi": os.getenv("DEEPGRAM_LANG_HI", "hi"), "auto": os.getenv("DEEPGRAM_LANG_AUTO", "multi")}.get(_MODE["v"], os.getenv("DEEPGRAM_LANG", "en-IN"))


def has_deva(t):
    return bool(_DEVA.search(t or ""))


def deva_ratio(t):
    letters = [c for c in (t or "") if c.isalpha() or "\u0900" <= c <= "\u097F"]
    return (sum(1 for c in letters if "\u0900" <= c <= "\u097F") / len(letters)) if letters else 0.0


_ROMAN_HI = set("""kholo khol band karo kar do dena batao bata bolo bol suno sun dikhao dikha chalao chala bajao baja rokdo ruko hatao mitao
kya hai hain nahi nahin haan han mujhe mera meri mere tum aap apna kaise kaisa kaisi kyun kyu kab kahan kitna kitne abhi aaj kal
acha accha thik theek bahut bohot yaar bhai dost dhundo dhoondo bhejo bhej likho padho paDho samjhao hindi mein me ko se par ke ka ki
sab sabko jaldi dheere zyada kam bada chota naya purana wala wali tha thi ho hoga hogi raha rahi karna karni chahiye chahta chahti""".split())


def is_hinglish(t):
    w = re.findall(r"[a-z]+", (t or "").lower())
    return sum(1 for x in w if x in _ROMAN_HI) >= 2


def user_lang(text):
    """'hi' if the sentence is Hindi (Devanagari or Roman-script Hindi), else 'en'."""
    return "hi" if has_deva(text) or is_hinglish(text) else "en"


def note_user(text):
    _last["user"] = user_lang(text)


def reply_lang(text=""):
    m = _MODE["v"]
    if m == "auto":
        return user_lang(text) if text else _last["user"]
    return m


def tail_directive(lang):
    if lang != "hi":
        return "reply language: English (the user is speaking English now)." if _MODE["v"] == "auto" else ""
    return ("REPLY LANGUAGE: Hindi in Devanagari script (app names / tech words may stay in English letters). You are a young woman talking to your close friend. "
            "Write EXACTLY how a friend talks on WhatsApp voice notes: everyday spoken Hindi, mixing common English words the way Indians really do (टाइम, फ़ोन, प्लान, ऐप, बैटरी, पक्का, एक्चुअली) "
            "instead of heavy Sanskrit words (say 'दिक्कत' not 'समस्या', 'ज़रूरी' not 'आवश्यक', 'बताओ' not 'कृपया बताएँ', 'मदद' not 'सहायता'). Use 'तुम', never 'आप' unless he is formal. "
            "Feminine forms (करती हूँ, देखती हूँ, गई, रही). Short sentences, 'ना', 'यार', 'अच्छा', 'हम्म', 'अरे वाह!', 'ओहो', 'ओह नो', 'सच में?' for feeling; end sentences with । ! or ?. "
            "Examples of the voice: 'अरे वाह, ये तो कमाल हो गया! बताओ अब क्या करना है?' / 'हम्म... रुको, देखती हूँ ज़रा।' / 'ओह नो, मुझसे नहीं हो पाया। एक बार फिर कोशिश करूँ?' / "
            "'चिंता मत करो ना, मैं हूँ यहाँ। पहले थोड़ा पानी पी लो।' List items = short complete sentences. Digits for numbers.")


# ------------------------------------------------------------------ language switch commands
_HI_WORDS = r"(?:hindi|हिंदी|हिन्दी|हिंदि)"
_EN_WORDS = r"(?:english|इंग्लिश|अंग्रेज़ी|अंग्रेजी|इंग्लिश)"
_SW_HI = re.compile(r"(?:\b(?:speak|talk|reply|answer|respond|switch|change|go|bol|bolo|baat|baat karo|karo)\b.*\b" + _HI_WORDS + r"\b|\b" + _HI_WORDS +
                    r"\b.*\b(?:mein|me|main|mode|bolo|bol|baat|karo|speak|talk|please|only|on)\b|" + _HI_WORDS + r"\s*(?:में|मे|मोड|बोलो|बात|चालू|ऑन)|"
                    r"(?:बोलो|बात करो|जवाब दो|बताओ)\s*" + _HI_WORDS + r"|^\s*" + _HI_WORDS + r"\s*[.!]*\s*$)", re.I)
_SW_EN = re.compile(r"(?:\b(?:speak|talk|reply|answer|respond|switch|change|go|back|bol|bolo|baat)\b.*\b" + _EN_WORDS + r"\b|\b" + _EN_WORDS +
                    r"\b.*\b(?:mein|me|main|mode|bolo|bol|baat|karo|speak|talk|please|only|on)\b|" + _EN_WORDS + r"\s*(?:में|मे|मोड|बोलो|बात|ऑन)|"
                    r"(?:बोलो|बात करो|जवाब दो|बताओ)\s*" + _EN_WORDS + r"|^\s*" + _EN_WORDS + r"\s*[.!]*\s*$)", re.I)
_SW_AUTO = re.compile(r"\b(?:both languages|hinglish|mix(?:ed)? (?:of )?(?:hindi|languages)|hindi and english|english and hindi|auto language|any language|"
                      r"jis language|jis bhasha|same language|my language|mirror my language)\b|हिंग्लिश|दोनों भाषा|जिस भाषा|दोनों भाषाओं", re.I)


def detect_switch(text):
    """-> 'hi' | 'en' | 'auto' | None. Only short sentences count, so 'translate this to Hindi' is not a mode switch."""
    t = (text or "").strip()
    if not t or len(t.split()) > 9:
        return None
    if re.search(r"\b(?:translate|meaning|what is|spell|write|type|search|play|open|mean)\b", t, re.I):
        return None
    if _SW_AUTO.search(t):
        return "auto"
    a, b = _SW_HI.search(t), _SW_EN.search(t)
    if a and not b:
        return "hi"
    if b and not a:
        return "en"
    return None


def switch_reply(m):
    return {"hi": "ठीक है! अब से मैं हिंदी में बात करूँगी।",
            "en": "Okay! Back to English.",
            "auto": "Okay! I'll talk in whichever language you use. जैसी भाषा में आप बोलोगे, मैं भी वैसी ही बोलूँगी।"}[m]


# ------------------------------------------------------------------ Hindi / Hinglish -> English command text (for the router)
_PHRASES = [                                   # multi-word first
    (r"आवाज़ बढ़ा(?:ओ|इए|दो)|आवाज बढ़ा(?:ओ|इए|दो)|volume badha(?:o|do)|awaaz badha(?:o|do)|awaz badhao", "volume up"),
    (r"आवाज़ (?:कम|घटा)(?:ओ| करो|इए|दो)|आवाज (?:कम|घटा)(?:ओ| करो|इए|दो)|volume kam kar(?:o|do)|awaaz kam kar(?:o|do)|awaz kam karo", "volume down"),
    (r"आवाज़ बंद|आवाज बंद|म्यूट कर(?:ो|दो)|mute kar(?:o|do)", "mute"),
    (r"स्क्रीन पर क्या है|स्क्रीन में क्या है|screen pe kya hai|screen par kya hai", "what is on my screen"),
    (r"क्या समय हुआ है|समय क्या है|टाइम क्या हुआ है|time kya hua hai|time kya hai|samay kya hai", "what time is it"),
    (r"आज का मौसम|मौसम कैसा है|mausam kaisa hai|aaj ka mausam", "weather today"),
    (r"(?:आज की|ताज़ा|ताजा) (?:खबरें|ख़बरें|खबर|न्यूज़)|aaj ki khabar|latest khabar", "news"),
    (r"(?:आज|कल) (?:मेरी )?(?:कौन सी )?क्लास|aaj meri class|kal meri class", None),
    (r"पूरा (?:पढ़|पढ)(?:ो|कर सुनाओ| कर सुनाओ|कर)|पूरा सुनाओ|pura padho|poora padho|puri padho|read it all|read all of it", "read it all"),
    (r"आगे (?:बताओ|बोलो|पढ़ो|चलो)|aage batao|aage bolo|go on", "go on"),
    (r"जंक फ़ाइल(?:ें|े)?|junk files?", "junk files"),
    (r"फालतू|बेकार|अनावश्यक|ग़ैर-ज़रूरी|गैर ज़रूरी|गैर जरूरी|faltu|bekar|bekaar", "unnecessary"),
    (r"साफ़ कर(?:ो|दो)|साफ कर(?:ो|दो)|saaf kar(?:o|do)|saf kar(?:o|do)", "clean"),
    (r"डिलीट कर(?:ो|दो)|मिटा(?:ओ| दो|दो)|हटा(?:ओ| दो|दो)|delete kar(?:o|do)|mita(?:o| do)|hata(?:o| do)", "delete"),
    (r"वापस (?:लाओ|करो|कर दो)|पहले जैसा कर(?:ो|दो)|wapas (?:lao|karo|kar do)", "undo"),
    (r"बंद कर(?:ो|दो|ना)|band kar(?:o|do|na)", "close"),
    (r"खोल(?:ो| दो|दो|िए|ना)|kholo|khol do|khol dena|open karo|ओपन कर(?:ो|दो)", "open"),
    (r"(?:चला|बजा)(?:ओ| दो|दो|इए)|chalao|chala do|bajao|baja do|play karo|प्ले कर(?:ो|दो)", "play"),
    (r"(?:सर्च|खोज|ढूंढ|ढूँढ)(?: कर(?:ो|दो)|ो| लो)|search karo|dhundo|dhoondo|khojo|ढूंढो", "search"),
    (r"(?:भेज)(?:ो| दो|दो)|bhejo|bhej do|send karo|सेंड कर(?:ो|दो)", "send"),
    (r"दिखा(?:ओ| दो|दो)|dikhao|dikha do", "show"),
    (r"रोक(?: दो|दो|ो)|रुक(?:ो| जाओ)|rok do|ruko|stop karo", "stop"),
    (r"बढ़ा(?:ओ|दो| दो)|badha(?:o|do)", "up"),
    (r"(?:घटा|कम कर)(?:ओ|दो| दो|ो)|ghata(?:o|do)|kam kar(?:o|do)", "down"),
]
_WORDS = {
    "क्रोम": "chrome", "यूट्यूब": "youtube", "यूट्यूब": "youtube", "यूट्यूब": "youtube", "गूगल": "google", "व्हाट्सएप": "whatsapp", "वाट्सएप": "whatsapp",
    "व्हाट्सऐप": "whatsapp", "व्हाट्सअप": "whatsapp", "जीमेल": "gmail", "स्पॉटिफाई": "spotify", "नोटपैड": "notepad", "कैलकुलेटर": "calculator",
    "कैमरा": "camera", "सेटिंग्स": "settings", "सेटिंग": "settings", "एक्सेल": "excel", "वर्ड": "word", "पावरपॉइंट": "powerpoint", "टेलीग्राम": "telegram",
    "इंस्टाग्राम": "instagram", "फेसबुक": "facebook", "नेटफ्लिक्स": "netflix", "डिस्कॉर्ड": "discord", "ज़ूम": "zoom", "जूम": "zoom", "विंडोज": "windows",
    "वीएस कोड": "vs code", "वीएसकोड": "vscode", "ब्राउज़र": "browser", "ब्राउजर": "browser", "एज": "edge", "फाइल्स": "files", "फ़ाइल्स": "files",
    "फाइल": "file", "फ़ाइल": "file", "फोल्डर": "folder", "फ़ोल्डर": "folder", "फोटो": "photos", "फ़ोटो": "photos", "फोटोज": "photos", "तस्वीरें": "photos",
    "तस्वीर": "photo", "वीडियो": "videos", "वीडियोज": "videos", "डाउनलोड्स": "downloads", "डाउनलोड": "downloads", "डेस्कटॉप": "desktop", "डॉक्यूमेंट्स": "documents",
    "स्क्रीनशॉट": "screenshots", "स्क्रीनशॉट्स": "screenshots", "डुप्लीकेट": "duplicate", "डुप्लिकेट": "duplicate", "स्टोरेज": "storage", "स्पेस": "space",
    "ओपन": "open", "क्लोज": "close", "प्ले": "play", "सर्च": "search", "वॉल्यूम": "volume", "वोल्यूम": "volume", "म्यूट": "mute", "टाइमर": "timer",
    "अलार्म": "alarm", "मैसेज": "message", "मेसेज": "message", "मेल": "mail", "ईमेल": "email", "कॉल": "call", "म्यूजिक": "music", "म्यूज़िक": "music", "गाना": "song",
    "गाने": "songs", "मौसम": "weather", "खबर": "news", "खबरें": "news", "समाचार": "news", "कैलेंडर": "calendar", "टाइमटेबल": "timetable", "टाइम": "time",
    "स्क्रीन": "screen", "बैटरी": "battery", "ब्राइटनेस": "brightness", "वाईफाई": "wifi", "वाई-फाई": "wifi", "ब्लूटूथ": "bluetooth", "शटडाउन": "shutdown",
    "रिस्टार्ट": "restart", "लॉक": "lock", "स्क्रीनशॉट लो": "take a screenshot", "कॉपी": "copy", "पेस्ट": "paste", "सेव": "save", "अंडू": "undo", "अंडो": "undo",
    "हाँ": "yes", "हां": "yes", "जी": "", "जी हाँ": "yes", "ठीक है": "yes", "नहीं": "no", "ना": "no", "रद्द": "cancel", "कैंसल": "cancel", "रुको": "stop",
    "मेरा": "my", "मेरी": "my", "मेरे": "my", "मेरो": "my", "सारे": "all", "सारी": "all", "सब": "all", "और": "and", "फिर": "and", "पर": "on", "से": "from",
    "में": "in", "का": "", "की": "", "के": "", "को": "", "कृपया": "", "प्लीज": "", "ज़रा": "", "जरा": "", "अब": "", "तुम": "", "आप": "", "ज़रूर": "", "जरूर": "",
    "आज": "today", "कल": "tomorrow", "पुराने": "old", "पुरानी": "old", "पुराना": "old", "बड़ी": "large", "बड़े": "large", "बड़ा": "large", "अच्छा": "",
    "मुझे": "", "दिखाओ": "show", "बताओ": "tell me", "क्या": "", "है": "", "कैसा": "", "कैसी": "", "कैसे": "", "हैं": "", "कितना": "how much", "कितनी": "how much", "कौन": "who", "कहाँ": "where",
    "लाओ": "bring", "सुनाओ": "play", "करो": "", "कर": "", "दो": "", "दीजिए": "", "ऑन": "on", "ऑफ": "off", "चालू": "on", "बंद": "off",
    "ऑरा": "aura", "आरा": "aura", "औरा": "aura", "ओरा": "aura", "ऑउरा": "aura", "आउरा": "aura", "अउरा": "aura",
    # Roman Hinglish
    "ko": "", "ka": "", "ki": "", "ke": "", "se": "from", "par": "on", "pe": "on", "mein": "in", "me": "in", "mujhe": "", "mera": "my", "meri": "my", "mere": "my",
    "sab": "all", "saare": "all", "saari": "all", "faltu": "unnecessary", "purane": "old", "purani": "old", "purana": "old", "bade": "large", "bahut": "", "zara": "", "zaroor": "",
    "kripya": "", "please": "", "haan": "yes", "han": "yes", "nahi": "no", "nahin": "no", "photo": "photos", "video": "videos", "gaana": "song", "gana": "song",
    "awaaz": "volume", "awaz": "volume", "aawaz": "volume", "mausam": "weather", "khabar": "news", "samay": "time", "kya": "", "hai": "", "hain": "", "aur": "and", "phir": "and",
    "batao": "tell me", "bata": "tell me", "dikhao": "show", "chalao": "play", "bajao": "play", "kholo": "open", "band": "close", "karo": "", "kar": "", "do": "", "dena": "", "de": "",
    "ab": "", "tum": "", "aap": "", "aaj": "today", "kal": "tomorrow", "acha": "", "accha": "", "theek": "", "thik": "",
}
_VERBS = ("open", "close", "play", "search", "send", "show", "delete", "clean", "stop", "undo", "tell me", "bring")
_PHRASE_RE = [(re.compile(p, re.I), r) for p, r in _PHRASES if r is not None]


_STRONG = set("kholo khol bajao chalao dikhao batao bhejo dhundo dhoondo hatao mitao badhao ghatao saaf faltu purane purani awaaz awaz mausam khabar likho padho".split())


def looks_hindi_command(text):
    if has_deva(text) or is_hinglish(text):
        return True
    return any(w in _STRONG for w in re.findall(r"[a-z]+", (text or "").lower()))


def to_english(text):
    """Best-effort Hindi/Hinglish -> English command. Returns text unchanged if it isn't Hindi."""
    if not looks_hindi_command(text):
        return text
    t = text.lower().strip().replace("।", " ").replace("\u0964", " ")
    t = re.sub(r"[?!,.;:\"]", " ", t)
    for rx, rep in _PHRASE_RE:
        t = rx.sub(" " + rep + " ", t)
    toks = t.split()
    out = []
    i = 0
    while i < len(toks):
        two = " ".join(toks[i:i + 2])
        if two in _WORDS:
            if _WORDS[two]:
                out.append(_WORDS[two])
            i += 2
            continue
        w = toks[i]
        out.append(_WORDS[w] if w in _WORDS else w)
        i += 1
    out = [w for w in " ".join(out).split() if w]
    out = [w for w in out if w != "aura"] if out[:1] == ["aura"] else out
    # Hindi puts the verb last: "chrome open" -> "open chrome"; "youtube on cats search" -> "search cats on youtube"
    if out:
        if out[-1] == "search" and "on" in out[:-1]:
            k = out.index("on")
            site, query = out[:k], out[k + 1:-1]
            if site and query:
                out = ["search"] + query + ["on"] + site
        elif out[-1] in _VERBS and out[0] not in _VERBS:
            v = out[-1]
            if v == "tell me":
                out = out[:-1]
            else:
                out = [v] + out[:-1]
        elif out[0] == "my" and out[-1] in _VERBS:
            out = [out[-1]] + out[:-1]
    if len(out) >= 3 and out[0] == "volume" and "up" in out:
        out = ["volume", "up"]
    if len(out) >= 3 and out[0] == "volume" and "down" in out:
        out = ["volume", "down"]
    return " ".join(out).strip()


def fix_wake(text):
    """Deepgram Hindi writes the wake word in Devanagari."""
    return re.sub(r"(?<!\S)(?:ऑरा|आरा|औरा|ओरा|ऑउरा|आउरा|अउरा|आऊरा|ऑराह)(?!\S)", "aura", text)


# ------------------------------------------------------------------ voice + emotion
def voice_for(text, default):
    if deva_ratio(text) >= 0.25:
        return HI_VOICE
    return default


_HI_EMO = [
    ("tender", ("मिस", "प्यार", "जान", "ख्याल रखना", "ख़्याल रखना", "शुभ रात्रि", "सो जाओ", "गले", "दिल से", "मेरे दोस्त", "सुकून")),
    ("grave", ("सावधान", "चेतावनी", "ज़रूरी", "जरूरी", "ध्यान दो", "ध्यान रखना", "खतरा", "ख़तरा", "हमेशा के लिए", "वापस नहीं")),
    ("surprised", ("अरे वाह", "सच में", "सच्ची", "क्या बात", "यक़ीन नहीं", "यकीन नहीं", "अरे!", "ओह!")),
    ("excited", ("वाह", "कमाल", "शानदार", "ज़बरदस्त", "जबरदस्त", "बहुत बढ़िया", "मज़ा", "मजा", "हुर्रे", "बधाई", "मुबारक", "यय", "सुपर", "धमाल", "बेहतरीन")),
    ("proud", ("शाबाश", "बहुत अच्छे", "तुमने कर दिखाया", "गर्व", "तुम कर सकते", "हिम्मत रखो", "लगे रहो")),
    ("sad", ("माफ़", "माफ", "सॉरी", "अफ़सोस", "अफसोस", "दुख", "दुःख", "नहीं हो पाया", "नहीं मिला", "नहीं कर पाई", "गड़बड़", "एरर", "ग़लती", "गलती")),
    ("caring", ("चिंता मत", "फ़िक्र मत", "फिक्र मत", "कोई बात नहीं", "आराम करो", "पानी पी", "कुछ खा", "सब ठीक हो जाएगा", "मैं हूँ ना", "मैं हूं ना")),
    ("playful", ("हाहा", "हेहे", "बदमाश", "पागल", "शरारती", "अच्छा जी", "ओहो")),
    ("thinking", ("हम्म", "देखती हूँ", "देखती हूं", "सोचने दो", "एक मिनट", "ज़रा रुको", "ठहरो")),
    ("sure", ("बिल्कुल", "ज़रूर", "जरूर", "पक्का", "अभी करती हूँ", "अभी करती हूं", "हो गया", "कर दिया")),
    ("warm", ("नमस्ते", "सुप्रभात", "शुभ", "धन्यवाद", "शुक्रिया", "स्वागत", "ख़ुशी", "खुशी", "हाय", "हेलो", "हैलो")),
]
_DELTA = {"tender": (-9, 3, -7), "grave": (-8, -4, 2), "surprised": (6, 12, 6), "excited": (9, 7, 6), "proud": (2, 4, 5), "sad": (-10, -5, -8),
          "caring": (-12, -2, -6), "playful": (8, 9, 4), "thinking": (-10, -3, -4), "sure": (5, 1, 3), "warm": (3, 5, 3), "curious": (2, 6, 0), "calm": (0, 0, 0)}


def hi_emotion(text):
    """-> (emotion, rate %, pitch Hz, volume %). The Hindi voice is flat by default, so feelings are pushed harder than in English:
    words (वाह, माफ़ करना, हम्म...), interjections and punctuation (! ? ... ) all move rate, pitch and volume."""
    emo = "calm"
    t = text.strip()
    for name, keys in _HI_EMO:
        if any(k in t for k in keys):
            emo = name
            break
    else:
        if t.endswith(("...", "\u2026")) or t.startswith(("हम्म", "अच्छा...", "ऊँ")):
            emo = "thinking"
        elif "?" in t or re.search(r"(?:क्या|कैसे|कब|कहाँ|कहां|क्यों|कौन|ना\?)", t[-40:]):
            emo = "curious"
        elif t.count("!") >= 1:
            emo = "excited" if len(t) < 70 else "warm"
        elif re.match(r"^(?:अरे|ओह|उफ़|उफ्फ|हाय)", t):
            emo = "surprised"
        elif re.search(r"(?:ना|यार|न)[।.]$", t):
            emo = "warm"
    r, p, v = _DELTA[emo]
    r, p, v = int(r * 1.5), int(p * 1.7), int(v * 1.3)
    if t.count("!") > 1:
        p, v = p + 3, v + 4
    if t.endswith(("...", "\u2026")):
        r -= 6
    if len(t) > 120:
        r -= 4
    h = sum(ord(c) for c in t) % 7 - 3                     # a small stable variation so lines don't sound cloned
    return emo, max(-20, min(18, r + 3 + h)), max(-10, min(14, p + 2 + (h // 2))), max(-12, min(10, v))


def install_live_wrapper():
    """Make 'what's the weather' style live-lookup detection work for Hindi questions too."""
    try:
        import aura_live
        orig = aura_live.needs_live
        if getattr(orig, "_hi", False):
            return

        def needs(text, _o=orig):
            return _o(text) or (looks_hindi_command(text) and _o(to_english(text)))
        needs._hi = True
        aura_live.needs_live = needs
    except Exception:
        pass
