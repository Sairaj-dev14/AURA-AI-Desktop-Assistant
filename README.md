# AURA 4

Rebuilt for speed. Run `python main.py`.

## Setup
1. `pip install -r requirements.txt`
2. `ollama pull qwen2.5:7b` and `ollama pull qwen2.5vl:3b`
3. `python doctor.py` - checks everything and benchmarks the model.
4. `python main.py` - the Vosk speech model downloads on first run.

## How it stays fast
Command -> instant router (no LLM, milliseconds) -> optional Whisper second opinion -> LLM with tools (streamed, sentences spoken as they arrive).

- Vosk streams speech; the wake word is caught on the partial transcript.
- The model is kept loaded and warmed with the real prompt.
- Speech is Windows SAPI, queued and stoppable instantly (Esc or "stop").
- Set these Windows user env vars, then restart Ollama: `OLLAMA_FLASH_ATTENTION=1`, `OLLAMA_KV_CACHE_TYPE=q8_0`, `OLLAMA_KEEP_ALIVE=-1`.
- If `doctor.py` says it is slow: `set AURA_MODEL=qwen2.5:3b`.

## Reused unchanged
`aura_writer.py`, `aura_screen.py`, `aura_gestures.py` (copy them from your old version into this folder).

## Obsolete
`AURA_BLACK_NEURAL_UI.py`, `aura_core.py`, `aura_fast.py`, `aura_wake.py`, `computer_tools.py`, `verification_engine.py`, `native_windows.py`, `context_engine.py`, `ollama_boot.py`, and the upgrade/enable/switch/fix scripts.

## Notes
- Default listening mode is wake word ("Aura ..."); toggle Direct in the sidebar.
- The vision model needs extra RAM; screen commands load it on demand.

## Voice commands added in this update
- Mail: "email rahul about tomorrow's meeting" (AURA drafts it in Gmail, then say "send")
- WhatsApp: "whatsapp mom I'm coming home" (then say "send"); set AURA_AUTO_SEND=1 to skip the confirmation
- Call: "call mom" (uses tel: / Phone Link)
- Contacts: "open contacts" edits aura_data/contacts.json; or "add contact rahul phone 9876543210 email ..."
- Mouse: "click", "double click", "right click", "move the mouse to the center", "mouse left 200"
- Any app: if the app index can't find it, AURA types the name into the Start menu

## Voice, hearing and screen (latest update)
- **Voice:** natural neural voice (default `en-IN-NeerjaNeural`, change with `AURA_VOICE`; needs internet, falls back to the offline Windows voice). Pitch/speed/volume follow the emotion of each sentence. `AURA_TTS_ENGINE=sapi` forces offline.
- **Interrupt:** say "stop", "wait", "hold on" or "Aura" while she is talking, or press Esc.
- **Only your voice:** say "learn my voice" (10 s). Other speakers are then ignored. "forget my voice" / "voice lock off" undo it. No echo of her own speech is transcribed.
- **Recognition:** `AURA_STT_MODE=accurate` runs Whisper on every command (+1-2 s). `AURA_WHISPER_MODEL=base.en` is faster. For the best offline accuracy download `vosk-model-en-in-0.5` into `models/` and set `AURA_VOSK_MODEL=vosk-model-en-in-0.5`.
- **Screen:** "what's on my screen / summarize this page" is read with OCR (fast). Picture / colour questions use the vision model. "click X" tries UI Automation, then OCR, then the vision model.
- **Typing:** "type hello in the search box and search", "type X in the text box" (uses whatever has focus).
- **Chat:** answers render with headings, bullets, bold and code blocks; code is never read aloud and long answers are only partly spoken.

## Update: recognition, voice, screen, gestures
- **Recognition:** every voice command is re-transcribed by Google speech (`AURA_STT_LANG=en-IN`), with offline Whisper as the fallback. `AURA_STT_ENGINE=whisper` keeps everything offline; `AURA_STT_MODE=balanced` skips the re-check when the router already understood.
- **Voice:** default `en-US-AvaMultilingualNeural` (very natural), faster pace, short natural fillers while the model thinks.
- **Screen:** reads the app behind AURA (not AURA itself), never clicks the taskbar Search box. "read my screen" speaks the text; other questions are answered from it. Run `python doctor.py` to test.
- **Calls:** "call mom" presses the call button in WhatsApp desktop; `AURA_CALL_METHOD=phone` uses the Windows dialer.
- **Vision mode v2:** smoother cursor, newest-frame camera reader, camera fallback, thumbs-down minimize, rock = play/pause, shaka = mute, L-shape + move = volume.

