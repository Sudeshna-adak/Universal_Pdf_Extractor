
# import pymupdf
# import base64

# from fastapi import APIRouter, UploadFile, File, HTTPException


# router = APIRouter(
#     prefix="/image-reader",
#     tags=["Image Reader"]
# )


# # Extract images from PDF
# def extract_pdf_images(pdf_data):

#     document = pymupdf.open(
#         stream=pdf_data,
#         filetype="pdf"
#     )

#     extracted_images = {}

#     try:

#         # Visit every page
#         for page_number, page in enumerate(document):

#             # Find images present on this page
#             images = page.get_images(full=True)

#             for image in images:

#                 xref = image[0]

#                 # Avoid extracting the same image multiple times
#                 if xref in extracted_images:

#                     extracted_images[xref]["page_numbers"].append(
#                         page_number + 1
#                     )

#                     continue

#                 # Extract the actual image
#                 image_info = document.extract_image(xref)

#                 image_bytes = image_info["image"]

#                 # Convert image bytes into Base64 text
#                 image_base64 = base64.b64encode(
#                     image_bytes
#                 ).decode("utf-8")

#                 extracted_images[xref] = {

#                     "image_id": xref,

#                     "extension": image_info["ext"],

#                     "width": image_info["width"],

#                     "height": image_info["height"],

#                     "size_bytes": len(image_bytes),

#                     "page_numbers": [
#                         page_number + 1
#                     ],

#                     "image_base64": image_base64

#                 }

#         return list(extracted_images.values())

#     finally:

#         document.close()


# # Image Extraction API
# @router.post("/extract")
# async def extract_images(file: UploadFile = File(...)):

#     if not file.filename.lower().endswith(".pdf"):

#         raise HTTPException(
#             status_code=400,
#             detail="Only PDF files are allowed"
#         )

#     pdf_data = await file.read()

#     if not pdf_data:

#         raise HTTPException(
#             status_code=400,
#             detail="Uploaded PDF is empty"
#         )

#     try:

#         extracted_images = extract_pdf_images(
#             pdf_data
#         )

#         return {

#             "success": True,

#             "filename": file.filename,

#             "total_images": len(extracted_images),

#             "images": extracted_images

#         }

#     except Exception as error:

#         raise HTTPException(
#             status_code=400,
#             detail=f"Image extraction failed: {str(error)}"
#         )





import pymupdf
import os
import uuid

from pathlib import Path

from fastapi import APIRouter, UploadFile, File, HTTPException
from fastapi.responses import FileResponse


router = APIRouter(
    prefix="/image-reader",
    tags=["Image Reader"]
)


# Folder to store extracted images
IMAGE_FOLDER = (
    Path(__file__).resolve().parent.parent
    / "extracted_images"
)

IMAGE_FOLDER.mkdir(
    parents=True,
    exist_ok=True
)


# Extract images from PDF
def extract_pdf_images(pdf_data):

    document = pymupdf.open(
        stream=pdf_data,
        filetype="pdf"
    )

    extracted_images = {}

    try:

        for page_number, page in enumerate(document):

            images = page.get_images(full=True)

            for image_info in images:

                xref = image_info[0]

                # Avoid extracting the same image repeatedly
                if xref in extracted_images:

                    extracted_images[xref]["page_numbers"].append(
                        page_number + 1
                    )

                    continue

                image_data = document.extract_image(xref)

                image_bytes = image_data["image"]
                extension = image_data["ext"]

                # Generate a unique filename
                filename = (
                    f"{uuid.uuid4().hex}.{extension}"
                )

                image_path = IMAGE_FOLDER / filename

                # Save image
                with open(image_path, "wb") as image_file:

                    image_file.write(image_bytes)

                extracted_images[xref] = {

                    "image_id": xref,

                    "filename": filename,

                    "extension": extension,

                    "width": image_data["width"],

                    "height": image_data["height"],

                    "size_bytes": len(image_bytes),

                    "page_numbers": [
                        page_number + 1
                    ]

                }

        return list(extracted_images.values())

    finally:

        document.close()


# Image Extraction API
@router.post("/extract")
async def extract_images(file: UploadFile = File(...)):

    if not file.filename.lower().endswith(".pdf"):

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

    try:

        images = extract_pdf_images(pdf_data)

        # Add image viewing URL
        for image in images:

            image["image_url"] = (
                f"/image-reader/view/{image['filename']}"
            )

        return {

            "success": True,

            "filename": file.filename,

            "total_images": len(images),

            "images": images

        }

    except Exception as error:

        raise HTTPException(
            status_code=400,
            detail=f"Image extraction failed: {str(error)}"
        )


# View extracted image in browser
@router.get("/view/{filename}")
def view_image(filename: str):

    # Prevent directory traversal
    if Path(filename).name != filename:

        raise HTTPException(
            status_code=400,
            detail="Invalid filename"
        )

    image_path = IMAGE_FOLDER / filename

    if not image_path.is_file():

        raise HTTPException(
            status_code=404,
            detail="Image not found"
        )

    return FileResponse(
        path=image_path,
        media_type="image/" + image_path.suffix.lstrip(".")
    )
