import base64
import copy
import html
import os
import re
import uuid
from pathlib import Path

import requests

from fastapi import APIRouter, UploadFile, File, Form, HTTPException
from pydantic import BaseModel, Field
from fastapi.responses import FileResponse
from starlette.concurrency import run_in_threadpool
from playwright.sync_api import sync_playwright

from routers.extractor import extract_pdf_content
from services.language_detector import detect_language
from services.hymt3_client import translate_one as translate_with_hymt3


# =========================================================
# CONFIGURATION
# =========================================================

BASE_DIR = Path(__file__).resolve().parent.parent

WORKER_URL = "http://127.0.0.1:8082/translate"

EDGE_PATH = Path(
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
)

FONT_REGULAR = (
    BASE_DIR / "translation_support" / "NirmalaUI-Regular.ttf"
)

FONT_BOLD = (
    BASE_DIR / "translation_support" / "NirmalaUI-Bold.ttf"
)

OUTPUT_DIR = BASE_DIR / "translated_pdfs"

OUTPUT_DIR.mkdir(exist_ok=True)

MAX_TEXT_CHARS = 400
MAX_BATCH_SIZE = 32

router = APIRouter(
    prefix="/universal-translation",
    tags=["Translation"]
)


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


# Hy-MT3 is experimental: only locally tested pairs use this engine.
HYMT3_EXPERIMENTAL_PAIRS = {
    ("eng_Latn", "ben_Beng"),
    ("tam_Taml", "ben_Beng"),
    ("tam_Taml", "pan_Guru"),
}


# =========================================================
# TEXT CHUNKING
# =========================================================

def split_long_line(value):

    value = str(value or "").strip()

    if not value:
        return []

    sentences = re.split(
        r'(?<=[.!???])\s+',
        value
    )

    chunks = []
    current = ""

    for sentence in sentences:

        sentence = sentence.strip()

        if not sentence:
            continue

        if len(sentence) > MAX_TEXT_CHARS:

            if current:
                chunks.append(current)
                current = ""

            words = sentence.split()

            for word in words:

                if len(word) > MAX_TEXT_CHARS:

                    if current:
                        chunks.append(current)
                        current = ""

                    for start in range(
                        0, len(word), MAX_TEXT_CHARS
                    ):
                        chunks.append(
                            word[start:start + MAX_TEXT_CHARS]
                        )

                    continue

                candidate = (
                    current + " " + word
                    if current else word
                )

                if len(candidate) <= MAX_TEXT_CHARS:
                    current = candidate
                else:
                    if current:
                        chunks.append(current)
                    current = word

        else:

            candidate = (
                current + " " + sentence
                if current else sentence
            )

            if len(candidate) <= MAX_TEXT_CHARS:
                current = candidate
            else:
                if current:
                    chunks.append(current)
                current = sentence

    if current:
        chunks.append(current)

    return chunks



# =========================================================
# TABLE CELL PROTECTION
# =========================================================

def should_preserve_cell(header, value):

    text = str(value or "").strip()

    if not text:
        return True

    normalized_header = re.sub(
        r"[^a-z0-9]",
        "",
        str(header or "").lower()
    )

    protected_headers = (
        "name",
        "email",
        "phone",
        "mobile",
        "cpf",
        "id",
        "slno",
        "serial",
        "website",
        "url",
        "code"
    )

    if any(
        item in normalized_header
        for item in protected_headers
    ):
        return True

    # Numbers, dates, phone numbers and numeric codes.
    if re.fullmatch(
        r"[\d\s+().,/%:-]+",
        text
    ):
        return True

    # Email addresses and URLs.
    if re.search(
        r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}",
        text
    ):
        return True

    if re.search(
        r"https?://|www\.",
        text,
        re.IGNORECASE
    ):
        return True

    # Alphanumeric IDs such as CPF-915320.
    if (
        len(text) >= 5
        and re.fullmatch(r"[A-Za-z0-9/_-]+", text)
        and re.search(r"\d", text)
        and re.search(r"[A-Za-z]", text)
    ):
        return True

    return False


# =========================================================
# TASK COLLECTION
# =========================================================



