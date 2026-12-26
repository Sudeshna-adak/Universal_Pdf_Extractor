from services.pdf_reader import router as pdf_reader_router
from services.table_extractor import router as table_reader_router
from services.ocr_extractor import router as ocr_reader_router
from services.data_cleaner import router as data_cleaner_router
from services.image_extractor import router as image_reader_router
from routers.extractor import router as universal_extractor_router
from routers.translation import router as translation_router
from fastapi.middleware.cors import CORSMiddleware

from fastapi.staticfiles import StaticFiles
# from routers import pdf_tools


from fastapi import FastAPI

app = FastAPI(
    title="Universal PDF Extractor API",
    description="Extract text, tables, handwritten content and images from PDF files",
    version="1.0.0",
    
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5500",
        "http://127.0.0.1:5500"
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"]
)



app.include_router(pdf_reader_router)
app.include_router(table_reader_router)
app.include_router(ocr_reader_router)
app.include_router(data_cleaner_router)
app.include_router(image_reader_router)
app.include_router(universal_extractor_router)
app.include_router(translation_router)
# app.include_router(pdf_tools.router)



@app.get("/")
def home():
    return {
        "message": "Universal PDF Extractor API is running"
    }
app.mount("/app", StaticFiles(directory="frontend", html=True), name="frontend")