## Update: speed + Auto listening
- Default listening is now **Auto**: no need to say "Aura". She scores each sentence (command verb, question, "can you...", router match) and ignores chatter, singing, "bro/yaar" talk and statements about yourself. Say "Aura" anytime to force it; "wake word mode" / "auto listening" switch modes (or the sidebar button).
- STT_MODE=fast (default): commands the router understands run instantly with no second transcription. Set STT_MODE=accurate to always re-transcribe.
- Default model qwen2.5:3b (`ollama pull qwen2.5:3b`), faster end-of-speech detection, short phrases cached in aura_data/tts_cache.

## Update: demo-proof build
- **Fast brain:** put `GROQ_API_KEY=...` in `.env` (free key at console.groq.com/keys). Answers start in ~0.3 s; if the cloud fails AURA silently uses Ollama.
- **Instant small talk:** hello, how are you, jokes, "introduce yourself to my friends", time/date, coin/dice answer in milliseconds with no LLM.
- **Plugins:** drop a .py file in `plugins/` (see `plugins/example_plugin.py`), say "reload plugins".
- **Voices:** "change your voice to Emma / British / Indian / Aria / Jenny / Sonia / Neerja"; "switch voice" cycles. Saved automatically.
- **Emotion:** laughs, caring, surprised, proud, teasing, excited, curious, warm (prosody per sentence).
- **Startup self-check:** the log tells you whether the brain is cloud, local or offline, and which voice is active.
- **GitHub:** `push_to_github.ps1` backs up the old main to `backup-before-v4`, then replaces main.

## Presentations
Say "make a presentation about <topic>" or "make a 10 slide ppt about ...", or paste your project info in the chat box after it, or copy it and say "make a presentation from clipboard". AURA writes the outline with the AI brain, designs a dark 3D-style deck (extruded cubes, cylinders, spheres, bevelled cards, speaker notes) and opens it from Documents\\AURA_Created. Needs `pip install python-pptx`. Optional: GAMMA_API_KEY in .env (Gamma Pro) to let Gamma design it.

## Best speech recognition
With GROQ_API_KEY set, every unclear command (and every command with free text: search, play, type, mail, messages) is re-transcribed by OpenAI Whisper large-v3 on Groq, ~0.4 s. Order: Groq Whisper large-v3 -> Google -> local Whisper. Change with AURA_STT_GROQ_MODEL=whisper-large-v3-turbo. Silence is filtered so Whisper can't invent words.

## Presentations and websites (advanced)
- Saved in their own folder: `Desktop\\AURA Creations\\<name> - presentation|website` (change with AURA_OUTPUT_DIR). Never inside the AURA code folder.
- Presentations: smart layouts per slide (cards, big stats, native charts, process steps, compare, statement), agenda slide, 3D shapes, speaker notes. Say "light / professional", "sunset" or "ocean" for other themes.
- Websites: "make a website for ..." -> index.html with 3D hero, glass navbar, scroll animations, tilt cards, count-up stats, FAQ, responsive, dark/light.

## Update: memory, designer decks, better websites
- **Memory**: AURA now remembers facts about you (told directly or picked up from conversation; passwords/OTP/ID numbers are never stored) and keeps a history of every presentation and website she made (`aura_data/memory.json`, private, not pushed to GitHub).
  Try: "what do you know about me", "what did you make for me", "open my last presentation", "forget that I like football", "forget everything" (asks twice to confirm). Saying "my project" reuses the details from your last one.
- **Presentations**: new flat editorial look (cream/ink/forest/swiss/slate palettes, serif headlines, real photos, native charts) - no purple/blue AI gradients. Say "3D" in the request for the old glossy 3D style. Photos come from Pexels (add `PEXELS_API_KEY` to .env for best results) or Openverse; without internet she uses clean geometric art.
- **Websites**: new flat "paper" editorial style besides dark/light, theme toggle, scroll progress, active menu, back-to-top, real photos in hero/about (falls back to the 3D canvas hero).

## Update: new interface (Obsidian & Gold)
AURA now opens in its own app window (Edge/Chrome app mode, no tabs or address bar) with a 3D armillary-sphere orb that reacts to listening / thinking / speaking, physical brass keys and switches, a 3-way listening dial, markdown chat with code-copy, and quick-start tiles. No new installs - it uses a local-only server protected by a random key.
- Closing the window keeps AURA running in the tray; tray icon or `python main.py` again re-opens it.
- If the new window can't start, AURA falls back to the classic window automatically. Force the old one with `AURA_UI=classic` in `.env`.