def _unicode_script_family(text):
    """Identify the dominant Unicode script in a paragraph."""

    ranges = [
        ("Bengali", 0x0980, 0x09FF),
        ("Devanagari", 0x0900, 0x097F),
        ("Gurmukhi", 0x0A00, 0x0A7F),
        ("Gujarati", 0x0A80, 0x0AFF),
        ("Oriya", 0x0B00, 0x0B7F),
        ("Tamil", 0x0B80, 0x0BFF),
        ("Telugu", 0x0C00, 0x0C7F),
        ("Kannada", 0x0C80, 0x0CFF),
        ("Malayalam", 0x0D00, 0x0D7F),
        ("Arabic", 0x0600, 0x06FF),
        ("Arabic", 0x0750, 0x077F),
        ("Arabic", 0x08A0, 0x08FF),
        ("Meitei", 0xABC0, 0xABFF),
        ("Ol_Chiki", 0x1C50, 0x1C7F),
        ("Latin", 0x0041, 0x024F),
        ("Latin", 0x1E00, 0x1EFF),
    ]

    letters = [ch for ch in str(text or "") if ch.isalpha()]

    if not letters:
        return None

    counts = {}

    for character in letters:
        codepoint = ord(character)

        for family, first, last in ranges:
            if first <= codepoint <= last:
                counts[family] = counts.get(family, 0) + 1
                break

    if not counts:
        return None

    family, count = max(counts.items(), key=lambda item: item[1])

    if count / len(letters) < 0.65:
        return None

    return family


def _language_script_family(language_code):
    """Map IndicTrans2 language codes to their writing systems."""

    if not language_code:
        return None

    suffix = str(language_code).rsplit("_", 1)[-1]

    mapping = {
        "Beng": "Bengali",
        "Deva": "Devanagari",
        "Guru": "Gurmukhi",
        "Gujr": "Gujarati",
        "Orya": "Oriya",
        "Taml": "Tamil",
        "Telu": "Telugu",
        "Knda": "Kannada",
        "Mlym": "Malayalam",
        "Arab": "Arabic",
        "Latn": "Latin",
        "Mtei": "Meitei",
        "Olck": "Ol_Chiki",
    }

    return mapping.get(suffix)


def _detect_paragraph_language(paragraph, context_candidates=None):
    """
    First detect the paragraph independently.
    If detection is uncertain or unsupported, use nearby text only
    when its detected language uses the same Unicode script.
    """

    detection = detect_language(paragraph)

    if detection.get("status") == "detected":
        return detection

    paragraph_script = _unicode_script_family(paragraph)

    if not paragraph_script:
        return detection

    for context in context_candidates or []:
        context = str(context or "").strip()

        if not context or context == paragraph:
            continue

        try:
            context_detection = detect_language(context)
        except Exception as error:
            print("Context language detection error:", error)
            continue

        context_code = context_detection.get("language_code")

        if context_detection.get("status") != "detected":
            continue

        if context_detection.get("confidence", 0) < 0.80:
            continue

        context_script = _language_script_family(context_code)

        if context_script != paragraph_script:
            continue

        print(
            "Contextual language detection:",
            paragraph[:50],
            "=>",
            context_code
        )

        return {
            **context_detection,
            "status": "detected",
            "contextual": True,
            "original_label": detection.get("label"),
            "detection_method": "same_script_context"
        }

    return detection


