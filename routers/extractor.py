
import io
import re
import uuid
import statistics
import json
import unicodedata
from html.parser import HTMLParser
from collections import Counter
import urllib.request
import urllib.error

from pathlib import Path

import pymupdf as fitz
import pdfplumber
import pytesseract

from PIL import Image, ImageOps, ImageEnhance
from pytesseract import Output, TesseractNotFoundError

from fastapi import APIRouter, UploadFile, File, HTTPException
from fastapi.responses import FileResponse


# =========================================================
# ROUTER CONFIGURATION
# =========================================================

router = APIRouter(
    prefix="/universal-extractor",
    tags=["Universal PDF Extractor"]
)


# =========================================================
# 1. CONFIGURATION
# =========================================================

TESSERACT_PATH = Path(
    r"C:\Program Files\Tesseract-OCR\tesseract.exe"
)

if not TESSERACT_PATH.is_file():
    raise RuntimeError(
        f"Tesseract not found: {TESSERACT_PATH}"
    )

pytesseract.pytesseract.tesseract_cmd = str(
    TESSERACT_PATH
)

BASE_DIR = Path(__file__).resolve().parent.parent

IMAGE_DIR = BASE_DIR / "extracted_images"
IMAGE_DIR.mkdir(parents=True, exist_ok=True)

OCR_CONFIG = "--oem 1 --psm 6"

INDIC_OCR_URL = "http://127.0.0.1:8081/ocr-image"
INDIC_OCR_TIMEOUT = 360

AVAILABLE_LANGUAGES = {
    "ara", "ben", "chi_sim", "deu", "eng",
    "fra", "guj", "hin", "jpn", "kan",
    "kor", "mal", "mar", "ori", "pan",
    "san", "spa", "tam", "tel", "urd"
}

SCRIPT_LANGUAGES = {
    "Bengali": "ben+eng",
    "Devanagari": "hin+mar+san+eng",
    "Gujarati": "guj+eng",
    "Gurmukhi": "pan+eng",
    "Oriya": "ori+eng",
    "Tamil": "tam+eng",
    "Telugu": "tel+eng",
    "Kannada": "kan+eng",
    "Malayalam": "mal+eng",
    "Arabic": "urd+ara+eng",
    "Latin": "eng",
    "Han": "chi_sim+eng",
    "Japanese": "jpn+eng",
    "Korean": "kor+eng"
}


# =========================================================
# 2. INSTALLED TESSERACT LANGUAGES
# =========================================================

def get_installed_languages():

    try:
        installed = set(
            pytesseract.get_languages(config="")
        )

        result = installed.intersection(
            AVAILABLE_LANGUAGES
        )

        if not result:
            raise RuntimeError(
                "No supported Tesseract OCR language models found."
            )

        return result

    except TesseractNotFoundError:
        raise RuntimeError(
            "Tesseract executable could not be accessed."
        )


INSTALLED_LANGUAGES = get_installed_languages()

print("Tesseract:", TESSERACT_PATH)
print("OCR languages:", sorted(INSTALLED_LANGUAGES))
print("Google Cloud OCR: DISABLED")
print("Primary OCR: Local IndicOCR Worker")


def validate_language(language):

    selected = [
        item
        for item in language.split("+")
        if item in INSTALLED_LANGUAGES
    ]

    if not selected:

        if "eng" in INSTALLED_LANGUAGES:
            return "eng"

        return next(iter(INSTALLED_LANGUAGES))

    return "+".join(selected)


# =========================================================
# OCR TEXT QUALITY DIAGNOSTIC
# =========================================================

def analyze_ocr_quality(text):
    """
    Detect strong repeated-character corruption in OCR output.

    This is a warning-only diagnostic.
    It never changes or deletes extracted text.
    """

    normalized = unicodedata.normalize(
        "NFC",
        str(text or "")
    ).casefold()

    letters = "".join(
        char
        for char in normalized
        if unicodedata.category(char).startswith(("L", "M"))
    )

    best = {
        "length": 0,
        "occurrences": 0,
        "coverage": 0.0
    }

    for size in range(4, 13):

        if len(letters) < size * 8:
            continue

        chunks = [
            letters[index:index + size]
            for index in range(len(letters) - size + 1)
        ]

        pattern = Counter(chunks).most_common(1)[0][0]

        # Count non-overlapping repetitions.
        occurrences = letters.count(pattern)

        coverage = (
            occurrences * size / len(letters)
        )

        if (
            occurrences >= 8
            and coverage > best["coverage"]
        ):
            best = {
                "length": size,
                "occurrences": occurrences,
                "coverage": round(coverage, 3)
            }

    warning = (
        len(letters) >= 200
        and best["occurrences"] >= 8
        and best["coverage"] >= 0.65
    )

    return {
        "status": "warning" if warning else "not_flagged",
        "letter_count": len(letters),
        "repetition": best
    }


# =========================================================
# 3. TEXT CLEANING
# =========================================================

def clean_text(text):

    if not text:
        return ""

    text = str(text)

    text = text.replace("\r\n", "\n")
    text = text.replace("\r", "\n")
    text = text.replace("\x00", "")

    lines = []

    for line in text.split("\n"):

        line = re.sub(
            r"[ \t]+",
            " ",
            line
        ).strip()

        if not line:
            lines.append("")
            continue

        # Normalize line for watermark detection.
        normalized = re.sub(
            r"[^a-z0-9 ]+",
            "",
            line.lower()
        ).strip()

        # Remove OCR watermark, including prefixes like CE.
        if re.search(
            r"scanned\s+(with|by)\s+oken\s+scanner",
            normalized,
            re.IGNORECASE
        ):
            continue

        lines.append(line)

    while lines and not lines[0]:
        lines.pop(0)

    while lines and not lines[-1]:
        lines.pop()

    return "\n".join(lines)



def clean_header(value):

    if value is None:
        return ""

    return " ".join(
        str(value).split()
    ).strip()


def clean_cell(value, column_name):

    if value is None:
        return ""

    value = " ".join(
        str(value).split()
    )

    column = str(column_name).lower()

    if "email" in column:

        value = re.sub(
            r"\s+",
            "",
            value
        )

    elif "cpf" in column or "id" in column:

        if re.search(r"[A-Za-z]", value) and "-" in value:

            value = re.sub(
                r"\s+",
                "",
                value
            )

    elif "gender" in column:

        normalized = value.replace(
            " ",
            ""
        ).lower()

        gender_values = {
            "male": "Male",
            "female": "Female",
            "femal": "Female",
            "m": "Male",
            "f": "Female"
        }

        value = gender_values.get(
            normalized,
            value
        )

    return value.strip()


