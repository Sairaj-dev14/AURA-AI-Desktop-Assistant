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