def add_translation_task(
    tasks,
    value,
    target,
    source_override=None,
    preserve=False,
    context_text=""
):
    text = str(value) if value is not None else ""

    task_id = len(tasks)

    if preserve or not text.strip():
        tasks.append({
            "original": text,
            "paragraphs": None
        })
        return task_id

    normalized = (
        text.replace("\r\n", "\n")
        .replace("\r", "\n")
    )

    raw_paragraphs = re.split(
        r"\n[ \t]*\n+",
        normalized.strip()
    )

    paragraphs = []

    for paragraph in raw_paragraphs:
        paragraph = re.sub(
            r"[ \t]*\n[ \t]*",
            " ",
            paragraph
        )
        paragraph = re.sub(
            r"[ \t]+",
            " ",
            paragraph
        ).strip()

        if paragraph:
            paragraphs.append(paragraph)

    if isinstance(context_text, (list, tuple)):
        external_contexts = [
            str(value).strip()
            for value in context_text
            if str(value or "").strip()
        ]
    else:
        external_contexts = (
            [str(context_text).strip()]
            if str(context_text or "").strip()
            else []
        )

    paragraph_tasks = []

    for paragraph_index, paragraph in enumerate(paragraphs):

        if source_override:
            detection = {
                "language_code": source_override,
                "status": "manual_source",
                "confidence": 1.0
            }

        else:
            context_candidates = []

            # Use nearby paragraphs from the same extracted text block.
            for distance in range(1, len(paragraphs)):
                previous_index = paragraph_index - distance
                next_index = paragraph_index + distance

                if previous_index >= 0:
                    context_candidates.append(
                        paragraphs[previous_index]
                    )

                if next_index < len(paragraphs):
                    context_candidates.append(
                        paragraphs[next_index]
                    )

            # Then consider nearby extracted text blocks.
            context_candidates.extend(external_contexts)

            try:
                detection = _detect_paragraph_language(
                    paragraph,
                    context_candidates=context_candidates
                )

            except Exception as error:
                print("Language detection error:", error)

                detection = {
                    "language_code": None,
                    "status": "detection_error",
                    "confidence": 0.0
                }

        detected_source = detection.get("language_code")
        status = detection.get("status", "unknown")

        chunks = split_long_line(paragraph)

        if status not in ("detected", "manual_source"):
            mode = "preserve"

        elif detected_source not in SUPPORTED_LANGUAGES:
            mode = "preserve"
            status = "unsupported_language"

        elif detected_source == target:
            mode = "preserve"
            status = "already_target_language"

        else:
            mode = "translate"

        # Temporary diagnostic: inspect paragraph language routing.
        print(
            "[SMARTPDF ROUTING]",
            "target=", target,
            "source=", detected_source,
            "mode=", mode,
            "status=", status,
            "confidence=", detection.get("confidence", 0.0),
            "text=", paragraph[:120].encode(
                "unicode_escape"
            ).decode("ascii")
        )

        paragraph_tasks.append({
            "original": paragraph,
            "source": detected_source,
            "status": status,
            "confidence": detection.get("confidence", 0.0),
            "mode": mode,
            "chunks": chunks if mode == "translate" else []
        })

    tasks.append({
        "original": text,
        "paragraphs": paragraph_tasks
    })

    return task_id



def apply_tamil_glossary_corrections(
    original_text,
    translated_text,
    target
):
    """
    Correct known Tamil terminology errors for Bengali and Punjabi.
    Only apply corrections when the original Tamil paragraph
    actually contains the corresponding source term.
    """

    original = str(original_text or "")
    final = str(translated_text or "")

    # ==========================================
    # TAMIL -> BENGALI
    # ==========================================

    if target == "ben_Beng":

        # ?????? = axe, not bow.
        if "\u0b95\u0bcb\u0b9f\u0bbe\u0bb0\u0bbf" in original:
            final = final.replace(
                "\u09a7\u09a8\u09c1\u0995",
                "\u0995\u09c1\u09a1\u09bc\u09be\u09b2"
            )

        # ??????????? = woodcutter, not carpenter.
        if "\u0bb5\u0bbf\u0bb1\u0b95\u0bc1\u0bb5\u0bc6\u0b9f\u0bcd\u0b9f\u0bbf" in original:
            final = re.sub(
                r"\u0995\u09be\u09a0(?:\u09c7\u09b0)?\s*\u09ae\u09bf\u09b8\u09cd\u09a4\u09cd\u09b0\u09bf",
                "\u0995\u09be\u09a0\u09c1\u09b0\u09c7",
                final
            )

        # ????? = goddess / fairy.
        if "\u0ba4\u0bc7\u0bb5\u0ba4\u0bc8" in original:
            final = final.replace(
                "\u09a8\u09a6\u09c0\u09b0 \u09a6\u09c7\u09ac\u09a6\u09c2\u09a4",
                "\u09a8\u09a6\u09c0\u09b0 \u09a6\u09c7\u09ac\u09c0"
            )
            final = final.replace(
                "\u09a8\u09a6\u09c0\u09b0 \u09a6\u09c2\u09a4",
                "\u09a8\u09a6\u09c0\u09b0 \u09a6\u09c7\u09ac\u09c0"
            )

        # ????????? = moral story, not a legal/judicial story.
        if "\u0ba8\u0bc0\u0ba4\u0bbf\u0b95\u0bcd\u0b95\u0ba4\u0bc8" in original:
            final = final.replace(
                "\u09a8\u09cd\u09af\u09be\u09df\u09ac\u09bf\u099a\u09be\u09b0\u09c7\u09b0 \u0997\u09b2\u09cd\u09aa",
                "\u09a8\u09c0\u09a4\u09bf\u0995\u09a5\u09be"
            )

        # ???? heading = moral / lesson.
        if "\u0ba8\u0bc0\u0ba4\u0bbf" in original:
            final = re.sub(
                r"\u09a8\u09cd\u09af\u09be\u09df\u09ac\u09bf\u099a\u09be\u09b0(?=[\u0983:])",
                "\u09a8\u09c0\u09a4\u09bf",
                final
            )

    # ==========================================
    # TAMIL -> PUNJABI
    # ==========================================

    elif target == "pan_Guru":

        # ?????? = axe.
        if "\u0b95\u0bcb\u0b9f\u0bbe\u0bb0\u0bbf" in original:
            final = final.replace(
                "\u0a27\u0a28\u0a41\u0a36",
                "\u0a15\u0a41\u0a39\u0a3e\u0a5c\u0a40"
            )

        # ??????????? = woodcutter.
        if "\u0bb5\u0bbf\u0bb1\u0b95\u0bc1\u0bb5\u0bc6\u0b9f\u0bcd\u0b9f\u0bbf" in original:
            final = re.sub(
                r"\u0a32\u0a71\u0a15(?:\u0a21\u0a3c|\u0a5c) \u0a26\u0a3e \u0a1d\u0a41\u0a70\u0a21",
                "\u0a32\u0a71\u0a15\u0a5c\u0a39\u0a3e\u0a30\u0a3e",
                final
            )

        # ????? = goddess / fairy.
        if "\u0ba4\u0bc7\u0bb5\u0ba4\u0bc8" in original:
            final = final.replace(
                "\u0a28\u0a26\u0a40 \u0a26\u0a3e \u0a26\u0a42\u0a24",
                "\u0a28\u0a26\u0a40 \u0a26\u0a40 \u0a26\u0a47\u0a35\u0a40"
            )

    return final





