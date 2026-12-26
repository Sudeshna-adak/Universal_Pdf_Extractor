import requests

HYMT3_URL = "http://127.0.0.1:8083/v1/chat/completions"
HYMT3_MODEL = "tencent/Hy-MT3-1.8B-GGUF:Q4_K_M"

HYMT3_LANGUAGES = {
    "eng_Latn": "English",
    "ben_Beng": "Bengali",
    "hin_Deva": "Hindi",
    "tam_Taml": "Tamil",
    "pan_Guru": "Punjabi",
    "mar_Deva": "Marathi",
    "guj_Gujr": "Gujarati",
    "asm_Beng": "Assamese",
    "ory_Orya": "Odia",
    "kan_Knda": "Kannada",
    "mal_Mlym": "Malayalam",
    "tel_Telu": "Telugu",
    "urd_Arab": "Urdu",
}

# Small terminology references verified during local testing.
HYMT3_TERMINOLOGY = {
    ("tam_Taml", "ben_Beng"): [
        ("விறகுவெட்டி", "কাঠুরে"),
        ("கோடாரி", "কুড়াল"),
        ("நேர்மை", "সততা"),
    ],
    ("tam_Taml", "pan_Guru"): [
        ("விறகுவெட்டி", "ਲੱਕੜਹਾਰਾ"),
        ("கோடாரி", "ਕੁਹਾੜੀ"),
        ("நேர்மை", "ਇਮਾਨਦਾਰੀ"),
    ],
}


def translate_one(text, source_code, target_code):

    text = str(text or "").strip()

    if not text:
        return ""

    source_name = HYMT3_LANGUAGES.get(source_code)
    target_name = HYMT3_LANGUAGES.get(target_code)

    if not source_name or not target_name:
        raise ValueError("Unsupported Hy-MT3 language pair.")

    if source_code == target_code:
        return text

    references = [
        (source_term, target_term)
        for source_term, target_term
        in HYMT3_TERMINOLOGY.get((source_code, target_code), [])
        if source_term in text
    ]

    if references:
        reference_text = "\n".join(
            f"{source_term} = {target_term}"
            for source_term, target_term in references
        )

        prompt = (
            f"Terminology reference:\n{reference_text}\n\n"
            f"Translate the following text into {target_name}. "
            "Use the terminology reference. "
            f"Output only the translation:\n\n{text}"
        )
    else:
        prompt = (
            f"Translate the following segment into {target_name}, "
            f"without additional explanation:\n{text}"
        )

    payload = {
        "model": HYMT3_MODEL,
        "messages": [
            {
                "role": "user",
                "content": prompt,
            }
        ],
        "seed": 42,
        "max_tokens": 512,
        "temperature": 0.7,
        "top_p": 0.6,
        "top_k": 20,
        "repeat_penalty": 1.05,
        "stream": False,
    }

    response = requests.post(
        HYMT3_URL,
        json=payload,
        timeout=(15, 300),
    )

    response.raise_for_status()

    data = response.json()

    choices = data.get("choices", [])

    if not choices:
        raise RuntimeError("Hy-MT3 returned no choices.")

    choice = choices[0]
    message = choice.get("message", {})
    translated = str(message.get("content", "") or "").strip()

    if not translated:
        raise RuntimeError(
            f"Empty Hy-MT3 response. "
            f"finish_reason={choice.get('finish_reason')}"
        )

    if choice.get("finish_reason") == "length":
        raise RuntimeError(
            "Hy-MT3 output reached the token limit. "
            "The translation may be incomplete."
        )

    return translated
