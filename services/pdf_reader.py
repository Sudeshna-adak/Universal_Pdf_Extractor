
import pymupdf
import re

from fastapi import APIRouter, UploadFile, File, HTTPException


router = APIRouter(
    prefix="/pdf-reader",
    tags=["PDF Reader"]
)


# -----------------------------------------
# 1. Open PDF
# -----------------------------------------

def open_pdf(pdf_data):

    document = pymupdf.open(
        stream=pdf_data,
        filetype="pdf"
    )

    return document


# -----------------------------------------
# 2. Check whether a line is a heading
# -----------------------------------------

def is_heading(line):

    line = line.strip()

    if not line:
        return False

    # Example: 1. Executive Overview
    if re.match(
        r"^\d+(?:\.\d+)*[.)]?\s+[A-Z]",
        line
    ):
        return True

    # Example: EXECUTIVE SUMMARY
    if (
        line.isupper()
        and len(line) < 100
        and len(line.split()) <= 12
    ):
        return True

    return False


# -----------------------------------------
# 3. Check whether a line is a list item
# -----------------------------------------

def is_list_item(line):

    return bool(
        re.match(
            r"^\s*(?:[-*•▪]|\d+[.)]|[a-zA-Z][.)])\s+",
            line
        )
    )


# -----------------------------------------
# 4. Check whether a line looks like a table row
# -----------------------------------------

def is_table_row(line):

    line = line.strip()

    if not line:
        return False

    # Pipe-separated table
    if "|" in line:
        return True

    # Tab-separated table
    if "\t" in line:
        return True

    # Multiple spaces with several columns
    if re.search(r"\s{2,}", line):

        parts = [
            item.strip()
            for item in re.split(r"\s{2,}", line)
            if item.strip()
        ]

        if len(parts) >= 3:
            return True

    return False


# -----------------------------------------
# 5. Clean and format extracted text
# -----------------------------------------

def clean_text(text: str) -> str:

    if not text:
        return ""

    # Normalize line endings
    text = text.replace("\r\n", "\n")
    text = text.replace("\r", "\n")
    text = text.replace("\x00", "")
    text = text.replace("\u00a0", " ")

    # Remove unnecessary spaces
    text = re.sub(r"[ \t]+", " ", text)

    raw_lines = text.split("\n")

    lines = [
        line.strip()
        for line in raw_lines
    ]

    paragraphs = []
    current_paragraph = []

    def save_paragraph():

        if current_paragraph:

            paragraph = " ".join(current_paragraph)

            paragraph = re.sub(
                r"\s+",
                " ",
                paragraph
            ).strip()

            if paragraph:
                paragraphs.append(paragraph)

            current_paragraph.clear()

    for line in lines:

        # Empty line means paragraph boundary
        if not line:

            save_paragraph()
            continue

        # Heading
        if is_heading(line):

            save_paragraph()
            paragraphs.append(line)
            continue

        # List item
        if is_list_item(line):

            save_paragraph()
            paragraphs.append(line)
            continue

        # Table row
        if is_table_row(line):

            save_paragraph()
            paragraphs.append(line)
            continue

        # Join words broken across lines by hyphen
        if (
            current_paragraph
            and current_paragraph[-1].endswith("-")
            and line[0].islower()
        ):

            current_paragraph[-1] = (
                current_paragraph[-1][:-1] + line
            )

        else:

            current_paragraph.append(line)

    # Save remaining paragraph
    save_paragraph()

    return "\n\n".join(paragraphs).strip()


# -----------------------------------------
# 6. Extract text blocks in reading order
# -----------------------------------------

def extract_page_text(page):

    extracted_blocks = []

    # Get text as separate positioned blocks
    blocks = page.get_text(
        "blocks",
        sort=True
    )

    for block in blocks:

        # PyMuPDF block structure:
        # x0, y0, x1, y1, text, block_no, block_type

        if len(block) < 7:
            continue

        block_text = block[4]
        block_type = block[6]

        # Ignore image blocks
        if block_type != 0:
            continue

        if not block_text or not block_text.strip():
            continue

        # Clean each block separately
        cleaned_block = clean_text(block_text)

        if cleaned_block:
            extracted_blocks.append(cleaned_block)

    # Keep separate text blocks separate
    return "\n\n".join(extracted_blocks).strip()


# -----------------------------------------
# 7. Convert PDF page into image
# -----------------------------------------

def render_page(page):

    pix = page.get_pixmap(
        dpi=200,
        alpha=False
    )

    return pix.tobytes("png")


# -----------------------------------------
# 8. PDF Reader API Endpoint
# -----------------------------------------

@router.post("/extract")
async def extract_pdf(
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

        # Open PDF
        document = open_pdf(pdf_data)

        total_pages = len(document)

        if total_pages == 0:

            raise HTTPException(
                status_code=400,
                detail="PDF contains no pages"
            )

        extracted_pages = []

        # Process each page
        for page_number, page in enumerate(document):

            # Extract formatted text
            text = extract_page_text(page)

            # Render page as image
            image_data = render_page(page)

            extracted_pages.append({

                "page_number": page_number + 1,

                "extracted_text": text,

                "image_size_bytes": len(image_data)

            })

        return {

            "success": True,

            "filename": file.filename,

            "total_pages": total_pages,

            "pages": extracted_pages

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
