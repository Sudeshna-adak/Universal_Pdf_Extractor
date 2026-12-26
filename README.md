# SmartPDF AI – Universal PDF Extractor

SmartPDF AI is a web-based PDF extraction application designed to extract text, structured tables, and images from digital and scanned PDF documents. It combines a **FastAPI backend**, local OCR services, and a lightweight **HTML, CSS, and JavaScript frontend**.

The application also provides optional multilingual translation of extracted content and supports separate translated PDF generation.

## Features

### PDF Extraction
- Extract selectable text from digital PDFs.
- Extract text from scanned PDF pages using OCR.
- Extract structured tables with rows and columns.
- Extract embedded images from PDF documents.
- Process multi-page PDFs while preserving page numbers.
- Display extracted text, tables, and images page by page.

### OCR and Language Support
- Local OCR processing using IndicOCR and Tesseract.
- Tested with Bengali, Hindi, Tamil, and English PDF samples.
- Support for mixed-language document samples.
- OCR processing for handwritten documents.
- Image-based text recognition.

*Note: OCR accuracy depends on image quality, handwriting, resolution, language, and document condition. Extracted content should be reviewed, especially for handwritten and damaged documents.*

### Results and Downloads
- Copy extracted text.
- Copy extracted tables.
- Copy all extracted text and table content.
- Download extracted text as TXT.
- View original extracted images through optional image previews.

### Optional Translation
- Translate already-extracted PDF content.
- Automatic source-language detection.
- Multiple Indian language options.
- Preserve the original extracted content.
- Copy translated content.
- Download translated TXT and PDF files.

Translation is a separate optional workflow. Extracting a PDF does not automatically translate or modify the original document.

### User Interface
- Drag-and-drop PDF upload.
- File validation.
- Page-wise extraction results.
- Dark-themed web interface.
- Interactive API documentation through FastAPI Swagger UI.

## Technology Stack

| Layer | Technologies |
|---|---|
| Backend | Python, FastAPI, Uvicorn |
| PDF Processing | PyMuPDF, pdfplumber, pypdfium2 |
| OCR | IndicOCR, Tesseract, pytesseract |
| Image Processing | Pillow, OpenCV |
| Table Extraction | pdfplumber and custom processing |
| Language Detection | FastText |
| Translation | IndicTrans2, Hy-MT3 integration |
| Frontend | HTML, CSS, JavaScript |
| API Communication | Fetch API, REST |

## Project Structure

```text
universal-pdf-extractor/
│
├── main.py
├── requirements.txt
├── translation_worker.py
├── README.md
├── .gitignore
│
├── routers/
│   ├── extractor.py
│   ├── translation.py
│   └── __init__.py
│
├── services/
│   ├── pdf_reader.py
│   ├── table_extractor.py
│   ├── ocr_extractor.py
│   ├── image_extractor.py
│   ├── data_cleaner.py
│   ├── language_detector.py
│   ├── hymt3_client.py
│   └── __init__.py
│
├── translation_support/
│   └── indic_processor_compat.py
│
├── frontend/
│   ├── index.html
│   ├── script.js
│   ├── translation.js
│   ├── style.css
│   └── premium.css
│
├── models/                 # Downloaded locally
├── extracted_images/       # Generated locally
├── translated_pdfs/        # Generated locally
│
└── translation_env/        # Local environment
```

## Getting Started

### Prerequisites

- Python 3.12 recommended.
- Git.
- Tesseract OCR installed locally.
- Required Tesseract language data files for the languages being processed.
- Local OCR and translation model assets where applicable.

Tesseract OCR:  
https://github.com/tesseract-ocr/tesseract

### 1. Clone the Repository

```bash
git clone https://github.com/Roniakash/PDF-Translator.git

cd PDF-Translator
```

### 2. Create a Virtual Environment

Windows PowerShell:

```powershell
python -m venv venv

.\venv\Scripts\Activate.ps1
```

Install the project dependencies:

```bash
pip install -r requirements.txt
```