def execute_translation_tasks(tasks, target, summary):
    results = [None] * len(tasks)

    # Collect chunks separately for each detected source language.
    source_groups = {}

    for task_index, task in enumerate(tasks):
        paragraphs = task.get("paragraphs")

        if paragraphs is None:
            results[task_index] = task["original"]
            continue

        for paragraph_index, paragraph in enumerate(paragraphs):
            mode = paragraph["mode"]
            source = paragraph.get("source")
            status = paragraph.get("status", "unknown")

            if status in ("detected", "manual_source"):
                if source:
                    summary["detected_languages"][source] = (
                        summary["detected_languages"].get(source, 0) + 1
                    )

            if mode == "preserve":
                if status == "already_target_language":
                    summary["unchanged_target_language"] += 1
                elif status == "unsupported_language":
                    summary["skipped_unsupported"] += 1
                else:
                    summary["skipped_uncertain"] += 1
                continue

            summary["translated_paragraphs"] += 1

            group = source_groups.setdefault(source, [])

            for chunk_index, chunk in enumerate(paragraph["chunks"]):
                group.append({
                    "text": chunk,
                    "location": (
                        task_index,
                        paragraph_index,
                        chunk_index
                    )
                })

    translated_lookup = {}

    # Route only locally tested pairs to Hy-MT3.
    # All other pairs continue using the existing IndicTrans2 worker.
    for source, entries in source_groups.items():
        translated_for_source = []

        if (source, target) in HYMT3_EXPERIMENTAL_PAIRS:
            try:
                for entry in entries:
                    translated = translate_with_hymt3(
                        entry["text"],
                        source,
                        target
                    )

                    translated = str(translated or "").strip()

                    if not translated:
                        raise RuntimeError(
                            "Hy-MT3 returned an empty translation."
                        )

                    translated_for_source.append(translated)

                print(
                    "[SMARTPDF ENGINE] Hy-MT3:",
                    source,
                    "->",
                    target,
                    "chunks=",
                    len(entries)
                )

            except Exception as error:
                print(
                    "[SMARTPDF HYMT3 FALLBACK]",
                    source,
                    "->",
                    target,
                    str(error)
                )
                translated_for_source = []

        # Use IndicTrans2 when the pair is not enabled or Hy-MT3 fails.
        if not translated_for_source:
            for batch_start in range(0, len(entries), MAX_BATCH_SIZE):
                batch_entries = entries[
                    batch_start:batch_start + MAX_BATCH_SIZE
                ]
                batch = [entry["text"] for entry in batch_entries]

                try:
                    response = requests.post(
                        WORKER_URL,
                        json={
                            "source_language": source,
                            "target_language": target,
                            "texts": batch
                        },
                        timeout=(15, 600)
                    )

                    response.raise_for_status()
                    data = response.json()

                    if not data.get("success"):
                        raise RuntimeError(
                            data.get("error", "Translation failed.")
                        )

                    batch_results = data.get("translations", [])

                    if len(batch_results) != len(batch):
                        raise RuntimeError(
                            "Translation response count mismatch."
                        )

                    translated_for_source.extend(batch_results)

                except requests.RequestException as error:
                    raise HTTPException(
                        status_code=503,
                        detail=(
                            "Translation worker connection failed: "
                            f"{error}"
                        )
                    )

        for entry, translated in zip(entries, translated_for_source):
            translated_lookup[entry["location"]] = translated

    # Reconstruct original task and paragraph order.
    for task_index, task in enumerate(tasks):
        paragraphs = task.get("paragraphs")

        if paragraphs is None:
            continue

        final_paragraphs = []

        for paragraph_index, paragraph in enumerate(paragraphs):
            if paragraph["mode"] == "preserve":
                final_paragraphs.append(paragraph["original"])
                continue

            translated_chunks = []

            for chunk_index, _ in enumerate(paragraph["chunks"]):
                location = (
                    task_index,
                    paragraph_index,
                    chunk_index
                )
                translated_chunks.append(
                    translated_lookup.get(location, "")
                )

            final_text = " ".join(translated_chunks).strip()

            # Apply existing Bengali-to-English glossary corrections
            # only to paragraphs detected as Bengali.
            if (
                paragraph.get("source") == "ben_Beng"
                and target == "eng_Latn"
            ):
                original_text = paragraph["original"]

                if "\u09a6\u09be\u09a6\u09c1" in original_text:
                    final_text = re.sub(
                        r"\bDaddy\b",
                        "Grandpa",
                        final_text,
                        flags=re.IGNORECASE
                    )

                if (
                    "\u0985\u09a8\u09cd\u09af\u09c7\u09b0 "
                    "\u09ac\u09bf\u09aa\u09a6\u09c7"
                ) in original_text:
                    final_text = re.sub(
                        r"\bin the danger of others\b",
                        "when others are in trouble",
                        final_text,
                        flags=re.IGNORECASE
                    )

            if paragraph.get("source") == "tam_Taml":
                final_text = apply_tamil_glossary_corrections(
                    paragraph["original"],
                    final_text,
                    target
                )


            final_paragraphs.append(final_text)

        results[task_index] = "\n\n".join(final_paragraphs)

    return results


