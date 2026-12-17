# Universal PDF Extractor (SmartPDF AI)

A full-stack web app that extracts text, tables, images and scanned (OCR) content from PDF files. The backend is built with **FastAPI** and the frontend is a lightweight **HTML, CSS and JavaScript** interface where you upload a PDF and see the results in the browser.

## Features

- **Text extraction** from digital PDFs
- **OCR** for scanned PDF pages
- **Table extraction** with rows and columns
- **Image extraction** of images embedded in PDFs
- **Data cleaning** of extracted content
- **Drag and drop upload** with file validation
- **Interactive API docs** (Swagger UI) provided by FastAPI

## Screenshot

![SmartPDF AI home page](docs/screenshot.png)

## Tech Stack

| Layer | Technologies |
|-------|--------------|
| Backend | Python, FastAPI, Uvicorn |
| PDF processing | PyMuPDF, pdfplumber, pypdfium2 |
| OCR | Tesseract (pytesseract) |
| Frontend | HTML, CSS, JavaScript (Fetch API) |

## Project Structure

```
universal-pdf-extractor/
├── main.py                  # FastAPI app, CORS and router setup
├── requirements.txt
├── routers/
│   └── extractor.py         # Universal extraction endpoint
├── services/
│   ├── pdf_reader.py        # Text extraction
│   ├── table_extractor.py   # Table extraction
│   ├── ocr_extractor.py     # OCR for scanned pages
│   ├── image_extractor.py   # Image extraction
│   └── data_cleaner.py      # Cleaning of extracted data
└── frontend/
    ├── index.htm
    ├── style.css
    └── script.js
```

## Getting Started

### Prerequisites

- Python 3.12 or later
- [Tesseract OCR](https://github.com/tesseract-ocr/tesseract) installed and available on your PATH (needed for the OCR feature)

### 1. Clone the repository

```bash
git clone https://github.com/Sudeshna-adak/Universal_Pdf_Extractor.git
cd Universal_Pdf_Extractor
```

### 2. Create a virtual environment and install dependencies

```bash
python -m venv venv

# Windows
venv\Scripts\activate

# macOS / Linux
source venv/bin/activate

pip install -r requirements.txt
```

### 3. Start the backend

```bash
python -m uvicorn main:app --reload
```

The API runs at `http://127.0.0.1:8000`. Open `http://127.0.0.1:8000/docs` to try the endpoints.

### 4. Start the frontend

In a new terminal:

```bash
cd frontend
python -m http.server 5500
```

Then open `http://localhost:5500/index.htm` in your browser.

> The frontend must be served over HTTP (not opened as a `file://` page), because the backend only allows requests from `localhost:5500` and `127.0.0.1:5500` (CORS).

## How to Use

1. Open the app in your browser.
2. Drag and drop a PDF, or click **Choose PDF File**.
3. Click **Extract PDF**.
4. View the extracted text, tables and images on the page.

## API

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/` | Health check |
| POST | `/universal-extractor/extract` | Upload a PDF (`file` field, multipart form data) and get the extracted content |

Example:

```bash
curl -X POST "http://127.0.0.1:8000/universal-extractor/extract" \
     -F "file=@sample.pdf"
```

## Future Improvements

- Download results as JSON or CSV
- Better support for handwritten documents
- Multi-file upload
- Deployment with Docker

## Author

**Sudeshna Adak**
GitHub: [@Sudeshna-adak](https://github.com/Sudeshna-adak)