# =========================================================
# 4. DETECT CORRUPTED DIGITAL TEXT
# =========================================================

def has_suspicious_digital_text(text):

    if not text:
        return False

    suspicious_chars = (
        "\ufffd",
        "\u25a1",
        "\u25a0",
        "\ue000",
        "\uf000"
    )

    if any(char in text for char in suspicious_chars):
        return True

    # Detect Bengali font-mapping corruption.
    bengali_present = any(
        "\u0980" <= char <= "\u09ff"
        for char in text
    )

    if bengali_present:

        # Unusual characters observed in the corrupted PDF.
        bengali_mapping_markers = (
            "\u01c2",
            "\u01c3",
            "\u01ec",
            "\u01ed"
        )

        if any(marker in text for marker in bengali_mapping_markers):
            return True

        # Detect digits or '=' inserted between Bengali letters.
        if re.search(
            r"[\u0980-\u09ff][0-9=][\u0980-\u09ff]",
            text
        ):
            return True

    # Existing Tamil corruption detection.
    tamil_present = any(
        "\u0b80" <= char <= "\u0bff"
        for char in text
    )

    if tamil_present:

        for index in range(1, len(text) - 1):

            previous_char = text[index - 1]
            current_char = text[index]
            next_char = text[index + 1]

            previous_is_tamil = (
                "\u0b80" <= previous_char <= "\u0bff"
            )

            next_is_tamil = (
                "\u0b80" <= next_char <= "\u0bff"
            )

            if (
                previous_is_tamil
                and next_is_tamil
                and current_char in "0123456789/."
            ):
                return True

    return False


# =========================================================

# 5. IMAGE PREPROCESSING
# =========================================================

def preprocess_image(image):

    image = image.convert("RGB")

    image = ImageOps.grayscale(image)

    image = ImageOps.autocontrast(image)

    image = ImageEnhance.Contrast(
        image
    ).enhance(1.5)

    image = ImageEnhance.Sharpness(
        image
    ).enhance(1.3)

    if image.width < 1800:

        scale = min(
            3,
            max(
                1,
                1800 // max(image.width, 1)
            )
        )

        if scale > 1:

            image = image.resize(
                (
                    image.width * scale,
                    image.height * scale
                ),
                Image.Resampling.LANCZOS
            )

    return image


# =========================================================
# 6. AUTOMATIC SCRIPT DETECTION
# =========================================================

def detect_ocr_language(image):

    fallback = validate_language("eng")

    try:

        osd = pytesseract.image_to_osd(
            image,
            config="--psm 0",
            output_type=Output.DICT
        )

        script = osd.get(
            "script",
            ""
        ).strip()

        selected = SCRIPT_LANGUAGES.get(
            script,
            "eng"
        )

        selected = validate_language(
            selected
        )

        print("Detected script:", script or "Unknown")
        print("Selected OCR language:", selected)

        return selected

    except Exception as error:

        print(
            "Script detection warning:",
            error
        )

        return fallback


def get_best_tesseract_data(image, preferred_language):

    def calculate_metrics(data):

        valid_confidences = []
        recognized_words = []

        for word, raw_confidence in zip(
            data.get("text", []),
            data.get("conf", [])
        ):

            word = str(word or "").strip()

            if word:
                recognized_words.append(word)

            try:
                confidence = float(raw_confidence)
            except (ValueError, TypeError):
                continue

            if confidence >= 0:
                valid_confidences.append(confidence)

        average_confidence = (
            sum(valid_confidences) / len(valid_confidences)
            if valid_confidences
            else 0
        )

        recognized_text = "".join(recognized_words)

        indic_characters = sum(
            1
            for char in recognized_text
            if (
                "\u0980" <= char <= "\u09FF"
                or "\u0900" <= char <= "\u097F"
            )
        )

        return (
            average_confidence,
            len(valid_confidences),
            indic_characters
        )

    # First OCR pass: use the language detected by OSD.
    primary_data = pytesseract.image_to_data(
        image,
        lang=preferred_language,
        config=OCR_CONFIG,
        output_type=Output.DICT
    )

    # Compare Bengali + Hindi + English only for these
    # likely mixed-script detection results.
    if preferred_language not in {
        "eng",
        "ben+eng",
        "hin+mar+san+eng"
    }:
        return primary_data, preferred_language

    try:

        candidate_language = validate_language(
            "ben+hin+eng"
        )

        if candidate_language != "ben+hin+eng":
            return primary_data, preferred_language

        candidate_data = pytesseract.image_to_data(
            image,
            lang=candidate_language,
            config=OCR_CONFIG,
            output_type=Output.DICT
        )

    except Exception as error:

        print(
            "Mixed-script OCR comparison warning:",
            error
        )

        return primary_data, preferred_language

    primary_avg, primary_words, primary_indic = (
        calculate_metrics(primary_data)
    )

    candidate_avg, candidate_words, candidate_indic = (
        calculate_metrics(candidate_data)
    )

    enough_coverage = (
        candidate_words >= max(
            5,
            int(primary_words * 0.50)
        )
    )

    meaningful_indic_gain = (
        candidate_indic >= primary_indic + 25
    )

    choose_candidate = (
        enough_coverage
        and meaningful_indic_gain
        and candidate_avg >= primary_avg - 12
    )

    if choose_candidate:

        print(
            "Mixed-script OCR selected:",
            candidate_language,
            "| Primary confidence:",
            round(primary_avg, 2),
            "| Combined confidence:",
            round(candidate_avg, 2),
            "| Indic characters:",
            candidate_indic
        )

        return candidate_data, candidate_language

    print(
        "Keeping primary OCR language:",
        preferred_language,
        "| Primary confidence:",
        round(primary_avg, 2),
        "| Combined confidence:",
        round(candidate_avg, 2)
    )

    return primary_data, preferred_language


# =========================================================
# 7. LOCAL TESSERACT OCR
# =========================================================