## Update: chat history + more expressive voice
- **Recent chats** in the side panel (like ChatGPT/Claude): grouped Today / Yesterday / Previous 7 days..., search box, click to reopen (she remembers where you left off), hover the trash icon to delete, double-click a title to rename. Saved in `aura_data/chats`.
- Controls (listening dial, gestures, voice, stop) moved to the top bar.
- **Voice**: new emotions (thankful, encouraging, thinking, confident, serious), delivery follows sentence length and "!!", a stable human variation per line, and natural pauses between sentences (longer after "..." and caring lines).

## Update: live information
AURA now looks things up on the web before answering anything current: news, scores, results, prices, "today's F1 qualifying", who won last night... Sources: Google News, DuckDuckGo (plus the top pages' text) and the official Formula 1 results feed. She says it's from the web, and if the web can't be reached she tells you instead of guessing. (`aura_live.py`)

### Live lookup v2 (more accurate)
- Test it on its own: `python aura_live.py "who won the f1 qualifying today"` shows each source, its speed, and what it found.
- Free sources (no key): Google News, Bing Web + Bing News, official F1 feed. For Google-quality answers add ONE key to `.env`: `SERPER_API_KEY` (Google results, answer boxes and live scores) or `TAVILY_API_KEY` or `BRAVE_API_KEY`.
- The question is rewritten into a proper search query first; results are merged newest-first and the top pages are read for details.

## Update: Meera voice, caring persona, news, mail / WhatsApp / Instagram
- **Voice**: new default voice "Meera" (soft, warm Indian-English neural voice) plus "Mia" (soft US). Say "change voice to meera" / "mia" / "ava". New tender mood for caring lines, natural pauses. The "two voices" bug is fixed (fallback voice can no longer overlap the main one, and duplicate lines are dropped).
- **Persona**: she talks like a sweet, caring companion who knows you (`AURA_PERSONA=sweet|friend|pro` in `.env`).
- **News**: headlines refresh every 15 min in the background; say "what's the news". Specific questions ("who won...") use the live web lookup.
- **Mail** (real sending, no browser): add `GMAIL_ADDRESS` and `GMAIL_APP_PASSWORD` to `.env` (Google Account > Security > 2-Step Verification > App passwords). Then: "email Rahul about leave tomorrow", "check my mail", "read the latest mail from Rahul", "reply to Rahul's mail saying I'll join".
- **WhatsApp**: "text mom I'm coming" - she opens WhatsApp Desktop, types and presses send.
- **Instagram DM**: "add riya instagram riya_k", then "instagram dm to riya saying good morning" (uses your logged-in browser).
- Every send is announced first and waits `AURA_SEND_DELAY` seconds (default 5): say **cancel** to stop it, or **send** to send immediately.

## Contacts sync
Export your contacts once (phone: Contacts app > Export; or contacts.google.com > Export > vCard / Google CSV), save the file in Downloads, then say **sync contacts**. AURA also checks Downloads/Desktop/Documents at every start. First names work: "text hi to noobob".

## Presentations and websites, upgraded
- **Any model**: set `AURA_CREATE_MODEL` (see .env.example) or say "use claude for presentations and websites". Falls back to her normal brain if the model fails.
- **Websites**: a strong model now art-directs a bespoke page in one of 6 design directions (Noir Luxe, Editorial Paper, Aurora Glass, Swiss Bold, Sunset Warm, Organic Calm) with AURA's motion kit (scroll reveals, 3D tilt, cursor spotlight, magnetic buttons, count-up, parallax, marquee). Say "simple website" for the old template.
- **Presentations**: new palettes (noir gold, plum, sand, mist), new layouts (timeline, triptych, section divider), cinematic cover, fade transitions.

## Talking vs reading
Replies can now be long (up to 900 tokens, was 260 so text stopped mid-way). AURA only SPEAKS the first two or three plain sentences (a simple spoken explanation) and never reads lists, headings, tables or code; the full answer stays on screen. Tune with `MAX_SPOKEN` and `NUM_PREDICT` in .env.

## Understands tasks, not phrases
When the fast command router finds nothing, `aura_understand.py` (1) repairs typos ("makw", "sned", "websit") and retries, then (2) lets a small fast model read the whole sentence and decide whether you want a presentation, website, WhatsApp/Instagram message or email ("tell anand I'll be late", "I need something to present tomorrow"). Questions and normal talk still go straight to chat. Needs the cloud key (GROQ_API_KEY); without it only typo repair runs.

## Presentation quality pass
New `diagram` (block/flow architecture) and `grid` (numbered feature cards) layouts, a stricter writing prompt (specific, engineer-style, no filler, mostly visual slides), and room for longer outlines. Say "noir"/"classy"/"luxury" for black + gold.

## v5 phase 1: speed, Deepgram recognition, lock-screen mode
- **Deepgram Nova-3** (`aura_deepgram.py` + dependency-free `aura_ws.py`): add `DEEPGRAM_API_KEY=` to .env (free credit at console.deepgram.com). Her ears stream to the cloud while you speak and the final sentence arrives ~250 ms after you stop. Its text is trusted, so the slow second transcription is skipped. Offline/bad key: Vosk takes over without a gap.
- **Lock-screen mode** (`aura_power.py`): she asks Windows not to sleep while she runs (turn off with "let the laptop sleep"). When the screen is locked she still hears you; mail, news, lookups, files and answers work, jobs that need the screen ("open chrome", WhatsApp) are held and run the moment you unlock. Windows never allows software to unlock itself or type on the lock screen. Set the lid action to "Do nothing" in Power Options so closing the lid doesn't sleep it.

## v5 phase 2: new interface + global shortcut
- **Interface rebuilt** (`aura_web/index.html`): slate + chalk, Instrument Serif/Sans, one reading column, history in a slide-over drawer (Ctrl+H), and a live voice line instead of the orb: grey when idle, green while listening, amber while she speaks or thinks.
- **Shortcut**: Ctrl+Alt+A opens/focuses AURA from anywhere (change with `AURA_HOTKEY=ctrl+shift+space` in .env).
- **Voice debugging**: with Deepgram the log shows `(heard: "...")` for everything she hears and `(ignored: ...)` with the reason when she drops something.

## Card, hold-to-talk, screen answers, calendar (v4.1)
- **Hold `Ctrl+Alt+Space`**, speak, let go. Works from any app, no wake word. Change with `AURA_PTT=f9` (or `ctrl+space`).
- Answers appear in a small floating card above your work (bold + bullets), then fade. Turn off: `AURA_CARD=0`.
- **Screen-aware**: say "which one should I buy", "solve this", "what's wrong with this code" and AURA reads the screen first.
- **Apps** button (top bar) or say "connected apps" for the live connection status.
- **Calendar**: Google Calendar > Settings > your calendar > "Secret address in iCal format", then `AURA_CALENDAR_ICS=<link>` in `.env`. Ask "what's on my calendar today", "next meeting".

## v4.2
- New look: the AURA core (animated glass orb that reacts to listening / thinking / speaking), one command line instead of a chat box, words that blur in as she writes, springy drawers.
- Floating card now animates: slides up, grows with the text, each word fades in, pulses while listening.
- Lock-in: music no longer blocks commands; a stuck mute self-heals; the UI shows what she hears live.
- Voice: three tries before falling back, and a visible "(voice problem: ...)" line if audio fails.
- Screen answers: the screen is read while you are still talking (hold-to-talk), up to 6000 characters, answered by the stronger cloud model.

## v4.3 Timetable + calendar
- **Calendar:** copy the Secret address in iCal format (Google Calendar > Settings > your calendar), then say *"connect my calendar"*. It is saved for good (no .env editing).
- **Timetable (remembered on disk):** type or say `timetable: monday physics 9-10, maths 10:30-11:30; tuesday programming 9-11`. Or copy a timetable and say *"import timetable from clipboard"*. Add one: *"add dsp lab on friday 2 to 5"*.
- Ask: *"what's my timetable tomorrow"*, *"next class"*, *"what's on my calendar today"*, *"show my timetable"*, *"do I have class on friday"*.
- She warns you 10 minutes before each class or event (`AURA_ALERT_MIN=15` to change, `0` to turn off) and gives a short briefing the first time you start her each day.

## v4.5 - open any app, and safe file cleaning
**Apps:** AURA now indexes the Start menu, Store apps, installed programs (registry), Program Files and Desktop shortcuts, matches typos
("whats app", "photoshp"), re-scans if it misses, and suggests close names ("Did you mean ...?"). Installed apps open before their websites.

**Files - nothing is ever deleted straight away.**
- "clean my downloads", "delete unnecessary photos and videos", "find duplicates", "delete old screenshots", "free up space",
  "delete blurry photos", "delete large videos", "organize my downloads", "delete report.pdf"
- AURA scans, shows a plan (what, why, how big), and waits. Say **yes** to go, **no** to cancel, or **skip duplicates** to leave a group out.
- "Delete" = move to `~/AURA_Trash/<date>`. Say **undo** to put everything back. **empty AURA trash** (asks twice) is the only permanent step.
- Only Downloads, Desktop, Pictures, Videos, Documents (+ OneDrive twins, + `AURA_FILE_ROOTS`). Never Windows/Program Files/AppData, code projects,
  hidden files, cloud-only files, or anything changed in the last 7 days. Files that changed since the scan are skipped.
- Also: "storage report", "show biggest videos", "find my resume file".

## v4.6 - Hindi, emotions, and she says the content
- Say **"speak in Hindi"** / "हिंदी में बोलो" / "Hindi mein baat karo", **"speak in English"**, or **"talk in both"** (mirrors the language you use). The mode is remembered.
- Listening switches to Deepgram Hindi (`hi`) or multilingual (`multi`); English stays `en-IN`. Override with `DEEPGRAM_LANG_HI` / `DEEPGRAM_LANG_AUTO`.
- Hindi replies are written in Devanagari and spoken by `hi-IN-SwaraNeural` (change with `AURA_HI_VOICE=hi-IN-MadhurNeural`), with Hindi emotions (वाह!, अरे!, माफ़ करना, हम्म...).
- Hindi / Hinglish commands work: "क्रोम खोलो", "chrome kholo", "आवाज़ बढ़ाओ", "मेरे डाउनलोड्स साफ़ करो", "यूट्यूब पर ... सर्च करो".
- She now **speaks the answer** (lists become sentences, up to 8 sentences, no "details are on your screen"). Say "go on" / "read it all" / "पूरा पढ़ो" for everything. `AURA_MAX_SPOKEN` changes the cap.
- In Hindi mode, her fixed messages (file cleaner, alerts...) are translated to Hindi before speaking.

### v4.6.1
- Default is now **auto**: she replies in the language of each command (Hindi, Hinglish or English). Listening uses Deepgram `multi`. "speak in Hindi/English" still force a language.
- Hindi replies use `llama-3.3-70b-versatile` (`AURA_HI_MODEL`) with a friend-style Hindi prompt; stronger Hindi emotion in rate / pitch / volume.

## v4.7 - YouTube auto-skip
Folder `aura_youtube_skip` is a tiny Edge/Chrome extension that clicks YouTube's Skip button the moment it appears. Install once: see `aura_youtube_skip/INSTALL.txt`.

### v4.8
- "write emails to all the companies for internship" drafts one tailored email per company into `aura_data/internship_emails_<date>.txt` (nothing is sent).
- Speech no longer pauses mid-answer: sentences are synthesised 4 at a time, merged, and played in order. `AURA_MAX_SPOKEN` default is now 24 sentences.

## v4.9 - multi-step agent
Goals with several steps ("find my resume and then email it to Rahul", "research three robotics internships and write the emails", "tell me tomorrow's classes and save them in a note",
or start with "agent:" / "plan this") run through `aura_agent.py`: plan one tool, see the result, decide the next, finish (max `AURA_AGENT_STEPS`=8 steps, `AURA_AGENT_SECONDS`=110 s).
Tools: open apps, search, live lookup, read the screen, find files, stage a file cleanup, calendar, weather, write email / WhatsApp, internship emails, build deck/site, save notes, type, shortcuts.
Safety: only ONE outgoing message per run (with the normal cancel window), cleanups only stage a plan (you say yes), no delete/shutdown/close tools, and saying "stop" cancels between steps. Turn off with `AURA_AGENT=0`.

### v4.9.1
- Barge-in ("stop" over her voice) now needs a clean stop phrase heard twice; her own voice no longer cuts her off mid-sentence (`AURA_BARGE=0` turns barge-in off).
- Timetable: say **"import my timetable from the screen"** (open the image/PDF first), or copy the text and say "import my timetable from clipboard", or say "timetable: monday physics 9-10, maths 10-11; tuesday ...". Messy text is tidied by the model, then she reads it back for you to check.
- "find X and then tell me Y" now runs as an agent goal instead of a web search.

### v4.9.2
- "import my timetable from the screen" now reads the screenshot with a cloud vision model (Groq Llama 4 Scout; `AURA_CLOUD_VISION` to change), hiding AURA's own window first. OCR is only the fallback.
- Barge-in is OFF by default (`AURA_BARGE=1` to enable). The log shows `(stopped speaking: new input "..." from voice)` whenever something cuts her off.

### v4.9.3 - premium voices
`aura_voice.py`: add ONE key to `.env` (ELEVENLABS_API_KEY, OPENAI_API_KEY, GOOGLE_TTS_API_KEY or GEMINI_API_KEY) and AURA speaks Hindi and English with a ChatGPT/Gemini-class voice with real emotion.
If the premium voice errors (quota, key), she falls back to the Microsoft voice and shows `(premium voice ... unavailable: reason)`.

## v5.0 — Fire core UI
New `aura_web/index.html`: ember particle core with swirling strands, HUD rings, corner brackets, side rail, dial. Reacts to mic level and state (listening / thinking / speaking). This REPLACES your current aura_web/index.html — back yours up first.

## v5.1 — Memory v2, Proactive mode, Code projects
**Memory v2** (`aura_memory.py`, `aura_dates.py`): she picks out what matters to each message (not the last 30 facts), tracks deadlines, and keeps a day-by-day log of what you did together.
Say things naturally: "I have my physics exam on 5th jan" -> saved. Ask: "what are my deadlines", "what did we do yesterday", "mark physics exam as done", "add a deadline DSA lab on 3 jan". Saves are atomic (a crash can't corrupt memory).

**Proactive mode** (`aura_proactive.py`): she speaks up on her own for deadlines (3 days / 1 day / the day), a 2-hour work streak, low battery, a coding project you left for 3+ days. Rules are fixed text (no LLM), so she can't say something wrong.
Courtesy gate: not 23:30-07:00, not while she or you are talking, max 3/hour and 12/day, 10 min apart. Say "focus mode for 2 hours" / "end focus mode" / "turn off proactive mode". When she offers something, say "yes" or "no".
.env: `AURA_PROACTIVE=0` (off), `AURA_QUIET_HOURS=23:30-07:00`, `AURA_BREAK_MIN=120`.

**Code projects** (`aura_coder.py`): "build me a python script that ...", "make a snake game in python", "write a program to ...".
She plans, writes all files, syntax-checks them, runs a smoke test only if an AST scan finds nothing dangerous (keys are NOT passed to the test process), fixes her own errors up to 3 times, and tells you honestly what was and wasn't verified.
Projects go to `~/AURA_Projects/<name>/`. Follow up with "add a score counter to it" / "fix the bug in my snake project" (old files are backed up in `.aura_backup/`), or "continue my last project" to open it in VS Code. Say "stop" to cancel a build.
.env: `AURA_CODE_MODEL=openai/gpt-oss-120b` (falls back to llama-3.3-70b automatically), `AURA_CODE_FIX=3`, `AURA_PROJECTS=...`.

## v5.2 — Storage fix + "think first"
**Storage:** the audio cache (only HER OWN short spoken lines, never your mic) now lives in `%LOCALAPPDATA%\AURA\cache` (not OneDrive), holds lines <= 60 chars, is capped at 40 MB and pruned at every start; the old `aura_data\tts_cache` is deleted automatically. `AURA_TTS_CACHE=0` = never write audio to disk. Mic audio is only held in memory while being transcribed.
**Think first (`AURA_THINK=1`, default):** canned small-talk replies (greetings, jokes, "how are you", "who are you") are answered by the language model instead, using your memory and the mood. Long or conversational sentences that a rule only half-understood go to the model, which can answer or call the right tool; if it gives nothing, the rule result still runs. Reflexes (stop, volume, "open chrome", timers, confirmations) stay instant. If the cloud is down the old canned replies come back. `AURA_THINK=0` restores the old behaviour exactly.

## v5.3 — Cortex (understanding layer)
`aura_cortex.py`: for anything that isn't a plain reflex (stop, volume, "open chrome"...), the strong model reads your sentence + the last turns + your memory and decides: **chat** (talk/answer), **do** (clean commands that the tested executors run), **ask** (one short question when something is missing or risky) or **agent** (multi-step goal). Keywords alone no longer trigger actions ("I was reading about how to open a bank account" is just talk). Every command must parse through the router or nothing runs; power-off/delete commands need your own words to match; if the model is unreachable (or fails twice) the old pipeline runs unchanged for a minute. The log shows `(understood: ... -> action)`.
.env: `AURA_CORTEX=0` turns it off, `AURA_CORTEX_MODEL=` picks the model (default llama-3.3-70b).
