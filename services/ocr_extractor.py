
import re
import pymupdf
import pytesseract

from PIL import Image, ImageEnhance, ImageFilter
from io import BytesIO
from collections import defaultdict
from statistics import median

from pytesseract import Output, TesseractNotFoundError

from fastapi import APIRouter, UploadFile, File, HTTPException


router = APIRouter(
    prefix="/ocr-reader",
    tags=["OCR Reader"]
)


# =========================================
# 1. TESSERACT CONFIGURATION
# =========================================

pytesseract.pytesseract.tesseract_cmd = (
    r"C:\Program Files\Tesseract-OCR\tesseract.exe"
)

# Currently installed language models
OCR_LANGUAGES = "eng+hin+ben+fra"


# =========================================
# 2. CONVERT PDF PAGE INTO IMAGE
# =========================================

def convert_page_to_image(page):

    pix = page.get_pixmap(
        dpi=300,
        alpha=False
    )

    image = Image.open(
        BytesIO(pix.tobytes("png"))
    )

    return image


# =========================================
# 3. IMAGE PREPROCESSING
# =========================================

def preprocess_image(image):

    image = image.convert("L")

    image = ImageEnhance.Contrast(
        image
    ).enhance(1.5)

    image = image.filter(
        ImageFilter.SHARPEN
    )

    return image


# =========================================
# 4. RECONSTRUCT OCR LAYOUT
# =========================================

def reconstruct_ocr_layout(data):

    grouped_lines = defaultdict(list)

    count = len(data["text"])

    for i in range(count):

        word = data["text"][i].strip()

        if not word:
            continue

        try:

            confidence = float(
                data["conf"][i]
            )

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
        key=lambda item: (
            item["top"],
            item["words"][0]["left"]
        )
    )

    if not lines:
        return ""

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

                if gap > max(30, average_char_width * 3):
                    separator = "\t"
                else:
                    separator = " "

                line_text += separator

            line_text += word["text"]

            previous_right = (
                word["left"] + word["width"]
            )

        if previous_bottom is not None:

            vertical_gap = (
                line["top"] - previous_bottom
            )

            if vertical_gap > average_height * 1.8:
                result.append("")

        result.append(line_text)

        previous_bottom = line["bottom"]

    return "\n".join(result).strip()


# =========================================
# 5. EXTRACT TEXT USING MULTILINGUAL OCR
# =========================================

def extract_text_with_ocr(image):

    processed_image = preprocess_image(image)

    data = pytesseract.image_to_data(

        processed_image,

        lang=OCR_LANGUAGES,

        config="--oem 3 --psm 3",

        output_type=Output.DICT

    )

    text = reconstruct_ocr_layout(data)

    return text


# =========================================
# 6. CLEAN EXTRACTED TEXT
# =========================================

def clean_text(text):

    text = text.replace("\r\n", "\n")
    text = text.replace("\r", "\n")

    lines = []

    for line in text.split("\n"):

        line = re.sub(
            r"[ ]{2,}",
            " ",
            line
        ).strip()

        lines.append(line)

    text = "\n".join(lines)

    text = re.sub(
        r"\n{3,}",
        "\n\n",
        text
    )

    return text.strip()


# =========================================
# 7. EXTRACT TEXT FROM EMBEDDED IMAGES
# =========================================

def extract_text_from_embedded_images(page):

    extracted_images = []

    # Find embedded images on the current page
    images = page.get_images(full=True)

    processed_xrefs = set()

    for image_info in images:

        xref = image_info[0]

        # Avoid duplicate image processing
        if xref in processed_xrefs:
            continue

        processed_xrefs.add(xref)

        try:

            # Extract original image from PDF
            image_data = page.parent.extract_image(
                xref
            )

            image_bytes = image_data["image"]

            # Open image
            image = Image.open(
                BytesIO(image_bytes)
            )

            image.load()

            # Convert image into RGB
            image = image.convert("RGB")

            # Extract text using OCR
            image_text = extract_text_with_ocr(
                image
            )

            image_text = clean_text(
                image_text
            )

            extracted_images.append({

                "image_xref": xref,

                "extraction_status": (
                    "text_found" if image_text
                    else "no_text_found"
                ),

                "extracted_text": image_text

            })

        except Exception as error:

            extracted_images.append({

                "image_xref": xref,

                "extraction_status": "failed",

                "extracted_text": "",

                "error": str(error)

            })

    return extracted_images


# =========================================
# 8. EXTRACT TEXT FROM PDF
# =========================================

def extract_pdf_content(document):

    all_pages = []

    for page_number, page in enumerate(
        document,
        start=1
    ):

        # Extract normal digital text
        digital_text = page.get_text(
            "text",
            sort=True
        ).strip()

        embedded_image_text = []

        if len(digital_text) > 30:

            # Digital PDF
            extracted_text = clean_text(
                digital_text
            )

            method = "digital_text"

            # Also OCR embedded images
            embedded_image_text = (
                extract_text_from_embedded_images(page)
            )

        else:

            # Scanned or image-based PDF page
            page_image = convert_page_to_image(
                page
            )

            extracted_text = extract_text_with_ocr(
                page_image
            )

            extracted_text = clean_text(
                extracted_text
            )

            method = "tesseract_ocr"

        all_pages.append({

            "page_number": page_number,

            "extraction_method": method,

            "extracted_text": extracted_text,

            "embedded_image_text": embedded_image_text

        })

    return all_pages


# =========================================
# 9. COMBINE ALL EXTRACTED TEXT
# =========================================

def combine_extracted_text(pages):

    full_text_parts = []

    for page in pages:

        page_text = (
            f"--- Page {page['page_number']} ---\n"
            f"{page['extracted_text']}"
        )

        full_text_parts.append(page_text)

        # Add embedded image OCR text
        for image in page["embedded_image_text"]:

            if image["extracted_text"]:

                full_text_parts.append(

                    "[Embedded Image Text]\n"
                    + image["extracted_text"]

                )

    return "\n\n".join(full_text_parts)


# =========================================
# 10. OCR API ENDPOINT
# =========================================

@router.post("/extract")
async def extract_scanned_pdf(
    file: UploadFile = File(...)
):

    if (
        not file.filename
        or not file.filename.lower().endswith(".pdf")
    ):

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

        # Open PDF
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
        pages = extract_pdf_content(
            document
        )

        # Combine normal text and embedded image text
        full_text = combine_extracted_text(
            pages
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

    except TesseractNotFoundError:

        raise HTTPException(
            status_code=500,
            detail="Tesseract OCR is not installed or its path is incorrect."
        )

    except Exception as error:

        raise HTTPException(
            status_code=400,
            detail=f"PDF extraction failed: {str(error)}"
        )

    finally:

        if document is not None:
            document.close()

        await file.close()
