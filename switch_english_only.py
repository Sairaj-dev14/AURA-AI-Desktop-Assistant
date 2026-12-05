from pathlib import Path
from datetime import datetime
import shutil
import re

path = Path("AURA_BLACK_NEURAL_UI.py")
source = path.read_text(encoding="utf-8")

backup_dir = Path("_backup_english_only_" + datetime.now().strftime("%Y%m%d_%H%M%S"))
backup_dir.mkdir()
shutil.copy2(path, backup_dir / path.name)

pattern = r"def recognize_multilingual\(recorded, wake_mode=False\):.*?(?=\ndef )"

replacement = '''def recognize_multilingual(recorded, wake_mode=False):
    """English-only speech recognition using local Vosk with Google fallback."""
    try:
        if not hasattr(recognize_multilingual, "english_model"):
            from vosk import Model
            model_path = PROJECT_DIR / "models" / "vosk-model-small-en-in-0.4"
            recognize_multilingual.english_model = Model(str(model_path))

        import json
        from vosk import KaldiRecognizer

        pcm = recorded.get_raw_data(
            convert_rate=SAMPLE_RATE,
            convert_width=2
        )

        recognizer_vosk = KaldiRecognizer(
            recognize_multilingual.english_model,
            SAMPLE_RATE
        )
        recognizer_vosk.SetWords(True)
        recognizer_vosk.AcceptWaveform(pcm)

        result = json.loads(recognizer_vosk.FinalResult())
        text = result.get("text", "").strip()

        if text:
            print("Offline English recognition:", text)
            return text, "English"

    except Exception as e:
        print("Offline English recognition error:", repr(e))

    text = _recognize_locale(recorded, "en-IN")
    return (text, "English") if text else ("", "English")
'''

source, count = re.subn(pattern, replacement + "\n", source, count=1, flags=re.S)

if count != 1:
    raise SystemExit("STOP: Could not safely locate recognition function. No changes made.")

path.write_text(source, encoding="utf-8")
print("SUCCESS: Hindi recognition removed. English-only recognition enabled.")
print("Backup:", backup_dir)