def image_to_ocr_text(image):

    original_image = image.convert("RGB")

    processed_image = preprocess_image(
        original_image
    )

    language = detect_ocr_language(
        processed_image
    )

    try:

        ocr_data, selected_language = get_best_tesseract_data(
            processed_image,
            language
        )

        line_groups = {}

        for word, block_number, paragraph_number, line_number in zip(
            ocr_data.get("text", []),
            ocr_data.get("block_num", []),
            ocr_data.get("par_num", []),
            ocr_data.get("line_num", [])
        ):

            word = str(word or "").strip()

            if not word:
                continue

            key = (
                block_number,
                paragraph_number,
                line_number
            )

            line_groups.setdefault(
                key,
                []
            ).append(word)

        text = "\n".join(
            " ".join(words)
            for words in line_groups.values()
        )

        print(
            "Embedded image OCR language:",
            selected_language
        )

        return clean_text(text)

    except TesseractNotFoundError:

        raise RuntimeError(
            "Tesseract executable not found."
        )

    except pytesseract.TesseractError as error:

        raise RuntimeError(
            f"OCR error: {error}"
        )


# =========================================================
# 8. TABLE VALIDATION
# =========================================================

def is_valid_table(raw_table):

    if not raw_table or len(raw_table) < 3:
        return False

    rows = []

    for row in raw_table:

        if not row:
            continue

        cleaned = [
            " ".join(
                str(cell or "").split()
            )
            for cell in row
        ]

        if any(cleaned):
            rows.append(cleaned)

    if len(rows) < 3:
        return False

    column_count = max(
        len(row)
        for row in rows
    )

    if column_count < 2 or column_count > 20:
        return False

    useful_rows = sum(
        1
        for row in rows[1:]
        if sum(bool(cell) for cell in row) >= 2
    )

    return (
        useful_rows / max(len(rows) - 1, 1)
        >= 0.60
    )


# =========================================================
# 9. TABLE EXTRACTION
# =========================================================

def extract_page_tables(plumber_page):

    results = []

    try:

        detected_tables = plumber_page.find_tables()

    except Exception as error:

        print(
            "Table detection warning:",
            error
        )

        return results

    for detected_table in detected_tables:

        try:

            raw_table = detected_table.extract()

            if not is_valid_table(raw_table):
                continue

            columns = []

            for index, cell in enumerate(raw_table[0]):

                column = clean_header(cell)

                if not column:
                    column = f"Column_{index + 1}"

                original = column
                counter = 2

                while column in columns:

                    column = (
                        f"{original}_{counter}"
                    )

                    counter += 1

                columns.append(column)

            rows = []

            for raw_row in raw_table[1:]:

                row_data = {}

                for index, column in enumerate(columns):

                    value = (
                        raw_row[index]
                        if index < len(raw_row)
                        else ""
                    )

                    row_data[column] = clean_cell(
                        value,
                        column
                    )

                if sum(
                    bool(value)
                    for value in row_data.values()
                ) >= 2:

                    rows.append(row_data)

            if rows:

                results.append({
                    "type": "table",
                    "columns": columns,
                    "rows": rows,
                    "_bbox": tuple(
                        detected_table.bbox
                    )
                })

        except Exception as error:

            print(
                "Table extraction warning:",
                error
            )

    return results


# =========================================================
# 10. TABLE POSITION CHECK
# =========================================================

def is_inside_table(x, y, table_boxes):

    for x0, top, x1, bottom in table_boxes:

        if (
            x0 <= x <= x1
            and top <= y <= bottom
        ):
            return True

    return False


# =========================================================
# 11. DIGITAL TEXT EXTRACTION
# =========================================================

def extract_digital_text(page, table_boxes):

    results = []

    page_data = page.get_text(
        "dict",
        sort=True
    )

    for block in page_data.get("blocks", []):

        if block.get("type") != 0:
            continue

        extracted_lines = []

        x0 = float("inf")
        y0 = float("inf")
        x1 = 0
        y1 = 0

        heights = []

        for line in block.get("lines", []):

            line_text = "".join(
                span.get("text", "")
                for span in line.get("spans", [])
            )

            line_text = re.sub(
                r"[ \t]+",
                " ",
                line_text
            ).strip()

            if not line_text:
                continue

            bbox = line.get("bbox")

            if not bbox:
                continue

            lx0, ly0, lx1, ly1 = bbox

            center_x = (lx0 + lx1) / 2
            center_y = (ly0 + ly1) / 2

            if is_inside_table(
                center_x,
                center_y,
                table_boxes
            ):
                continue

            height = max(
                ly1 - ly0,
                1
            )

            extracted_lines.append({
                "text": line_text,
                "x0": lx0,
                "y0": ly0,
                "x1": lx1,
                "y1": ly1,
                "height": height
            })

            heights.append(height)

            x0 = min(x0, lx0)
            y0 = min(y0, ly0)
            x1 = max(x1, lx1)
            y1 = max(y1, ly1)

        if not extracted_lines:
            continue

        extracted_lines.sort(
            key=lambda item: (
                item["y0"],
                item["x0"]
            )
        )

        formatted = []

        previous_bottom = None
        previous_height = None

        for line in extracted_lines:

            if previous_bottom is not None:

                gap = (
                    line["y0"] - previous_bottom
                )

                if (
                    previous_height is not None
                    and gap > previous_height * 0.60
                ):

                    formatted.append("")

            formatted.append(
                line["text"]
            )

            previous_bottom = line["y1"]
            previous_height = line["height"]

        text = clean_text(
            "\n".join(formatted)
        )

        if text:

            results.append({
                "type": "text",
                "content": text,
                "_source": "digital",
                "_bbox": (
                    x0,
                    y0,
                    x1,
                    y1
                ),
                "_line_height": statistics.median(
                    heights
                )
            })

    return results


# =========================================================
# 12. SCANNED PAGE DETECTION
# =========================================================

def has_full_page_image(page):

    page_area = (
        page.rect.width * page.rect.height
    )

    if page_area <= 0:
        return False

    try:

        for info in page.get_image_info(
            xrefs=True
        ):

            bbox = info.get("bbox")

            if not bbox:
                continue

            rect = fitz.Rect(bbox)

            image_area = (
                rect.width * rect.height
            )

            if image_area / page_area >= 0.65:
                return True

    except Exception as error:

        print(
            "Page image detection warning:",
            error
        )

    return False


# =========================================================
# 13. INDICOCR WORKER REQUEST
# =========================================================