# =========================================================
# TRANSLATE STRUCTURED PDF CONTENT
# =========================================================


def translate_content(content, source, target=None, detection_summary=None):
    # Backward compatibility:
    # translate_content(content, old_source, old_target)
    # New automatic mode:
    # translate_content(content, target_language)
    if target is None:
        target = source
        source_override = None
    else:
        source_override = source

    summary = detection_summary if detection_summary is not None else {}
    summary.clear()
    summary.update({
        "detected_languages": {},
        "translated_paragraphs": 0,
        "unchanged_target_language": 0,
        "skipped_uncertain": 0,
        "skipped_unsupported": 0
    })

    items = copy.deepcopy(content)
    tasks = []
    text_paths = []
    table_paths = []

    for item_index, item in enumerate(items):
        item_type = item.get("type")

        if item_type == "text":

            # Collect nearby text blocks as optional language context.
            neighboring_contexts = []

            for distance in range(1, len(items)):
                if len(neighboring_contexts) >= 8:
                    break

                for neighbor_index in (
                    item_index - distance,
                    item_index + distance
                ):
                    if not 0 <= neighbor_index < len(items):
                        continue

                    neighbor = items[neighbor_index]

                    if neighbor.get("type") != "text":
                        continue

                    neighbor_content = str(
                        neighbor.get("content") or ""
                    ).strip()

                    if neighbor_content:
                        neighboring_contexts.append(
                            neighbor_content
                        )

                    if len(neighboring_contexts) >= 8:
                        break

            task_id = add_translation_task(
                tasks,
                item.get("content", ""),
                target,
                source_override=source_override,
                context_text=neighboring_contexts
            )

            text_paths.append((item_index, task_id))

        elif item_type == "table":
            columns = item.get("columns") or []
            rows = item.get("rows") or []

            if not columns and rows and isinstance(rows[0], dict):
                columns = list(rows[0].keys())

            table_context_parts = [str(value) for value in columns]

            for row in rows:
                if isinstance(row, dict):
                    table_context_parts.extend(str(v) for v in row.values())
                elif isinstance(row, (list, tuple)):
                    table_context_parts.extend(str(v) for v in row)

            table_context = " ".join(table_context_parts)

            column_task_ids = [
                add_translation_task(
                    tasks,
                    column,
                    target,
                    source_override=source_override,
                    context_text=table_context
                )
                for column in columns
            ]

            original_column_map = {
                str(column): task_id
                for column, task_id in zip(columns, column_task_ids)
            }

            row_information = []

            for row in rows:
                if isinstance(row, dict):
                    entries = []

                    for key, value in row.items():
                        header_task_id = original_column_map.get(str(key))

                        if header_task_id is None:
                            header_task_id = add_translation_task(
                                tasks,
                                key,
                                target,
                                source_override=source_override,
                                context_text=table_context
                            )

                        value_task_id = add_translation_task(
                            tasks,
                            value,
                            target,
                            source_override=source_override,
                            preserve=should_preserve_cell(key, value),
                            context_text=table_context
                        )

                        entries.append((header_task_id, value_task_id))

                    row_information.append(("dict", entries))

                elif isinstance(row, (list, tuple)):
                    entries = []

                    for column_index, value in enumerate(row):
                        header = (
                            columns[column_index]
                            if column_index < len(columns)
                            else ""
                        )

                        value_task_id = add_translation_task(
                            tasks,
                            value,
                            target,
                            source_override=source_override,
                            preserve=should_preserve_cell(header, value),
                            context_text=table_context
                        )

                        entries.append(value_task_id)

                    row_information.append(("list", entries))

                else:
                    row_information.append(("other", str(row)))

            table_paths.append({
                "item_index": item_index,
                "column_ids": column_task_ids,
                "rows": row_information
            })

    task_results = execute_translation_tasks(
        tasks,
        target,
        summary
    )

    for item_index, task_id in text_paths:
        items[item_index]["content"] = task_results[task_id]

    for table_info in table_paths:
        item = items[table_info["item_index"]]

        item["columns"] = [
            task_results[task_id]
            for task_id in table_info["column_ids"]
        ]

        new_rows = []

        for row_type, entries in table_info["rows"]:
            if row_type == "dict":
                translated_row = {}

                for key_id, value_id in entries:
                    translated_row[
                        task_results[key_id]
                    ] = task_results[value_id]

                new_rows.append(translated_row)

            elif row_type == "list":
                new_rows.append([
                    task_results[task_id]
                    for task_id in entries
                ])

            else:
                new_rows.append(entries)

        item["rows"] = new_rows

    return items


