

import io
import re
import uuid
import statistics
from pathlib import Path

import fitz
import pdfplumber
import pytesseract

from PIL import Image, ImageOps, ImageEnhance
from pytesseract import Output, TesseractNotFoundError

from fastapi import APIRouter, UploadFile, File, HTTPException
from fastapi.responses import FileResponse


router = APIRouter(
    prefix="/universal-extractor",
    tags=["Universal PDF Extractor"]
)


# --------------------------------------------------
# 1. CONFIGURATION
# --------------------------------------------------

TESSERACT_PATH = Path(
    r"C:\Program Files\Tesseract-OCR\tesseract.exe"
)

if TESSERACT_PATH.exists():
    pytesseract.pytesseract.tesseract_cmd = str(TESSERACT_PATH)


IMAGE_DIR = Path("extracted_images")
IMAGE_DIR.mkdir(parents=True, exist_ok=True)


# --------------------------------------------------
# 2. TEXT CLEANING
# --------------------------------------------------

def clean_text(text):

    if not text:
        return ""

    text = text.replace("\r\n", "\n").replace("\r", "\n")

    cleaned_lines = []

    for line in text.split("\n"):

        # Remove extra spaces but preserve blank lines.
        line = re.sub(r"[ \t]+", " ", line).strip()

        cleaned_lines.append(line)

    # Remove blank lines only from the beginning and end.
    while cleaned_lines and not cleaned_lines[0]:
        cleaned_lines.pop(0)

    while cleaned_lines and not cleaned_lines[-1]:
        cleaned_lines.pop()

    return "\n".join(cleaned_lines)


def clean_header(value):

    if value is None:
        return ""

    return " ".join(str(value).split()).strip()


# --------------------------------------------------
# 3. TABLE CELL CLEANING
# --------------------------------------------------

def clean_cell(value, column_name):

    if value is None:
        return ""

    value = " ".join(str(value).split())

    column = column_name.lower()

    if "email" in column:

        value = re.sub(r"\s+", "", value)

    elif "cpf" in column or "id" in column:

        if re.search(r"[A-Za-z]", value) and "-" in value:
            value = re.sub(r"\s+", "", value)

    elif "gender" in column:

        normalized = re.sub(r"\s+", "", value).lower()

        gender_values = {
            "male": "Male",
            "female": "Female",
            "femal": "Female",
            "m": "Male",
            "f": "Female"
        }

        value = gender_values.get(normalized, value)

    elif "designation" in column:

        corrections = {
            "superviso r": "Supervisor",
            "technici an": "Technician",
            "operato r": "Operator"
        }

        value = corrections.get(value.lower(), value)

    return value.strip()


# --------------------------------------------------
# 4. TABLE VALIDATION
# --------------------------------------------------

def is_valid_table(raw_table):

    if not raw_table or len(raw_table) < 3:
        return False

    rows = []

    for row in raw_table:

        if not row:
            continue

        cleaned = [
            " ".join(str(cell or "").split())
            for cell in row
        ]

        if any(cleaned):
            rows.append(cleaned)

    if len(rows) < 3:
        return False

    column_count = max(len(row) for row in rows)

    if column_count < 2 or column_count > 20:
        return False

    useful_rows = sum(
        1
        for row in rows[1:]
        if sum(bool(cell) for cell in row) >= 2
    )

    if useful_rows / max(len(rows) - 1, 1) < 0.60:
        return False

    all_cells = [
        cell
        for row in rows
        for cell in row
        if cell
    ]

    if not all_cells:
        return False

    if max(len(cell) for cell in all_cells) > 300:
        return False

    populated_columns = sum(
        1
        for index in range(column_count)
        if sum(
            1
            for row in rows
            if index < len(row) and row[index]
        ) >= 2
    )

    return populated_columns >= 2


# --------------------------------------------------
# 5. EXTRACT TABLES WITH POSITIONS
# --------------------------------------------------

def extract_page_tables(plumber_page):

    tables = []

    try:

        detected_tables = plumber_page.find_tables()

    except Exception:

        return tables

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

                    column = f"{original}_{counter}"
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

                if sum(bool(v) for v in row_data.values()) >= 2:
                    rows.append(row_data)

            if rows:

                x0, top, x1, bottom = detected_table.bbox

                tables.append({
                    "type": "table",
                    "columns": columns,
                    "rows": rows,
                    "_bbox": (x0, top, x1, bottom)
                })

        except Exception:
            continue

    return tables


# --------------------------------------------------
# 6. CHECK WHETHER A POINT IS INSIDE A TABLE
# --------------------------------------------------

def is_inside_table(x, y, table_boxes):

    for x0, top, x1, bottom in table_boxes:

        if (
            x0 <= x <= x1
            and top <= y <= bottom
        ):
            return True

    return False