def call_indic_ocr_worker(image_bytes):

    boundary = (
        "----IndicOCRBoundary"
        + uuid.uuid4().hex
    )

    body = (
        f"--{boundary}\r\n".encode("ascii")
        + b'Content-Disposition: form-data; name="file"; filename="page.png"\r\n'
        + b"Content-Type: image/png\r\n\r\n"
        + image_bytes
        + f"\r\n--{boundary}--\r\n".encode("ascii")
    )

    request = urllib.request.Request(
        INDIC_OCR_URL,
        data=body,
        headers={
            "Content-Type": (
                f"multipart/form-data; boundary={boundary}"
            ),
            "Accept": "application/json"
        },
        method="POST"
    )

    with urllib.request.urlopen(
        request,
        timeout=INDIC_OCR_TIMEOUT
    ) as response:

        response_bytes = response.read()

    return json.loads(
        response_bytes.decode("utf-8")
    )


# =========================================================
# 14. INDICOCR BLOCK EXTRACTION
# =========================================================

class OCRHTMLTableParser(HTMLParser):

    def __init__(self):
        super().__init__(convert_charrefs=True)

        self.table_depth = 0
        self.current_row = None
        self.current_cell = None
        self.current_cell_is_header = False
        self.current_row_has_header = False
        self.rows = []

    def handle_starttag(self, tag, attrs):

        tag = tag.lower()

        if tag == "table":
            self.table_depth += 1
            return

        if self.table_depth == 0:
            return

        if tag == "tr":
            self.current_row = []
            self.current_row_has_header = False

        elif tag in ("td", "th") and self.current_row is not None:
            self.current_cell = []
            self.current_cell_is_header = (tag == "th")

        elif tag == "br" and self.current_cell is not None:
            self.current_cell.append("\n")

    def handle_data(self, data):

        if self.current_cell is not None:
            self.current_cell.append(data)

    def handle_endtag(self, tag):

        tag = tag.lower()

        if tag in ("td", "th") and self.current_cell is not None:

            value = normalize_html_table_cell(
                "".join(self.current_cell)
            )

            if self.current_row is not None:
                self.current_row.append(value)

                if self.current_cell_is_header:
                    self.current_row_has_header = True

            self.current_cell = None
            self.current_cell_is_header = False

        elif tag == "tr" and self.current_row is not None:

            self.rows.append((
                self.current_row,
                self.current_row_has_header
            ))

            self.current_row = None

        elif tag == "table" and self.table_depth > 0:
            self.table_depth -= 1


def normalize_html_table_cell(value):

    parts = [
        re.sub(r"\s+", " ", part).strip()
        for part in str(value).split("\n")
    ]

    parts = [part for part in parts if part]

    if not parts:
        return ""

    result = parts[0]

    for part in parts[1:]:

        # Join words split across a line break.
        if (
            result.endswith("@")
            or part[0] in "@.,%:/-)]"
            or (
                len(part) <= 2
                and part.islower()
                and result
                and result[-1].isalpha()
            )
        ):
            result += part

        else:
            result += " " + part

    return re.sub(r"\s+", " ", result).strip()


def html_table_to_structured(text):

    if not text or "<table" not in text.lower():
        return None

    parser = OCRHTMLTableParser()

    try:
        parser.feed(text)
        parser.close()

    except Exception as error:
        print("OCR HTML table parsing warning:", error)
        return None

    parsed_rows = parser.rows

    if not parsed_rows:
        return None

    # Use the first TH row as the header.
    # If no TH exists, use the first row.
    header_index = next(
        (
            index
            for index, (_, has_header) in enumerate(parsed_rows)
            if has_header
        ),
        0
    )

    raw_header = parsed_rows[header_index][0]

    column_count = max(
        len(row)
        for row, _ in parsed_rows
    )

    columns = []

    for index in range(column_count):

        column = (
            raw_header[index]
            if index < len(raw_header)
            else ""
        )

        if not column:
            column = f"Column_{index + 1}"

        original = column
        counter = 2

        while column in columns:
            column = f"{original}_{counter}"
            counter += 1

        columns.append(column)

    rows = []

    # Preserve blank rows and partially filled rows.
    for row_index, (raw_row, _) in enumerate(parsed_rows):

        if row_index == header_index:
            continue

        row_data = {}

        for index, column in enumerate(columns):

            value = (
                raw_row[index]
                if index < len(raw_row)
                else ""
            )

            row_data[column] = value

        # Skip completely empty OCR table rows.
        if any(str(value or "").strip() for value in row_data.values()):
            rows.append(row_data)

    return {
        "columns": columns,
        "rows": rows
    }




def clean_repeated_ocr_artifacts(
    text,
    min_repeats=6,
    max_phrase_tokens=16
):
    """
    Collapse obvious consecutive OCR hallucination repetitions.
    Preserve paragraph line breaks and keep one original occurrence.
    """

    if not text:
        return ""

    cleaned_lines = []

    for line in str(text).split("\n"):

        if not line.strip():
            cleaned_lines.append(line)
            continue

        # Collapse abnormally long repeated numeric characters.
        line = re.sub(
            r"(?<!\d)(\d)\1{7,}(?!\d)",
            r"\1",
            line
        )

        tokens = line.split()
        cleaned_tokens = []

        index = 0

        while index < len(tokens):

            best_size = 0
            best_repeats = 0

            remaining = len(tokens) - index

            max_size = min(
                max_phrase_tokens,
                remaining // min_repeats
            )

            for size in range(1, max_size + 1):

                pattern = tokens[index:index + size]
                repeats = 1

                while (
                    index + (repeats + 1) * size <= len(tokens)
                    and tokens[
                        index + repeats * size:
                        index + (repeats + 1) * size
                    ] == pattern
                ):
                    repeats += 1

                if (
                    repeats >= min_repeats
                    and size > best_size
                ):
                    best_size = size
                    best_repeats = repeats

            if best_size:

                # Keep one copy of the repeated sequence.
                cleaned_tokens.extend(
                    tokens[index:index + best_size]
                )

                index += best_size * best_repeats

            else:

                cleaned_tokens.append(tokens[index])
                index += 1

        cleaned_lines.append(
            " ".join(cleaned_tokens)
        )

    return "\n".join(cleaned_lines)