# =========================================================
# HTML TABLE GENERATION
# =========================================================

def render_table(item):

    columns = item.get("columns") or []
    rows = item.get("rows") or []

    if not columns and rows and isinstance(rows[0], dict):
        columns = list(rows[0].keys())

    if not columns and not rows:
        return ""

    header_html = "".join(
        f"<th>{html.escape(str(column))}</th>"
        for column in columns
    )

    body_html = []

    for row in rows:

        if isinstance(row, dict):

            values = [
                row.get(column, "")
                for column in columns
            ]

        elif isinstance(row, (list, tuple)):

            values = list(row)

        else:
            values = [row]

        cells = "".join(
            f"<td>{html.escape(str(value or ''))}</td>"
            for value in values
        )

        body_html.append(
            f"<tr>{cells}</tr>"
        )

    return f"""
    <div class="table-container">
        <table>
            <thead><tr>{header_html}</tr></thead>
            <tbody>{''.join(body_html)}</tbody>
        </table>
    </div>
    """


# =========================================================
# GENERATE SEARCHABLE PDF WITH MICROSOFT EDGE
# =========================================================

def generate_translated_pdf(
    content,
    original_filename,
    target
):

    if not EDGE_PATH.exists():
        raise RuntimeError(
            f"Microsoft Edge not found: {EDGE_PATH}"
        )

    if not FONT_REGULAR.exists() or not FONT_BOLD.exists():
        raise RuntimeError(
            "Nirmala UI font files are missing."
        )

    regular_data = base64.b64encode(
        FONT_REGULAR.read_bytes()
    ).decode("ascii")

    bold_data = base64.b64encode(
        FONT_BOLD.read_bytes()
    ).decode("ascii")

    page_groups = {}

    for item in content:

        page_number = int(
            item.get("page_number", 1) or 1
        )

        page_groups.setdefault(
            page_number, []
        ).append(item)

    page_html = []

    for page_number in sorted(page_groups):

        blocks = []

        for item in page_groups[page_number]:

            item_type = item.get("type")

            if item_type == "text":

                text_value = str(
                    item.get("content") or ""
                )

                escaped = html.escape(text_value)
                escaped = escaped.replace("\n", "<br>")

                blocks.append(
                    f'<div class="text-block">{escaped}</div>'
                )

            elif item_type == "table":

                blocks.append(
                    render_table(item)
                )

        page_html.append(f"""
        <section class="source-page">
            {''.join(blocks)}
        </section>
        """)

    safe_stem = re.sub(
        r"[^A-Za-z0-9_-]+",
        "_",
        Path(original_filename).stem
    )[:60]

    output_name = (
        f"{safe_stem}_translated_{target}_{uuid.uuid4().hex[:8]}.pdf"
    )

    output_path = OUTPUT_DIR / output_name

    document_html = f"""
    <!DOCTYPE html>
    <html>
    <head>
    <meta charset="UTF-8">

    <style>

    @font-face {{
        font-family: SmartPDFIndic;
        src: url("data:font/ttf;base64,{regular_data}") format("truetype");
        font-weight: 400;
    }}

    @font-face {{
        font-family: SmartPDFIndic;
        src: url("data:font/ttf;base64,{bold_data}") format("truetype");
        font-weight: 700;
    }}

    @page {{
        size: A4;
        margin: 18mm 16mm;
    }}

    * {{
        box-sizing: border-box;
    }}

    body {{
        font-family: SmartPDFIndic, "Nirmala UI", sans-serif;
        font-size: 11pt;
        line-height: 1.65;
        color: #222;
    }}

    h1 {{
        font-size: 21pt;
        margin-bottom: 5px;
    }}

    h2 {{
        font-size: 13pt;
        margin: 20px 0 12px;
        padding-bottom: 5px;
        border-bottom: 1px solid #ccc;
    }}

    .document-title {{
        margin-bottom: 20px;
    }}

    .metadata {{
        font-size: 9pt;
        color: #666;
    }}

    .source-page + .source-page {{
        break-before: page;
    }}

    .text-block {{
        white-space: normal;
        overflow-wrap: anywhere;
        margin: 12px 0;
    }}

    .table-container {{
        width: 100%;
        margin: 16px 0;
    }}

    table {{
        width: 100%;
        border-collapse: collapse;
        font-size: 9pt;
    }}

    th, td {{
        border: 1px solid #bbb;
        padding: 7px;
        text-align: left;
        vertical-align: top;
        overflow-wrap: anywhere;
    }}

    th {{
        font-weight: 700;
        background: #eeeeee;
    }}

    tr {{
        break-inside: avoid;
    }}

    </style>
    </head>

    <body>

    {''.join(page_html)}

    </body>
    </html>
    """

    with sync_playwright() as playwright:

        browser = playwright.chromium.launch(
            executable_path=str(EDGE_PATH),
            headless=True
        )

        try:

            page = browser.new_page()

            page.set_content(
                document_html,
                wait_until="networkidle"
            )

            fonts_loaded = page.evaluate("""
                async () => {
                    await document.fonts.ready;
                    return document.fonts.check(
                        '16px SmartPDFIndic'
                    );
                }
            """)

            if not fonts_loaded:
                raise RuntimeError(
                    "Indic font failed to load in Microsoft Edge."
                )

            page.pdf(
                path=str(output_path),
                format="A4",
                print_background=True,
                prefer_css_page_size=True
            )

        finally:

            browser.close()

    if not output_path.exists() or output_path.stat().st_size == 0:
        raise RuntimeError(
            "Translated PDF generation failed."
        )

    return output_path


