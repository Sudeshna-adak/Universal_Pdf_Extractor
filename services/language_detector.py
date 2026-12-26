from pathlib import Path
import re

import fasttext


BASE_DIR = Path(__file__).resolve().parent.parent

MODEL_PATH = (
    BASE_DIR / "models" / "language_detection" / "lid.176.ftz"
)

MIN_CONFIDENCE = 0.65
MIN_CONFIDENCE_MARGIN = 0.12

_MODEL = None


# FastText language label -> IndicTrans2 language code.
LANGUAGE_MAP = {
    "as": "asm_Beng",
    "bn": "ben_Beng",
    "en": "eng_Latn",
    "gom": "gom_Deva",
    "gu": "guj_Gujr",
    "hi": "hin_Deva",
    "kn": "kan_Knda",
    "mai": "mai_Deva",
    "ml": "mal_Mlym",
    "mr": "mar_Deva",
    "ne": "npi_Deva",
    "or": "ory_Orya",
    "pa": "pan_Guru",
    "sa": "san_Deva",
    "ta": "tam_Taml",
    "te": "tel_Telu",
    "ur": "urd_Arab",
}


def get_language_model():

    global _MODEL

    if _MODEL is not None:
        return _MODEL

    if not MODEL_PATH.exists():
        raise FileNotFoundError(
            f"Language detection model not found: {MODEL_PATH}"
        )

    _MODEL = fasttext.load_model(str(MODEL_PATH))

    return _MODEL


def detect_language(text, context_text=""):

    original = str(text or "").strip()
    candidate = original

    # Short table cells may not contain enough information.
    # Use the surrounding table text as detection context.
    if len(re.sub(r"\s+", "", candidate)) < 12:
        if context_text and len(context_text.strip()) >= 12:
            candidate = context_text.strip()

    candidate = re.sub(
        r"https?://\S+|www\.\S+|[\w.+-]+@[\w.-]+\.\w+",
        " ",
        candidate
    )

    candidate = re.sub(r"\s+", " ", candidate).strip()

    alphabetic_count = sum(
        1 for character in candidate
        if character.isalpha()
    )

    if alphabetic_count < 6:
        return {
            "language_code": None,
            "label": None,
            "confidence": 0.0,
            "second_confidence": 0.0,
            "status": "too_short"
        }

    model = get_language_model()

    labels, scores = model.predict(candidate, k=2)

    label = str(labels[0]).replace("__label__", "")
    confidence = float(scores[0])

    second_confidence = (
        float(scores[1]) if len(scores) > 1 else 0.0
    )

    if (
        confidence < MIN_CONFIDENCE
        or confidence - second_confidence < MIN_CONFIDENCE_MARGIN
    ):
        return {
            "language_code": None,
            "label": label,
            "confidence": confidence,
            "second_confidence": second_confidence,
            "status": "low_confidence"
        }

    # Sindhi uses either Arabic or Devanagari script.
    if label == "sd":

        arabic_count = sum(
            1 for character in candidate
            if 0x0600 <= ord(character) <= 0x06FF
        )

        devanagari_count = sum(
            1 for character in candidate
            if 0x0900 <= ord(character) <= 0x097F
        )

        if arabic_count > devanagari_count:
            language_code = "snd_Arab"
        elif devanagari_count > arabic_count:
            language_code = "snd_Deva"
        else:
            language_code = None

    else:
        language_code = LANGUAGE_MAP.get(label)

    if language_code is None:
        status = "unsupported_language"
    else:
        status = "detected"

    return {
        "language_code": language_code,
        "label": label,
        "confidence": confidence,
        "second_confidence": second_confidence,
        "status": status
    }