def extract_indic_blocks(
    worker_data,
    page,
    pixmap,
    table_boxes
):

    results = []

    scale_x = pixmap.width / page.rect.width
    scale_y = pixmap.height / page.rect.height

    if scale_x <= 0 or scale_y <= 0:
        return results

    for block in worker_data.get("blocks", []):

        raw_text = str(block.get("text") or "")

        bbox = block.get("bbox_xyxy")

        if not bbox or len(bbox) != 4:
            continue

        try:
            px0, py0, px1, py1 = map(float, bbox)

        except (TypeError, ValueError):
            continue

        x0 = px0 / scale_x
        y0 = py0 / scale_y
        x1 = px1 / scale_x
        y1 = py1 / scale_y

        center_x = (x0 + x1) / 2
        center_y = (y0 + y1) / 2

        # Avoid duplicating tables already extracted by pdfplumber.
        if is_inside_table(center_x, center_y, table_boxes):
            continue

        block_label = str(block.get("label") or "").lower()
        block_type = str(block.get("type") or "").lower()

        is_table_block = (
            "table" in block_label
            or "table" in block_type
            or "<table" in raw_text.lower()
        )

        # Convert IndicOCR HTML tables into frontend-compatible data.
        if is_table_block:

            table_data = html_table_to_structured(raw_text)

            if table_data:

                results.append({
                    "type": "table",
                    "columns": table_data["columns"],
                    "rows": table_data["rows"],
                    "_source": "indic_ocr",
                    "_bbox": (x0, y0, x1, y1)
                })

                continue

        # Normal OCR text block.
        text = clean_text(raw_text)

        if not text:
            continue

        cleaned_text = clean_repeated_ocr_artifacts(text)

        if cleaned_text != text:

            print(
                "IndicOCR repetition cleanup applied to block:",
                block.get("order", "unknown")
            )

        text = cleaned_text

        results.append({
            "type": "text",
            "content": text,
            "_source": "indic_ocr",
            "_bbox": (x0, y0, x1, y1),
            "_line_height": max(y1 - y0, 10)
        })

    return results


# =========================================================
# 15. FULL PAGE TESSERACT FALLBACK
# =========================================================

def extract_tesseract_page_content(
    image_bytes,
    page,
    table_boxes
):

    results = []

    image = Image.open(
        io.BytesIO(image_bytes)
    )

    image = preprocess_image(image)

    language = detect_ocr_language(
        image
    )

    try:

        ocr_data, language = get_best_tesseract_data(
            image,
            language
        )

    except TesseractNotFoundError:

        raise RuntimeError(
            "Tesseract executable not found."
        )

    except pytesseract.TesseractError as error:

        raise RuntimeError(
            f"Tesseract full page OCR failed: {error}"
        )

    actual_scale_x = (
        image.width / page.rect.width
    )

    actual_scale_y = (
        image.height / page.rect.height
    )

    if actual_scale_x <= 0 or actual_scale_y <= 0:
        return results

    lines = {}

    for index, word in enumerate(
        ocr_data["text"]
    ):

        word = word.strip()

        if not word:
            continue

        try:

            confidence = float(
                ocr_data["conf"][index]
            )

        except (ValueError, TypeError):

            continue

        if confidence < 0:
            continue

        x = (
            ocr_data["left"][index]
            / actual_scale_x
        )

        y = (
            ocr_data["top"][index]
            / actual_scale_y
        )

        width = (
            ocr_data["width"][index]
            / actual_scale_x
        )

        height = (
            ocr_data["height"][index]
            / actual_scale_y
        )

        center_x = x + width / 2
        center_y = y + height / 2

        if is_inside_table(
            center_x,
            center_y,
            table_boxes
        ):
            continue

        key = (
            ocr_data["block_num"][index],
            ocr_data["par_num"][index],
            ocr_data["line_num"][index]
        )

        lines.setdefault(
            key,
            []
        ).append({
            "text": word,
            "x": x,
            "y": y,
            "x1": x + width,
            "y1": y + height
        })

    blocks = {}

    for key, words in lines.items():

        words.sort(
            key=lambda item: item["x"]
        )

        line_text = " ".join(
            item["text"]
            for item in words
        )

        block_key = key[:2]

        block = blocks.setdefault(
            block_key,
            {
                "lines": [],
                "x0": float("inf"),
                "y0": float("inf"),
                "x1": 0,
                "y1": 0
            }
        )

        block["lines"].append({
            "line_number": key[2],
            "text": line_text,
            "y0": min(
                item["y"]
                for item in words
            ),
            "y1": max(
                item["y1"]
                for item in words
            )
        })

        for item in words:

            block["x0"] = min(
                block["x0"],
                item["x"]
            )

            block["y0"] = min(
                block["y0"],
                item["y"]
            )

            block["x1"] = max(
                block["x1"],
                item["x1"]
            )

            block["y1"] = max(
                block["y1"],
                item["y1"]
            )

    for block in blocks.values():

        block["lines"].sort(
            key=lambda item: (
                item["y0"],
                item["line_number"]
            )
        )

        formatted = []

        previous_bottom = None
        previous_height = None

        heights = []

        for line in block["lines"]:

            current_height = max(
                line["y1"] - line["y0"],
                1
            )

            heights.append(
                current_height
            )

            if previous_bottom is not None:

                gap = (
                    line["y0"] - previous_bottom
                )

                if (
                    previous_height is not None
                    and gap > previous_height * 0.60
                ):

                    formatted.append("")

            formatted.append(
                line["text"]
            )

            previous_bottom = line["y1"]
            previous_height = current_height

        text = clean_text(
            "\n".join(formatted)
        )

        if text:

            results.append({
                "type": "text",
                "content": text,
                "_source": "full_page_ocr",
                "_bbox": (
                    block["x0"],
                    block["y0"],
                    block["x1"],
                    block["y1"]
                ),
                "_line_height": statistics.median(
                    heights
                )
            })

    return results


# =========================================================

def remove_ocr_duplicates(ocr_items, digital_items):
    """
    Remove OCR blocks only when both text and page position
    strongly match an existing digital text block.
    Repeated text at different positions is preserved.
    """

    from difflib import SequenceMatcher
    import re
    import unicodedata

    def normalize(value):
        value = unicodedata.normalize("NFKC", value or "")
        return re.sub(r"\s+", "", value).casefold()

    def overlap_ratio(box_a, box_b):
        ax0, ay0, ax1, ay1 = box_a
        bx0, by0, bx1, by1 = box_b

        ix = max(0, min(ax1, bx1) - max(ax0, bx0))
        iy = max(0, min(ay1, by1) - max(ay0, by0))

        intersection = ix * iy

        area_a = max(0, ax1 - ax0) * max(0, ay1 - ay0)
        area_b = max(0, bx1 - bx0) * max(0, by1 - by0)

        smaller_area = min(area_a, area_b)

        if smaller_area <= 0:
            return 0

        return intersection / smaller_area

    digital_blocks = []

    for item in digital_items:
        if item.get("type") != "text":
            continue

        box = item.get("_bbox")
        text = normalize(item.get("content", ""))

        if box and text:
            digital_blocks.append((text, box))

    filtered = []

    for item in ocr_items:
        if item.get("type") != "text":
            filtered.append(item)
            continue

        ocr_text = normalize(item.get("content", ""))
        ocr_box = item.get("_bbox")

        if not ocr_text or not ocr_box:
            filtered.append(item)
            continue

        duplicate = False

        for digital_text, digital_box in digital_blocks:

            position_match = overlap_ratio(
                ocr_box,
                digital_box
            )

            if position_match < 0.20:
                continue

            similarity = SequenceMatcher(
                None,
                ocr_text,
                digital_text
            ).ratio()

            if similarity >= 0.72:
                duplicate = True
                break

        if not duplicate:
            filtered.append(item)

    removed = len(ocr_items) - len(filtered)

    if removed:
        print(
            f"Duplicate OCR blocks removed: {removed}"
        )

    return filtered


