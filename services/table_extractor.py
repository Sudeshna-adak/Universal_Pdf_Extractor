
import pdfplumber
import io
import re

from fastapi import APIRouter, UploadFile, File, HTTPException


router = APIRouter(
    prefix="/table-reader",
    tags=["Table Reader"]
)


# Clean text inside a table cell
def clean_cell(value):

    if value is None:
        return ""

    value = str(value).strip()  #spaces remove

    # Split text into lines
    lines = [
        line.strip()
        for line in value.splitlines()
        if line.strip()
    ]

    if not lines:
        return ""    

    result = lines[0]
# 1stline removeand othersline 
    for next_line in lines[1:]:

        
        if (
            len(next_line) == 1
            or re.search(r"[-@.]$", result)
            or re.fullmatch(r"\d+", next_line)
            and re.search(r"\d$", result)
        ):
            result += next_line

        else:
            result += " " + next_line

    result = re.sub(r"\s+", " ", result)

    return result.strip()


# Check whether a row contains useful data
def is_valid_row(row):

    if not row:
        return False

    values = [
        cell for cell in row
        if cell is not None and str(cell).strip()
    ]

    return len(values) >= 2


# Remove empty rows and columns
def clean_table(table):

    if not table:
        return []

    cleaned_rows = []

    for row in table:

        if not is_valid_row(row):
            continue

        cleaned_row = [
            clean_cell(cell)
            for cell in row
        ]

        cleaned_rows.append(cleaned_row)

    if not cleaned_rows:
        return []

    # Find columns containing useful data
    max_columns = max(
        len(row)
        for row in cleaned_rows
    )

    valid_columns = []

    for column_index in range(max_columns):

        has_data = any(
            column_index < len(row)
            and row[column_index].strip()
            for row in cleaned_rows
        )

        if has_data:
            valid_columns.append(column_index)

    # Keep only useful columns
    final_table = []

    for row in cleaned_rows:

        cleaned_row = [
            row[index] if index < len(row) else ""
            for index in valid_columns
        ]

        final_table.append(cleaned_row)

    return final_table


# Make column names unique
def make_unique_columns(columns):

    unique_columns = []
    used_names = {}

    for index, column in enumerate(columns):

        name = clean_cell(column)

        if not name:
            name = f"Column_{index + 1}"

        if name in used_names:

            used_names[name] += 1

            name = (
                f"{name}_{used_names[name]}"
            )

        else:
            used_names[name] = 1

        unique_columns.append(name)

    return unique_columns


# Convert table into structured JSON
def convert_table_to_json(table):

    if len(table) < 2:
        return None

    # First row becomes column headers
    columns = make_unique_columns(
        table[0]
    )

    rows = []

    # Remaining rows become records
    for row in table[1:]:

        record = {}

        for index, column in enumerate(columns):

            value = (
                row[index]
                if index < len(row)
                else ""
            )

            record[column] = value

        # Ignore completely empty records
        if any(value for value in record.values()):
            rows.append(record)

    if not rows:
        return None

    return {
        "columns": columns,
        "rows": rows
    }


# Extract tables from PDF
def extract_pdf_tables(pdf_data):

    extracted_tables = []

    with pdfplumber.open(
        io.BytesIO(pdf_data)
    ) as pdf:

        for page_number, page in enumerate(pdf.pages):

            tables = page.extract_tables()

            valid_tables = []

            for table in tables:

                cleaned_table = clean_table(table)

                if len(cleaned_table) < 2:
                    continue

                if len(cleaned_table[0]) < 2:
                    continue

                useful_cells = sum(
                    1
                    for row in cleaned_table
                    for cell in row
                    if cell.strip()
                )

                if useful_cells < 4:  #nonempty cell 4 kom
                    continue

                structured_table = convert_table_to_json(
                    cleaned_table
                )

                if structured_table:

                    valid_tables.append(
                        structured_table
                    )

            if valid_tables:

                extracted_tables.append({
                    "page_number": page_number + 1,
                    "tables": valid_tables
                })

    return extracted_tables


# Table Extraction API
@router.post("/extract")
async def extract_tables(file: UploadFile = File(...)):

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

        tables = extract_pdf_tables(pdf_data)

        total_tables = sum(
            len(item["tables"])
            for item in tables
        )

        return {
            "success": True,
            "filename": file.filename,
            "total_tables": total_tables,
            "data": tables
        }

    except Exception as error:

        raise HTTPException(
            status_code=400,
            detail=f"Table extraction failed: {str(error)}"
        )