### 3. Configure Tesseract OCR

Install Tesseract OCR and make sure it is accessible to the application.

Required language packs depend on the PDF documents being processed. Examples include:

- English: `eng`
- Bengali: `ben`
- Hindi: `hin`
- Tamil: `tam`

The application uses local OCR processing. Google Cloud OCR is not required for the configured local workflow.

### 4. Configure the IndicOCR Worker

The primary IndicOCR worker is a separate local service and is not included in this repository.

Configure and start the required IndicOCR worker and its local model server according to their own setup instructions.

The current local configuration uses:

| Service | Local Port |
|---|---:|
| IndicOCR model server | 8080 |
| IndicOCR worker | 8081 |

The main extraction application can use Tesseract fallback when IndicOCR is unavailable, depending on the page and extraction path.

### 5. Configure Translation Models

The translation worker uses locally stored IndicTrans2 model assets.

The expected model directories are:

```text
models/
├── indictrans2-en-indic-dist-200M/
├── indictrans2-indic-en-dist-200M/
├── indictrans2-indic-indic-dist-320M/
└── language_detection/
    └── lid.176.ftz
```

These large model files are intentionally excluded from GitHub. They must be obtained separately from their official model sources and placed in the expected directories.

The translation worker also requires compatible PyTorch, Transformers, and SentencePiece dependencies.

For translated PDF generation, the configured font files must be placed locally in the expected `translation_support` locations. Use fonts that you are permitted to use and redistribute.

The optional Hy-MT3 integration uses a separate local model service when configured.

### 6. Start the Translation Worker

Start the translation worker in a separate terminal using a Python environment containing its required dependencies:

```powershell
python translation_worker.py
```

The worker listens on:

```text
http://127.0.0.1:8082
```

The optional Hy-MT3 integration uses a separate local service on port 8083.

### 7. Start the FastAPI Application

In the project root, activate the application virtual environment and run:

```powershell
.\venv\Scripts\Activate.ps1

python -m uvicorn main:app --host 127.0.0.1 --port 8000
```

The backend is available at:

```text
http://127.0.0.1:8000
```

Open the web application:

```text
http://127.0.0.1:8000/app/
```

Interactive API documentation:

```text
http://127.0.0.1:8000/docs
```

The frontend is served directly by FastAPI, so a separate frontend development server is not required for the standard setup.

## How to Use

1. Start the required local OCR service when OCR processing is needed.
2. Open the SmartPDF AI website.
3. Upload a PDF using drag-and-drop or the file selection control.
4. Start PDF extraction.
5. View the extracted text and structured tables page by page.
6. Expand an image preview when the original image is needed.
7. Copy or download extracted content.
8. Select a target language and use the optional translation feature when required.
9. View, copy, or download the translated content separately.

## API Endpoints

| Method | Endpoint | Description |
|---|---|---|
| GET | `/` | Backend health check |
| GET | `/docs` | Interactive API documentation |
| POST | `/universal-extractor/extract` | Extract PDF content |
| POST | `/universal-translation/translate-content` | Translate extracted content |
| POST | `/universal-translation/download-translated-pdf` | Generate a translated PDF |

The application also registers additional service routers for PDF reading, OCR, table extraction, image extraction, and data cleaning. Their available endpoints can be explored through Swagger UI.

## Security and Repository Notes

- Never commit `.env` files, API keys, passwords, or access tokens.
- Virtual environments are excluded from the repository.
- Large AI models are stored locally and excluded from Git.
- Generated PDFs and extracted images are not committed.
- Local fonts and other assets must be configured according to their applicable licenses.

## Current Limitations

- OCR accuracy varies with document quality and handwriting.
- Complex layouts, damaged scans, and handwritten legal documents may require manual verification.
- Local OCR and translation workers must be configured separately.
- Translation quality varies by language pair.
- Large local models require additional storage and system resources.

## Author

**Sudeshna Adak**

GitHub: https://github.com/Sudeshna-adak