# 16. FULL PAGE OCR
# =========================================================

def extract_ocr_content(page, table_boxes):

    results = []

    # Render page at 3x for handwriting accuracy.
    # Do not reduce this scale without testing accuracy.

    pixmap = page.get_pixmap(
        matrix=fitz.Matrix(3, 3),
        alpha=False
    )

    image_bytes = pixmap.tobytes("png")

    # -----------------------------------------------------
    # PRIMARY OCR: LOCAL INDICOCR WORKER
    # -----------------------------------------------------

    try:

        print(
            "Trying local IndicOCR Worker..."
        )

        worker_data = call_indic_ocr_worker(
            image_bytes
        )

        if worker_data.get("success"):

            results = extract_indic_blocks(
                worker_data,
                page,
                pixmap,
                table_boxes
            )

            if results:

                print(
                    "IndicOCR successful:",
                    len(results),
                    "text blocks"
                )

                return results

            # Markdown fallback when block coordinates are missing.
            markdown = clean_text(
                worker_data.get("extracted_text") or ""
            )

            if markdown:

                print(
                    "IndicOCR returned markdown output."
                )

                return [{
                    "type": "text",
                    "content": markdown,
                    "_source": "indic_ocr",
                    "_bbox": (
                        0,
                        0,
                        page.rect.width,
                        page.rect.height
                    ),
                    "_line_height": 10
                }]

            print(
                "IndicOCR returned no usable text. "
                "Trying Tesseract."
            )

        else:

            print(
                "IndicOCR returned unsuccessful response."
            )

    except Exception as error:

        print(
            "IndicOCR Worker warning:",
            error
        )

        print(
            "Falling back to local Tesseract."
        )

    # -----------------------------------------------------
    # FALLBACK OCR: LOCAL TESSERACT
    # -----------------------------------------------------

    return extract_tesseract_page_content(
        image_bytes,
        page,
        table_boxes
    )


# =========================================================
# 17. EMBEDDED IMAGE EXTRACTION AND OCR
# =========================================================

def extract_page_images(page, run_ocr=True):

    results = []

    try:

        image_infos = page.get_image_info(
            xrefs=True
        )

    except Exception:

        return results

    seen_boxes = set()

    for info in image_infos:

        try:

            bbox = info.get("bbox")

            if not bbox:
                continue

            rect = fitz.Rect(bbox)

            if rect.is_empty or rect.is_infinite:
                continue

            box_key = tuple(
                round(value, 2)
                for value in bbox
            )

            if box_key in seen_boxes:
                continue

            seen_boxes.add(
                box_key
            )

            pixmap = page.get_pixmap(
                matrix=fitz.Matrix(2, 2),
                clip=rect,
                alpha=False
            )

            if (
                pixmap.width < 40
                or pixmap.height < 40
            ):
                continue

            filename = (
                f"{uuid.uuid4().hex}.png"
            )

            image_path = (
                IMAGE_DIR / filename
            )

            pixmap.save(
                str(image_path)
            )

            results.append({
                "type": "image",
                "filename": filename,
                "format": "png",
                "width": pixmap.width,
                "height": pixmap.height,
                "image_url": (
                    f"/universal-extractor/images/{filename}"
                ),
                "_bbox": tuple(bbox)
            })

            # Avoid duplicate OCR on full-page scanned images.
            if run_ocr:

                image = Image.open(
                    io.BytesIO(
                        pixmap.tobytes("png")
                    )
                )

                image_text = image_to_ocr_text(
                    image
                )

                if (
                    image_text
                    and len(image_text.strip()) >= 3
                ):

                    results.append({
                        "type": "text",
                        "content": image_text,
                        "_source": "embedded_image_ocr",
                        "_bbox": tuple(bbox),
                        "_line_height": 10
                    })

        except Exception as error:

            print(
                "Embedded image warning:",
                error
            )

    return results


# =========================================================
# 18. SORT CONTENT IN PAGE ORDER
# =========================================================

def sort_page_content(content):

    content.sort(
        key=lambda item: (
            round(item["_bbox"][1], 2),
            round(item["_bbox"][0], 2)
        )
    )

    return content


# =========================================================
# 19. COMBINE NEARBY TEXT BLOCKS
# =========================================================

def combine_nearby_text_blocks(content):

    if not content:
        return content

    combined = []

    for item in content:

        current = dict(item)

        if not combined:

            combined.append(current)
            continue

        previous = combined[-1]

        if (
            previous["type"] == "text"
            and current["type"] == "text"
            and previous.get("_source")
            == current.get("_source")
        ):

            px0, py0, px1, py1 = previous["_bbox"]

            cx0, cy0, cx1, cy1 = current["_bbox"]

            vertical_gap = cy0 - py1

            previous_height = previous.get(
                "_line_height",
                10
            )

            current_height = current.get(
                "_line_height",
                10
            )

            reference_height = max(
                previous_height,
                current_height,
                1
            )

            overlap = (
                min(px1, cx1)
                - max(px0, cx0)
            )

            minimum_width = max(
                min(
                    px1 - px0,
                    cx1 - cx0
                ),
                1
            )

            same_column = (
                abs(px0 - cx0) <= 35
                or overlap / minimum_width >= 0.5
            )

            close_blocks = (
                -2 <= vertical_gap
                <= 3.5 * reference_height
            )

            if same_column and close_blocks:

                separator = (
                    "\n\n"
                    if vertical_gap
                    > 0.65 * reference_height
                    else "\n"
                )

                previous["content"] = (
                    previous["content"].rstrip()
                    + separator
                    + current["content"].lstrip()
                )

                previous["_bbox"] = (
                    min(px0, cx0),
                    min(py0, cy0),
                    max(px1, cx1),
                    max(py1, cy1)
                )

                previous["_line_height"] = (
                    statistics.median([
                        previous_height,
                        current_height
                    ])
                )

                combined[-1] = previous

                continue

        combined.append(current)

    return combined


