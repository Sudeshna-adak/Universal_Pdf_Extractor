import sys
import json
import gc
import time
from pathlib import Path
from http.server import HTTPServer, BaseHTTPRequestHandler
from threading import Lock

BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR))

import torch
from transformers import AutoTokenizer, AutoModelForSeq2SeqLM

from translation_support.indic_processor_compat import IndicProcessor


# =====================================================
# CONFIGURATION
# =====================================================

MODEL_DIRS = {
    "indic_indic": BASE_DIR / "models" / "indictrans2-indic-indic-dist-320M",
    "en_indic": BASE_DIR / "models" / "indictrans2-en-indic-dist-200M",
    "indic_en": BASE_DIR / "models" / "indictrans2-indic-en-dist-200M",
}

SUPPORTED_LANGUAGES = {
    "asm_Beng", "awa_Deva", "ben_Beng", "bho_Deva",
    "brx_Deva", "doi_Deva", "eng_Latn", "gom_Deva",
    "gon_Deva", "guj_Gujr", "hin_Deva", "hne_Deva",
    "kan_Knda", "kas_Arab", "kas_Deva", "kha_Latn",
    "lus_Latn", "mag_Deva", "mai_Deva", "mal_Mlym",
    "mar_Deva", "mni_Beng", "mni_Mtei", "npi_Deva",
    "ory_Orya", "pan_Guru", "san_Deva", "sat_Olck",
    "snd_Arab", "snd_Deva", "tam_Taml", "tel_Telu",
    "unr_Deva", "urd_Arab"
}

HOST = "127.0.0.1"
PORT = 8082

MAX_BATCH_SIZE = 32
MAX_SOURCE_TOKENS = 256

torch.set_num_threads(4)

TOKENIZER = None
MODEL = None
PROCESSOR = IndicProcessor(inference=True)
CURRENT_ENGINE = None

MODEL_LOCK = Lock()


# =====================================================
# MODEL SELECTION
# =====================================================

def get_engine(source, target):

    if source == "eng_Latn":
        return "en_indic"

    if target == "eng_Latn":
        return "indic_en"

    return "indic_indic"


# =====================================================
# LOAD MODEL
# =====================================================

def load_model(engine):

    global TOKENIZER
    global MODEL
    global CURRENT_ENGINE

    if CURRENT_ENGINE == engine:
        return

    if engine not in MODEL_DIRS:
        raise ValueError("Unsupported translation direction.")

    model_dir = MODEL_DIRS[engine]

    if not model_dir.exists():
        raise FileNotFoundError(
            f"Model directory not found: {model_dir}"
        )

    print(f"\nLoading translation model: {engine}")

    # Release the previously loaded model.
    if MODEL is not None:
        del MODEL
        MODEL = None

    if TOKENIZER is not None:
        del TOKENIZER
        TOKENIZER = None

    CURRENT_ENGINE = None
    gc.collect()

    TOKENIZER = AutoTokenizer.from_pretrained(
        str(model_dir),
        trust_remote_code=True,
        local_files_only=True
    )

    MODEL = AutoModelForSeq2SeqLM.from_pretrained(
        str(model_dir),
        trust_remote_code=True,
        local_files_only=True,
        use_safetensors=True
    )

    MODEL.to("cpu")
    MODEL.eval()

    CURRENT_ENGINE = engine

    print(f"Model ready: {engine}")


# =====================================================
# TRANSLATE BATCH
# =====================================================