# --------------------------------------------------
# 7. EXTRACT DIGITAL TEXT
#    PRESERVE LINE BREAKS AND PARAGRAPH GAPS
# --------------------------------------------------

def extract_digital_text(page, table_boxes):

    results = []

    page_data = page.get_text(
        "dict",
        sort=True
    )

    for block in page_data["blocks"]:

        if block.get("type") != 0:
            continue

        extracted_lines = []

        x0 = float("inf")
        y0 = float("inf")
        x1 = 0
        y1 = 0

        line_heights = []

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

            line_bbox = line.get("bbox")

            if not line_bbox:
                continue

            lx0, ly0, lx1, ly1 = line_bbox

            center_x = (lx0 + lx1) / 2
            center_y = (ly0 + ly1) / 2

            # Do not extract table text as normal text.
            if is_inside_table(
                center_x,
                center_y,
                table_boxes
            ):
                continue

            line_height = max(ly1 - ly0, 1)

            extracted_lines.append({
                "text": line_text,
                "x0": lx0,
                "y0": ly0,
                "x1": lx1,
                "y1": ly1,
                "height": line_height
            })

            line_heights.append(line_height)

            x0 = min(x0, lx0)
            y0 = min(y0, ly0)
            x1 = max(x1, lx1)
            y1 = max(y1, ly1)

        if not extracted_lines:
            continue

        # Sort lines by their actual vertical position.
        extracted_lines.sort(
            key=lambda item: (item["y0"], item["x0"])
        )

        formatted_lines = []

        previous_bottom = None
        previous_height = None

        for line in extracted_lines:

            if previous_bottom is not None:

                vertical_gap = line["y0"] - previous_bottom

                # Add a blank line when the PDF layout
                # indicates a paragraph separation.
                if (
                    previous_height is not None
                    and vertical_gap > previous_height * 0.60
                ):
                    formatted_lines.append("")

            formatted_lines.append(line["text"])

            previous_bottom = line["y1"]
            previous_height = line["height"]

        text = clean_text(
            "\n".join(formatted_lines)
        )

        if text:

            results.append({
                "type": "text",
                "content": text,
                "_bbox": (x0, y0, x1, y1),
                "_line_height": statistics.median(line_heights)
            })

    return results


# --------------------------------------------------
# 8. OCR TEXT WITH POSITIONS
# --------------------------------------------------

def extract_ocr_content(page, table_boxes):

    results = []

    pixmap = page.get_pixmap(
        matrix=fitz.Matrix(3, 3),
        alpha=False
    )

    image = Image.open(
        io.BytesIO(pixmap.tobytes("png"))
    )

    image = image.convert("L")
    image = ImageOps.autocontrast(image)
    image = ImageEnhance.Contrast(image).enhance(1.5)

    try:

        ocr_data = pytesseract.image_to_data(
            image,
            lang="eng",
            config="--oem 3 --psm 3",
            output_type=Output.DICT
        )

    except (TesseractNotFoundError, OSError):

        return results

    scale = 3

    lines = {}

    for index, word in enumerate(ocr_data["text"]):

        word = word.strip()

        if not word:
            continue

        try:

            confidence = float(
                ocr_data["conf"][index]
            )

        except (ValueError, TypeError):
            continue

        if confidence < 20:
            continue

        x = ocr_data["left"][index] / scale
        y = ocr_data["top"][index] / scale

        width = ocr_data["width"][index] / scale
        height = ocr_data["height"][index] / scale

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

        lines.setdefault(key, []).append({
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
            "y0": min(item["y"] for item in words),
            "y1": max(item["y1"] for item in words)
        })

        for item in words:

            block["x0"] = min(block["x0"], item["x"])
            block["y0"] = min(block["y0"], item["y"])
            block["x1"] = max(block["x1"], item["x1"])
            block["y1"] = max(block["y1"], item["y1"])

    for block in blocks.values():

        block["lines"].sort(
            key=lambda item: (
                item["y0"],
                item["line_number"]
            )
        )

        formatted_lines = []

        previous_bottom = None
        previous_height = None

        line_heights = []

        for line in block["lines"]:

            current_height = max(
                line["y1"] - line["y0"],
                1
            )

            line_heights.append(current_height)

            if previous_bottom is not None:

                gap = line["y0"] - previous_bottom

                if (
                    previous_height is not None
                    and gap > previous_height * 0.60
                ):
                    formatted_lines.append("")

            formatted_lines.append(line["text"])

            previous_bottom = line["y1"]
            previous_height = current_height

        text = clean_text(
            "\n".join(formatted_lines)
        )

        if text:

            results.append({
                "type": "text",
                "content": text,
                "_bbox": (
                    block["x0"],
                    block["y0"],
                    block["x1"],
                    block["y1"]
                ),
                "_line_height": statistics.median(line_heights)
            })

    return results


# --------------------------------------------------
# 9. EXTRACT IMAGES WITH POSITIONS
# --------------------------------------------------