# =========================================================
# TRANSLATION PDF API
# =========================================================

@router.post("/translate-pdf")
async def translate_pdf(
    file: UploadFile = File(...),
    source_language: str = Form(...),
    target_language: str = Form(...)
):

    if not file.filename:
        raise HTTPException(
            status_code=400,
            detail="Filename is required."
        )

    if not file.filename.lower().endswith(".pdf"):
        raise HTTPException(
            status_code=400,
            detail="Only PDF files are supported."
        )

    if source_language not in SUPPORTED_LANGUAGES:
        raise HTTPException(
            status_code=400,
            detail="Unsupported source language code."
        )

    if target_language not in SUPPORTED_LANGUAGES:
        raise HTTPException(
            status_code=400,
            detail="Unsupported target language code."
        )

    pdf_bytes = await file.read()

    if not pdf_bytes:
        raise HTTPException(
            status_code=400,
            detail="Uploaded PDF is empty."
        )

    try:

        print("\nStarting translated PDF generation...")

        # 1. Extract structured text and tables.
        extracted = await run_in_threadpool(
            extract_pdf_content,
            pdf_bytes
        )

        original_content = extracted.get(
            "content", []
        )

        if not original_content:
            raise HTTPException(
                status_code=400,
                detail="No translatable text or tables found."
            )

        # 2. Translate structured content.
        translated_content = await run_in_threadpool(
            translate_content,
            original_content,
            source_language,
            target_language
        )

        # 3. Generate a separate searchable PDF.
        output_path = await run_in_threadpool(
            generate_translated_pdf,
            translated_content,
            file.filename,
            target_language
        )

        print("Translated PDF created:", output_path)

        return FileResponse(
            path=str(output_path),
            media_type="application/pdf",
            filename=output_path.name
        )

    except HTTPException:
        raise

    except Exception as error:

        print("Translation PDF error:", error)

        raise HTTPException(
            status_code=500,
            detail=f"Translation PDF generation failed: {error}"
        )