# =========================================================
# 20. MAIN PDF EXTRACTION
# =========================================================

def extract_pdf_content(pdf_bytes):

    try:

        document = fitz.open(
            stream=pdf_bytes,
            filetype="pdf"
        )

    except Exception:

        raise HTTPException(
            status_code=400,
            detail="Invalid or unreadable PDF file."
        )

    if document.needs_pass:

        document.close()

        raise HTTPException(
            status_code=400,
            detail="Password-protected PDF is not supported."
        )

    total_pages = document.page_count

    if total_pages == 0:

        document.close()

        raise HTTPException(
            status_code=400,
            detail="PDF contains no pages."
        )

    final_content = []

    try:

        with pdfplumber.open(
            io.BytesIO(pdf_bytes)
        ) as pdf:

            if len(pdf.pages) != total_pages:

                raise HTTPException(
                    status_code=400,
                    detail="PDF page count mismatch."
                )

            for page_index, page in enumerate(document):

                page_number = page_index + 1

                try:

                    plumber_page = pdf.pages[
                        page_index
                    ]

                    print(
                        f"Processing page "
                        f"{page_number}/{total_pages}"
                    )

                    # A. Extract tables.
                    page_tables = extract_page_tables(
                        plumber_page
                    )

                    table_boxes = [
                        table["_bbox"]
                        for table in page_tables
                    ]

                    # B. Extract digital text.
                    page_text = extract_digital_text(
                        page,
                        table_boxes
                    )

                    digital_length = sum(
                        len(item["content"])
                        for item in page_text
                    )

                    digital_combined = "\n".join(
                        item["content"]
                        for item in page_text
                    )

                    # C. Conservative blank-page detection.
                    if digital_length == 0:

                        try:

                            preview_pix = page.get_pixmap(
                                matrix=fitz.Matrix(0.75, 0.75),
                                colorspace=fitz.csGRAY,
                                alpha=False
                            )

                            preview_image = Image.frombytes(
                                "L",
                                (
                                    preview_pix.width,
                                    preview_pix.height
                                ),
                                preview_pix.samples
                            )

                            histogram = (
                                preview_image.histogram()
                            )

                            visible_pixels = sum(
                                histogram[:254]
                            )

                            total_pixels = (
                                preview_pix.width
                                * preview_pix.height
                            )

                            visible_ratio = (
                                visible_pixels
                                / max(total_pixels, 1)
                            )

                            if visible_ratio < 0.00005:

                                print(
                                    f"Page {page_number}: "
                                    "Visually blank page; "
                                    "skipping OCR."
                                )

                                continue

                        except Exception as blank_error:

                            print(
                                f"Page {page_number}: "
                                f"blank check warning: {blank_error}"
                            )

                    # D. Detect corrupted digital text.
                    suspicious_text = (
                        has_suspicious_digital_text(
                            digital_combined
                        )
                    )

                    # E. Detect scanned page.
                    full_page_scan = (
                        has_full_page_image(page)
                    )

                    # F. Extract embedded images.
                    page_images = extract_page_images(
                        page,
                        run_ocr=not full_page_scan
                    )

                    embedded_ocr = [
                        item
                        for item in page_images
                        if item["type"] == "text"
                    ]

                    # G. Decide whether full-page OCR is needed.
                    should_run_full_ocr = (

                        digital_length < 80

                        or suspicious_text

                        or (
                            full_page_scan
                            and digital_length < 300
                        )

                        or (
                            not embedded_ocr
                            and digital_length < 300
                        )
                    )

                    if should_run_full_ocr:

                        if full_page_scan:
                            # Avoid duplicate full-page image OCR.
                            page_images = [
                                item
                                for item in page_images
                                if item["type"] == "image"
                            ]

                        ocr_text = extract_ocr_content(
                            page,
                            table_boxes
                        )

                        # Avoid mixing poor embedded-image Tesseract OCR
                        # with successful full-page IndicOCR on scan-only pages.
                        indic_page_ocr_succeeded = any(
                            item.get("type") == "text"
                            and item.get("_source") == "indic_ocr"
                            and str(item.get("content") or "").strip()
                            for item in ocr_text
                        )

                        if digital_length < 80 and indic_page_ocr_succeeded:

                            removed_embedded_ocr = sum(
                                1
                                for item in page_images
                                if (
                                    item.get("type") == "text"
                                    and item.get("_source") == "embedded_image_ocr"
                                )
                            )

                            page_images = [
                                item
                                for item in page_images
                                if not (
                                    item.get("type") == "text"
                                    and item.get("_source") == "embedded_image_ocr"
                                )
                            ]

                            print(
                                f"Page {page_number}: "
                                f"Using IndicOCR full-page result; "
                                f"removed {removed_embedded_ocr} "
                                "overlapping embedded-image Tesseract OCR blocks."
                            )

                        ocr_length = 0

                        for item in ocr_text:

                            if item.get('type') == 'text':

                                ocr_length += len(
                                    str(item.get('content') or '')
                                )

                            elif item.get('type') == 'table':

                                columns = item.get('columns') or []
                                rows = item.get('rows') or []

                                ocr_length += sum(
                                    len(str(column or ''))
                                    for column in columns
                                )

                                for row in rows:

                                    if isinstance(row, dict):
                                        values = row.values()
                                    elif isinstance(row, (list, tuple)):
                                        values = row
                                    else:
                                        values = []

                                    ocr_length += sum(
                                        len(str(value or ''))
                                        for value in values
                                    )

                        if suspicious_text and ocr_length >= 10:

                            ocr_text_for_validation = "\n".join(
                                str(item.get("content") or "")
                                for item in ocr_text
                                if item.get("type") == "text"
                            )

                            original_digital_text = str(
                                digital_combined or ""
                            )

                            original_bengali_count = sum(
                                1
                                for char in original_digital_text
                                if "\u0980" <= char <= "\u09FF"
                            )

                            original_hindi_count = sum(
                                1
                                for char in original_digital_text
                                if "\u0900" <= char <= "\u097F"
                            )

                            ocr_bengali_count = sum(
                                1
                                for char in ocr_text_for_validation
                                if "\u0980" <= char <= "\u09FF"
                            )

                            ocr_hindi_count = sum(
                                1
                                for char in ocr_text_for_validation
                                if "\u0900" <= char <= "\u097F"
                            )

                            ocr_is_usable = (
                                len(ocr_text_for_validation.strip()) >= 10

                                and not has_suspicious_digital_text(
                                    ocr_text_for_validation
                                )

                                and (
                                    original_bengali_count < 5
                                    or ocr_bengali_count >= 5
                                )

                                and (
                                    original_hindi_count < 5
                                    or ocr_hindi_count >= 5
                                )
                            )

                            if ocr_is_usable:

                                print(
                                    f"Page {page_number}: "
                                    "OCR quality checks passed. "
                                    "Replacing suspicious digital text."
                                )

                                page_text = ocr_text

                            else:

                                print(
                                    f"Page {page_number}: "
                                    "OCR quality checks failed. "
                                    "Preserving original digital text."
                                )

                        elif ocr_length > 0:
                            # Remove OCR blocks that duplicate existing digital text.
                            unique_ocr_text = remove_ocr_duplicates(
                                ocr_text,
                                page_text
                            )

                            page_text.extend(unique_ocr_text)

                    # H. Combine all page content.
                    page_content = (
                        page_text
                        + page_tables
                        + page_images
                    )

                    # I. Sort by page position.
                    page_content = sort_page_content(
                        page_content
                    )

                    
                    # J. Combine ALL text blocks into ONE block per page.
                    # Keep tables and images separate.

                    text_items = [
                        item
                        for item in page_content
                        if item.get("type") == "text"
                    ]

                    if text_items:

                        merged_text = dict(text_items[0])

                        text_parts = [
                            item.get("content", "").strip()
                            for item in text_items
                            if item.get("content", "").strip()
                        ]

                        merged_text["content"] = "\n\n".join(
                            text_parts
                        )

                        # Analyze OCR-generated text only.
                        # Digital-only PDF text is not assessed.

                        ocr_sources = {
                            "indic_ocr",
                            "full_page_ocr",
                            "embedded_image_ocr"
                        }

                        ocr_text_parts = [
                            item.get("content", "").strip()
                            for item in text_items
                            if item.get("_source") in ocr_sources
                            and item.get("content", "").strip()
                        ]

                        if ocr_text_parts:
                            merged_text["ocr_quality"] = (
                                analyze_ocr_quality(
                                    "\n\n".join(ocr_text_parts)
                                )
                            )


                        # Merge bounding boxes.
                        valid_boxes = [
                            item.get("_bbox")
                            for item in text_items
                            if item.get("_bbox")
                            and len(item["_bbox"]) == 4
                        ]

                        if valid_boxes:
                            merged_text["_bbox"] = (
                                min(box[0] for box in valid_boxes),
                                min(box[1] for box in valid_boxes),
                                max(box[2] for box in valid_boxes),
                                max(box[3] for box in valid_boxes)
                            )

                        # Keep the merged text at the position
                        # of the first text block.
                        combined_page_content = []
                        text_inserted = False

                        for item in page_content:

                            if item.get("type") == "text":

                                if not text_inserted:
                                    combined_page_content.append(
                                        merged_text
                                    )
                                    text_inserted = True

                            else:
                                combined_page_content.append(item)

                        page_content = combined_page_content


                    # K. Remove internal metadata.
                    page_items = []

                    for item in page_content:

                       
                        # Skip standalone page-number OCR text.
                        if item.get("type") == "text":

                            text_value = str(
                                item.get("content") or ""
                            ).strip()

                            if re.fullmatch(
                                r"\$\$\s*\d{1,5}\s*\$\$",
                                text_value
                            ):
                                continue

                        item["page_number"] = (
                            page_number
                        )

                        item.pop("_bbox", None)
                        item.pop("_line_height", None)
                        item.pop("_source", None)

                        page_items.append(item)

                    final_content.extend(
                        page_items
                    )

                    if not page_items:

                        print(
                            f"Page {page_number}: "
                            "No extractable content."
                        )

                except Exception as page_error:

                    print(
                        f"Page {page_number} failed: "
                        f"{page_error}. "
                        "Continuing to next page."
                    )

                    continue

    finally:

        document.close()

    return {
        "total_pages": total_pages,
        "content": final_content
    }


