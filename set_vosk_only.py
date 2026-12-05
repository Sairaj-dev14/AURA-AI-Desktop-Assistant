from pathlib import Path
from datetime import datetime
import re
import ast

path = Path("AURA_BLACK_NEURAL_UI.py")
source = path.read_text(encoding="utf-8-sig")

backup = path.with_name(
    "AURA_BLACK_NEURAL_UI_before_vosk_only_" +
    datetime.now().strftime("%Y%m%d_%H%M%S") + ".py"
)
backup.write_text(source, encoding="utf-8")

pattern = r'(?ms)^def recognize_multilingual\(.*?(?=^def |\Z)'

replacement = '''
def recognize_multilingual(recorded, wake_mode=False):
    """English-only local speech recognition using Vosk."""

    import json
    from vosk import Model, KaldiRecognizer

    try:
        if not hasattr(recognize_multilingual, "vosk_model"):
            model_path = PROJECT_DIR / "models" / "vosk-model-small-en-in-0.4"

            if not model_path.exists():
                raise FileNotFoundError(str(model_path))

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

        print("No clear English speech recognized.")

    except Exception as e:
        print("VOSK RECOGNITION ERROR:", repr(e))

    return "", "English"


'''

matches = list(re.finditer(pattern, source))
if len(matches) != 1:
    raise RuntimeError(f"Expected one function, found {len(matches)}")

m = matches[0]
updated = source[:m.start()] + replacement.lstrip() + "\n\n" + source[m.end():]

ast.parse(updated)
path.write_text(updated, encoding="utf-8")

print("SUCCESS: AURA now uses Vosk only.")
print("Backup:", backup)