def extract_page_images(page):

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

            # Avoid duplicate image placements with same bbox.
            box_key = tuple(round(value, 2) for value in bbox)

            if box_key in seen_boxes:
                continue

            seen_boxes.add(box_key)

            pixmap = page.get_pixmap(
                matrix=fitz.Matrix(2, 2),
                clip=rect,
                alpha=False
            )

            if pixmap.width < 40 or pixmap.height < 40:
                continue

            filename = f"{uuid.uuid4().hex}.png"

            image_path = IMAGE_DIR / filename

            pixmap.save(str(image_path))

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

        except Exception:
            continue

    return results


# --------------------------------------------------
# 10. SORT CONTENT BY PAGE POSITION
# --------------------------------------------------

def sort_page_content(content):

    content.sort(
        key=lambda item: (
            round(item["_bbox"][1], 2),
            round(item["_bbox"][0], 2)
        )
    )

    return content


# --------------------------------------------------
# 11. COMBINE NEARBY TEXT BLOCKS
#     USE LINE HEIGHT, NOT WHOLE BLOCK HEIGHT
# --------------------------------------------------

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

        # Only merge consecutive text blocks.
        if (
            previous["type"] == "text"
            and current["type"] == "text"
        ):

            px0, py0, px1, py1 = previous["_bbox"]
            cx0, cy0, cx1, cy1 = current["_bbox"]

            vertical_gap = cy0 - py1

            previous_line_height = previous.get(
                "_line_height",
                10
            )

            current_line_height = current.get(
                "_line_height",
                10
            )

            reference_height = max(
                previous_line_height,
                current_line_height,
                1
            )

            horizontal_overlap = (
                min(px1, cx1) - max(px0, cx0)
            )

            minimum_width = max(
                min(px1 - px0, cx1 - cx0),
                1
            )

            same_column = (
                abs(px0 - cx0) <= 35
                or horizontal_overlap / minimum_width >= 0.5
            )

            close_blocks = (
                -2 <= vertical_gap <= 3.5 * reference_height
            )

            if same_column and close_blocks:

                # Large gap means a new paragraph.
                if vertical_gap > 0.65 * reference_height:

                    separator = "\n\n"

                else:

                    separator = "\n"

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

                previous["_line_height"] = statistics.median([
                    previous_line_height,
                    current_line_height
                ])

                continue

        combined.append(current)

    return combined


# --------------------------------------------------
# 12. UNIVERSAL PDF EXTRACTION
# --------------------------------------------------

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

                plumber_page = pdf.pages[page_index]

                # A. Extract tables.
                page_tables = extract_page_tables(
                    plumber_page
                )

                table_boxes = [
                    table["_bbox"]
                    for table in page_tables
                ]

                # B. Extract selectable digital text.
                page_text = extract_digital_text(
                    page,
                    table_boxes
                )

                # C. OCR only if no digital text exists.
                if not page_text:

                    page_text = extract_ocr_content(
                        page,
                        table_boxes
                    )

                # D. Extract images.
                page_images = extract_page_images(
                    page
                )

                # E. Combine all detected content.
                page_content = (
                    page_text
                    + page_tables
                    + page_images
                )

                # F. Sort by original page position.
                page_content = sort_page_content(
                    page_content
                )

                # G. Merge nearby text blocks using
                #    their actual line height and position.
                page_content = combine_nearby_text_blocks(
                    page_content
                )

                # H. Add page number and remove internal fields.
                for item in page_content:

                    item["page_number"] = page_number

                    item.pop("_bbox", None)
                    item.pop("_line_height", None)

                    final_content.append(item)

    finally:

        document.close()

    return {
        "total_pages": total_pages,
        "content": final_content
    }


# --------------------------------------------------
# 13. VIEW EXTRACTED IMAGE
# --------------------------------------------------

@router.get("/images/{filename}")
async def view_extracted_image(filename: str):

    if Path(filename).name != filename:

        raise HTTPException(
            status_code=400,
            detail="Invalid image filename."
        )

    image_path = IMAGE_DIR / filename

    if not image_path.exists():

        raise HTTPException(
            status_code=404,
            detail="Image not found."
        )

    return FileResponse(image_path)


# --------------------------------------------------
# 14. FASTAPI EXTRACTION ENDPOINT
# --------------------------------------------------

@router.post("/extract")
async def extract_pdf(file: UploadFile = File(...)):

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

    pdf_bytes = await file.read()

    if not pdf_bytes:

        raise HTTPException(
            status_code=400,
            detail="Uploaded PDF is empty."
        )

    try:

        result = extract_pdf_content(pdf_bytes)

        return {
            "success": True,
            "filename": file.filename,
            **result
        }

    except HTTPException:

        raise

    except Exception as error:

        raise HTTPException(
            status_code=500,
            detail=f"PDF extraction failed: {str(error)}"
        )

    finally:

        await file.close()