# =========================================================
# 21. VIEW EXTRACTED IMAGE
# =========================================================

@router.get("/images/{filename}")
async def view_extracted_image(filename: str):

    if Path(filename).name != filename:

        raise HTTPException(
            status_code=400,
            detail="Invalid image filename."
        )

    image_path = IMAGE_DIR / filename

    if not image_path.is_file():

        raise HTTPException(
            status_code=404,
            detail="Image not found."
        )

    return FileResponse(
        image_path,
        media_type="image/png"
    )


# =========================================================
# 22. PDF EXTRACTION API
# =========================================================

@router.post("/extract")
async def extract_pdf(
    file: UploadFile = File(...)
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

    try:

        pdf_bytes = await file.read()

        if not pdf_bytes:

            raise HTTPException(
                status_code=400,
                detail="Uploaded PDF is empty."
            )

        result = extract_pdf_content(
            pdf_bytes
        )

        # Convert extracted content into a simple row array.
        content_items = result.pop("content", [])
        flat_rows = []

        for item in content_items:

            item_type = item.get("type")

            if item_type == "table":

                for table_row in item.get("rows", []):

                    if not isinstance(table_row, dict):
                        continue

                    clean_row = {
                        str(key): value
                        for key, value in table_row.items()
                    }

                    if any(
                        str(value or "").strip()
                        for value in clean_row.values()
                    ):
                        flat_rows.append(clean_row)

            elif item_type == "text":

                text_value = str(
                    item.get("content") or ""
                ).strip()

                if text_value:
                    flat_rows.append({
                        "Text": text_value
                    })

            # Image objects are intentionally omitted.

        # Keep structured content for optional translation.
        # Preserve the existing flattened row response for the frontend.
        result["content"] = content_items
        result["row"] = flat_rows

        return {
            "success": True,
            "filename": file.filename,
            **result
        }

    except HTTPException:

        raise

    except Exception as error:

        print(
            "PDF extraction error:",
            error
        )

        raise HTTPException(
            status_code=500,
            detail=(
                f"PDF extraction failed: {str(error)}"
            )
        )

    finally:

        await file.close()