def translate_batch(texts, source, target):

    if source not in SUPPORTED_LANGUAGES:
        raise ValueError(
            f"Unsupported source language: {source}"
        )

    if target not in SUPPORTED_LANGUAGES:
        raise ValueError(
            f"Unsupported target language: {target}"
        )

    if not isinstance(texts, list):
        raise ValueError("'texts' must be a list.")

    if len(texts) > MAX_BATCH_SIZE:
        raise ValueError(
            f"Maximum batch size is {MAX_BATCH_SIZE}."
        )

    clean_texts = [
        str(text) if text is not None else ""
        for text in texts
    ]

    if source == target:
        return clean_texts

    results = [""] * len(clean_texts)

    valid_indexes = [
        i for i, text in enumerate(clean_texts)
        if text.strip()
    ]

    if not valid_indexes:
        return results

    engine = get_engine(source, target)

    with MODEL_LOCK:

        load_model(engine)

        start = time.perf_counter()

        # IMPORTANT:
        # Process one text at a time.
        # This prevents variable-length batch repetition.

        for index in valid_indexes:

            source_text = clean_texts[index]

            processed = PROCESSOR.preprocess_batch(
                [source_text],
                src_lang=source,
                tgt_lang=target
            )

            inputs = TOKENIZER(
                processed,
                truncation=False,
                padding="longest",
                return_tensors="pt",
                return_attention_mask=True
            )

            token_count = inputs["input_ids"].shape[1]

            if token_count > MAX_SOURCE_TOKENS:
                raise ValueError(
                    f"Text item {index + 1} has "
                    f"{token_count} tokens. "
                    f"Maximum allowed: {MAX_SOURCE_TOKENS}. "
                    "Split the text into smaller chunks."
                )

            with torch.inference_mode():

                generated = MODEL.generate(
                    **inputs,
                    use_cache=True,
                    min_length=0,
                    max_length=256,
                    num_beams=3,
                    num_return_sequences=1
                )

            decoded = TOKENIZER.batch_decode(
                generated,
                skip_special_tokens=True,
                clean_up_tokenization_spaces=True
            )

            translated = PROCESSOR.postprocess_batch(
                decoded,
                lang=target
            )

            if not translated:
                raise RuntimeError(
                    f"Empty translation for text item {index + 1}."
                )

            results[index] = translated[0]

            del inputs
            del generated

        elapsed = time.perf_counter() - start

        print(
            f"Translated {len(valid_indexes)} texts individually | "
            f"{source} -> {target} | "
            f"{elapsed:.2f} seconds"
        )

    return results



# =====================================================
# HTTP API
# =====================================================

class TranslationHandler(BaseHTTPRequestHandler):

    def send_json(self, status, data):

        response = json.dumps(
            data,
            ensure_ascii=False
        ).encode("utf-8")

        self.send_response(status)

        self.send_header(
            "Content-Type",
            "application/json; charset=utf-8"
        )

        self.send_header(
            "Content-Length",
            str(len(response))
        )

        self.end_headers()
        self.wfile.write(response)

    def do_GET(self):

        if self.path == "/health":

            self.send_json(200, {
                "success": True,
                "service": "IndicTrans2 Translation Worker",
                "loaded_engine": CURRENT_ENGINE,
                "supported_language_count": len(
                    SUPPORTED_LANGUAGES
                )
            })

        else:
            self.send_json(404, {
                "success": False,
                "error": "Endpoint not found."
            })

    def do_POST(self):

        if self.path != "/translate":

            self.send_json(404, {
                "success": False,
                "error": "Endpoint not found."
            })
            return

        try:

            length = int(
                self.headers.get("Content-Length", "0")
            )

            if length <= 0 or length > 2_000_000:
                raise ValueError(
                    "Invalid request size."
                )

            payload = json.loads(
                self.rfile.read(length).decode("utf-8")
            )

            texts = payload.get("texts")
            source = payload.get("source_language")
            target = payload.get("target_language")

            start = time.perf_counter()

            results = translate_batch(
                texts,
                source,
                target
            )

            self.send_json(200, {
                "success": True,
                "source_language": source,
                "target_language": target,
                "translations": results,
                "processing_seconds": round(
                    time.perf_counter() - start, 3
                )
            })

        except Exception as error:

            print("Translation error:", error)

            self.send_json(400, {
                "success": False,
                "error": str(error)
            })

    def log_message(self, format, *args):
        print("HTTP:", format % args)


# =====================================================
# START SERVER
# =====================================================

if __name__ == "__main__":

    print("=" * 50)
    print("INDICTRANS2 TRANSLATION WORKER")
    print("=" * 50)

    print("Python:", sys.version)
    print("Device: CPU")
    print("Host:", HOST)
    print("Port:", PORT)

    print("\nAvailable models:")

    for name, path in MODEL_DIRS.items():
        print(
            name,
            "| Exists:", path.exists()
        )

    print("\nStarting translation server...")

    server = HTTPServer(
        (HOST, PORT),
        TranslationHandler
    )

    print(f"Translation worker running at http://{HOST}:{PORT}")
    print("Health endpoint: /health")
    print("Translation endpoint: /translate")

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping translation worker...")
    finally:
        server.server_close()

