from pathlib import Path
from datetime import datetime
import re
import ast

path = Path("AURA_BLACK_NEURAL_UI.py")
source = path.read_text(encoding="utf-8-sig")

backup = path.with_name(
    path.stem + "_stt_backup_" +
    datetime.now().strftime("%Y%m%d_%H%M%S") + ".py"
)
backup.write_text(source, encoding="utf-8")

pattern = r"(?ms)^def recognize_multilingual\(.*?(?=^def |\Z)"

new_function = r'''
def recognize_multilingual(recorded, wake_mode=False):
    """English speech recognition with automatic Vosk fallback."""

    import json

    # Try Faster-Whisper only once. Windows currently blocks its
    # tokenizers native DLL, so remember the failure.
    if not hasattr(recognize_multilingual, "whisper_checked"):
        recognize_multilingual.whisper_checked = True
        recognize_multilingual.whisper_model = None

        try:
            from faster_whisper import WhisperModel

            print("Loading Faster-Whisper small.en...")
            recognize_multilingual.whisper_model = WhisperModel(
                "small.en",
                device="cpu",
                compute_type="int8"
            )
            print("Faster-Whisper ready.")

        except Exception as e:
            print("Faster-Whisper unavailable. Switching to Vosk:", repr(e))

    # Use Whisper if it becomes available.
    if recognize_multilingual.whisper_model is not None:
        try:
            pcm = recorded.get_raw_data(
                convert_rate=SAMPLE_RATE,
                convert_width=2
            )

            audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
            audio /= 32768.0

            segments, info = recognize_multilingual.whisper_model.transcribe(
                audio,
                language="en",
                initial_prompt=(
                    "Open Chrome, close tab, switch tabs, YouTube, "
                    "play, pause, stop, type, search, scroll, click, "
                    "go back, new tab, minimize, maximize."
                ),
                beam_size=5,
                condition_on_previous_text=False,
                vad_filter=False
            )

            segments = list(segments)
            text = " ".join(
                segment.text.strip()
                for segment in segments
                if segment.text.strip()
            ).strip()

            if segments and text:
                confidence = sum(
                    segment.avg_logprob for segment in segments
                ) / len(segments)

                no_speech = max(
                    segment.no_speech_prob for segment in segments
                )

                if confidence >= -1.0 and no_speech <= 0.65:
                    print("Whisper transcript:", text)
                    return text, "English"

                print("Whisper rejected low-confidence transcript.")

        except Exception as e:
            print("Whisper runtime error. Switching to Vosk:", repr(e))
            recognize_multilingual.whisper_model = None

    # Vosk English fallback.
    try:
        from vosk import Model, KaldiRecognizer

        if not hasattr(recognize_multilingual, "vosk_model"):
            model_path = (
                PROJECT_DIR / "models" / "vosk-model-small-en-in-0.4"
            )

            if not model_path.exists():
                raise FileNotFoundError(
                    f"Vosk model not found: {model_path}"
                )

            print("Loading Vosk English model...")
            recognize_multilingual.vosk_model = Model(str(model_path))
            print("Vosk English model ready.")

        pcm = recorded.get_raw_data(
            convert_rate=SAMPLE_RATE,
            convert_width=2
        )

        recognizer = KaldiRecognizer(
            recognize_multilingual.vosk_model,
            SAMPLE_RATE
        )

        recognizer.SetWords(True)
        recognizer.AcceptWaveform(pcm)

        result = json.loads(recognizer.FinalResult())
        text = result.get("text", "").strip()

        if text:
            print("Vosk transcript:", text)
            return text, "English"

        print("Vosk could not recognize clear speech.")

    except Exception as e:
        print("VOSK RECOGNITION ERROR:", repr(e))

    return "", "English"


'''

matches = list(re.finditer(pattern, source))
if len(matches) != 1:
    raise RuntimeError(
        f"Expected one recognition function, found {len(matches)}. "
        "Original file was not modified."
    )

match = matches[0]
updated = source[:match.start()] + new_function.lstrip() + "\n\n" + source[match.end():]

ast.parse(updated)
path.write_text(updated, encoding="utf-8")

print("SUCCESS: English Vosk fallback installed.")
print("Backup:", backup)
