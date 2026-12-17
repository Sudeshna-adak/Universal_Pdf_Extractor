
import re

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel


router = APIRouter(
    prefix="/data-cleaner",
    tags=["Data Cleaner"]
)


# Expected input structure
class Record(BaseModel):

    sl_no: int
    name: str
    cpf_no: str
    email: str
    mobile: str
    designation: str
    person_from: str
    gender: str


# Clean text values
def clean_text(value):

    if not value:
        return ""

    value = str(value)

    # Remove extra spaces
    value = re.sub(r"\s+", " ", value)

    return value.strip()


# Clean individual record
def clean_record(record):

    cleaned = {}

    cleaned["sl_no"] = record.sl_no

    cleaned["name"] = clean_text(
        record.name
    )

    cleaned["cpf_no"] = re.sub(
        r"\s+", "",
        record.cpf_no
    ).upper()

    cleaned["email"] = re.sub(
        r"\s+", "",
        record.email
    ).lower()

    cleaned["mobile"] = re.sub(
        r"\D", "",
        record.mobile
    )

    cleaned["designation"] = clean_text(
        record.designation
    )

    cleaned["person_from"] = clean_text(
        record.person_from
    )

    cleaned["gender"] = clean_text(
        record.gender
    ).capitalize()

    return cleaned


# Validate cleaned record
def validate_record(record):

    errors = []

    if not record["name"]:
        errors.append("Name is missing")

    if not re.fullmatch(
        r"DEMO-\d{3}",
        record["cpf_no"]
    ):
        errors.append("Invalid CPF number format")

    if not re.fullmatch(
        r"[^@\s]+@[^@\s]+\.[^@\s]+",
        record["email"]
    ):
        errors.append("Invalid email format")

    if not re.fullmatch(
        r"\d{10}",
        record["mobile"]
    ):
        errors.append("Invalid mobile number")

    if record["gender"] not in ["Male", "Female"]:
        errors.append("Invalid gender")

    if record["person_from"] not in [
        "ONGC",
        "Contractor",
        "Security / CISF",
        "Residents / Others"
    ]:
        errors.append("Invalid person_from value")

    return errors


# Data Cleaner API
@router.post("/clean")
def clean_extracted_data(records: list[Record]):

    cleaned_data = []

    rejected_records = []

    for record in records:

        cleaned_record = clean_record(record)

        errors = validate_record(
            cleaned_record
        )

        if errors:

            rejected_records.append({
                "sl_no": cleaned_record["sl_no"],
                "errors": errors
            })

        else:

            cleaned_data.append(
                cleaned_record
            )

    return {
        "success": True,
        "status_code": 200,
        "message": "Data cleaning completed successfully",
        "total_records": len(records),
        "valid_records": len(cleaned_data),
        "rejected_records_count": len(rejected_records),
        "data": cleaned_data,
        "rejected_records": rejected_records
    }
