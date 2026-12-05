from pathlib import Path
from datetime import datetime
import shutil

path = Path("AURA_BLACK_NEURAL_UI.py")
source = path.read_text(encoding="utf-8")

start = source.find("def recognize_multilingual(")
if start == -1:
    raise SystemExit("ERROR: Recognition function not found.")

next_def = source.find("\ndef ", start + 1)
next_class = source.find("\nclass ", start + 1)

ends = [x for x in (next_def, next_class) if x != -1]
end = min(ends) if ends else len(source)

new_function = '''def recognize_multilingual(recorded, wake_mode=False):
    """Local English speech recognition using faster-whisper."""

    try:
        import numpy as np
        from faster_whisper import WhisperModel

        # Load the model only once.
        if not hasattr(recognize_multilingual, "whisper_model"):
            print("Loading faster-whisper small.en (CPU INT8)...")

            recognize_multilingual.whisper_model = WhisperModel(
                "small.en",
                device="cpu",
                compute_type="int8"
            )

            print("Faster-whisper model ready.")

        # Convert SpeechRecognition audio into Whisper-compatible audio.
        pcm = recorded.get_raw_data(
            convert_rate=SAMPLE_RATE,
            convert_width=2
        )

        audio = np.frombuffer(pcm, dtype=np.int16)
        audio = audio.astype(np.float32) / 32768.0

        if len(audio) == 0:
            return "", "English"

        prompt = (
            "Open, close, minimize, maximize, switch tabs, "
            "YouTube, Chrome, Gmail, play, pause, stop, "
            "type, search, scroll, click, go back, "
            "new tab, close tab, open application."
        )

        segments, info = recognize_multilingual.whisper_model.transcribe(
            audio,
            language="en",
            initial_prompt=prompt,
            beam_size=5,
            condition_on_previous_text=False,
            vad_filter=False
        )

        segments = list(segments)

        if not segments:
            print("Whisper rejected: no speech segments.")
            return "", "English"

        text = " ".join(
            segment.text.strip()
            for segment in segments
            if segment.text.strip()
        ).strip()

        if not text:
            return "", "English"

        avg_confidence = sum(
            segment.avg_logprob for segment in segments
        ) / len(segments)

        no_speech = max(
            segment.no_speech_prob for segment in segments
        )

        print("Whisper transcript:", text)
        print("Whisper avg log probability:", round(avg_confidence, 3))
        print("Whisper no-speech probability:", round(no_speech, 3))

        # Reject unreliable recognition.
        if avg_confidence < -1.0 or no_speech > 0.65:
            print("Whisper rejected: low-confidence transcript.")
            return "", "English"

        return text, "English"

    except Exception as e:
        print("FASTER-WHISPER ERROR:", repr(e))
        return "", "English"


'''

backup = Path(
    "_backup_whisper_" + datetime.now().strftime("%Y%m%d_%H%M%S")
)
backup.mkdir()
shutil.copy2(path, backup / path.name)

path.write_text(
    source[:start] + new_function + source[end:],
    encoding="utf-8"
)

print("SUCCESS: faster-whisper recognition installed.")
print("Model: small.en | Device: CPU | Compute: INT8")
print("Google fallback removed.")
print("Backup:", backup)