# =========================================================
# EXTRACTED CONTENT TRANSLATION API
# =========================================================

class TranslateContentRequest(BaseModel):

    content: list[dict] = Field(
        ...,
        min_length=1,
        max_length=5000
    )

    target_language: str

    original_filename: str = "document.pdf"


class DownloadTranslatedPDFRequest(BaseModel):

    content: list[dict] = Field(
        ...,
        min_length=1,
        max_length=5000
    )

    target_language: str

    original_filename: str = "document.pdf"


# =========================================================
# 1. TRANSLATE ALREADY EXTRACTED CONTENT
# =========================================================


@router.post("/translate-content")
async def translate_extracted_content(
    payload: TranslateContentRequest
):
    if payload.target_language not in SUPPORTED_LANGUAGES:
        raise HTTPException(
            status_code=400,
            detail="Unsupported target language."
        )

    try:
        print("\nTranslating extracted content with automatic language detection...")

        detection_summary = {}

        translated_content = await run_in_threadpool(
            translate_content,
            payload.content,
            payload.target_language,
            detection_summary=detection_summary
        )

        return {
            "success": True,
            "original_filename": payload.original_filename,
            "target_language": payload.target_language,
            "total_items": len(translated_content),
            "language_detection": detection_summary,
            "translated_content": translated_content
        }

    except HTTPException:
        raise

    except Exception as error:
        print("Content translation error:", error)
        raise HTTPException(
            status_code=500,
            detail=f"Content translation failed: {error}"
        )


# =========================================================
# 2. DOWNLOAD TRANSLATED CONTENT AS A NEW PDF
# =========================================================

@router.post("/download-translated-pdf")
async def download_translated_content_pdf(
    payload: DownloadTranslatedPDFRequest
):

    if payload.target_language not in SUPPORTED_LANGUAGES:
        raise HTTPException(
            status_code=400,
            detail="Unsupported target language."
        )

    try:

        print("\nGenerating PDF from translated content...")

        output_path = await run_in_threadpool(
            generate_translated_pdf,
            payload.content,
            payload.original_filename,
            payload.target_language
        )

        return FileResponse(
            path=str(output_path),
            media_type="application/pdf",
            filename=output_path.name
        )

    except HTTPException:
        raise

    except Exception as error:

        print("Translated PDF download error:", error)

        raise HTTPException(
            status_code=500,
            detail=f"Translated PDF generation failed: {error}"
        )

