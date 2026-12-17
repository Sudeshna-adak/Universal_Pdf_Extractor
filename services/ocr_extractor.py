
import re
import pymupdf
import pytesseract

from PIL import Image, ImageEnhance, ImageFilter
from io import BytesIO
from collections import defaultdict
from statistics import median

from pytesseract import Output

from fastapi import APIRouter, UploadFile, File, HTTPException


router = APIRouter(
    prefix="/ocr-reader",
    tags=["OCR Reader"]
)


# -----------------------------------------
# 1. Tesseract Configuration
# -----------------------------------------

pytesseract.pytesseract.tesseract_cmd = (
    r"C:\Program Files\Tesseract-OCR\tesseract.exe"
)


# -----------------------------------------
# 2. Convert PDF Page into Image
# -----------------------------------------

def convert_page_to_image(page):

    pix = page.get_pixmap(
        dpi=300,
        alpha=False
    )

    image = Image.open(
        BytesIO(pix.tobytes("png"))
    )

    return image


# -----------------------------------------
# 3. Preprocess Image
# -----------------------------------------

def preprocess_image(image):

    image = image.convert("L")

    image = ImageEnhance.Contrast(image).enhance(1.5)

    image = image.filter(
        ImageFilter.SHARPEN
    )

    return image


# -----------------------------------------
# 4. Reconstruct OCR Layout
# -----------------------------------------

def reconstruct_ocr_layout(data):

    grouped_lines = defaultdict(list)

    count = len(data["text"])

    # Group words belonging to the same OCR line
    for i in range(count):

        word = data["text"][i].strip()

        if not word:
            continue

        try:
            confidence = float(data["conf"][i])
        except (ValueError, TypeError):
            continue

        if confidence < 0:
            continue

        key = (
            data["page_num"][i],
            data["block_num"][i],
            data["par_num"][i],
            data["line_num"][i]
        )

        grouped_lines[key].append({

            "text": word,

            "left": int(data["left"][i]),

            "top": int(data["top"][i]),

            "width": int(data["width"][i]),

            "height": int(data["height"][i])

        })

    # Sort lines from top to bottom
    lines = []

    for words in grouped_lines.values():

        words.sort(
            key=lambda item: item["left"]
        )

        line_top = min(
            word["top"] for word in words
        )

        line_bottom = max(
            word["top"] + word["height"]
            for word in words
        )

        lines.append({

            "words": words,

            "top": line_top,

            "bottom": line_bottom,

            "height": max(
                1,
                line_bottom - line_top
            )

        })

    lines.sort(
        key=lambda item: (item["top"], item["words"][0]["left"])
    )

    if not lines:
        return ""

    # Estimate normal line height
    average_height = median(
        [line["height"] for line in lines]
    )

    result = []

    previous_bottom = None

    for line in lines:

        words = line["words"]

        line_text = ""

        previous_right = None

        word_widths = [
            word["width"] / max(len(word["text"]), 1)
            for word in words
        ]

        average_char_width = median(word_widths)

        for word in words:

            if previous_right is not None:

                gap = word["left"] - previous_right

                # Preserve large horizontal gaps
                if gap > max(30, average_char_width * 3):
                    separator = "\t"
                else:
                    separator = " "

                line_text += separator

            line_text += word["text"]

            previous_right = (
                word["left"] + word["width"]
            )

        # Detect paragraph spacing
        if previous_bottom is not None:

            vertical_gap = line["top"] - previous_bottom

            if vertical_gap > average_height * 1.8:
                result.append("")

        result.append(line_text)

        previous_bottom = line["bottom"]

    return "\n".join(result).strip()


# -----------------------------------------
# 5. Extract Text Using OCR
# -----------------------------------------

def extract_text_with_ocr(image):

    processed_image = preprocess_image(image)

    data = pytesseract.image_to_data(

        processed_image,

        lang="eng",

        config="--oem 3 --psm 3",

        output_type=Output.DICT

    )

    text = reconstruct_ocr_layout(data)

    return text


# -----------------------------------------
# 6. Clean Extracted Text
# -----------------------------------------

def clean_text(text):

    # Normalize line endings
    text = text.replace("\r\n", "\n")
    text = text.replace("\r", "\n")

    # Remove excessive spaces without removing line breaks
    lines = []

    for line in text.split("\n"):

        line = re.sub(
            r"[ ]{2,}",
            " ",
            line
        ).strip()

        lines.append(line)

    text = "\n".join(lines)

    # Keep maximum two consecutive line breaks
    text = re.sub(
        r"\n{3,}",
        "\n\n",
        text
    )

    return text.strip()


# -----------------------------------------
# 7. Extract Text From PDF
# -----------------------------------------

def extract_pdf_content(document):

    all_pages = []

    for page_number, page in enumerate(document, start=1):

        # First check for existing digital text
        digital_text = page.get_text(
            "text",
            sort=True
        ).strip()

        if len(digital_text) > 30:

            extracted_text = clean_text(
                digital_text
            )

            method = "digital_text"

        else:

            # Use OCR for scanned or image-based pages
            image = convert_page_to_image(page)

            extracted_text = extract_text_with_ocr(
                image
            )

            extracted_text = clean_text(
                extracted_text
            )

            method = "tesseract_ocr"

        all_pages.append({

            "page_number": page_number,

            "extraction_method": method,

            "extracted_text": extracted_text

        })

    return all_pages


# -----------------------------------------
# 8. OCR API Endpoint
# -----------------------------------------

@router.post("/extract")
async def extract_scanned_pdf(
    file: UploadFile = File(...)
):

    if not file.filename or not file.filename.lower().endswith(".pdf"):

        raise HTTPException(
            status_code=400,
            detail="Only PDF files are allowed"
        )

    pdf_data = await file.read()

    if not pdf_data:

        raise HTTPException(
            status_code=400,
            detail="Uploaded PDF is empty"
        )

    document = None

    try:

        document = pymupdf.open(
            stream=pdf_data,
            filetype="pdf"
        )

        if document.needs_pass:

            raise HTTPException(
                status_code=400,
                detail="Password-protected PDF is not supported"
            )

        if len(document) == 0:

            raise HTTPException(
                status_code=400,
                detail="PDF contains no pages"
            )

        # Extract all pages
        pages = extract_pdf_content(document)

        # Combine page text
        full_text = "\n\n".join(

            f"--- Page {page['page_number']} ---\n"
            f"{page['extracted_text']}"

            for page in pages

        )

        return {

            "success": True,

            "status_code": 200,

            "message": "PDF extraction completed successfully",

            "filename": file.filename,

            "total_pages": len(document),

            "pages": pages,

            "full_text": full_text

        }

    except HTTPException:
        raise

    except Exception as error:

        raise HTTPException(
            status_code=400,
            detail=f"PDF extraction failed: {str(error)}"
        )

    finally:

        if document is not None:
            document.close()

        await file.close()
