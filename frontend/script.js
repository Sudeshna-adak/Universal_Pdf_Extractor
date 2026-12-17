// When the page is served by FastAPI itself (localhost:8000 or a deployed site), use same-origin requests.
// If the page is served separately on port 5500, call the backend directly.
const API_URL = window.location.port === "5500" ? "http://127.0.0.1:8000" : "";
const EXTRACT_ENDPOINT = `${API_URL}/universal-extractor/extract`;

const pdfInput = document.getElementById("pdfInput");
const browseButton = document.getElementById("browseButton");
const extractButton = document.getElementById("extractButton");
const fileInfo = document.getElementById("fileInfo");
const statusMessage = document.getElementById("statusMessage");
const uploadCard = document.querySelector(".upload-card");

const resultsSection = document.getElementById("results");
const resultsContainer = document.getElementById("resultsContainer");
const resultSummary = document.getElementById("resultSummary");

let selectedFile = null;


// 1. Open file picker

browseButton.addEventListener("click", () => {
    pdfInput.click();
});


// 2. Show status message

function showStatus(message, type = "") {
    statusMessage.textContent = message;
    statusMessage.className = "status-message " + type;
}


// 3. Validate selected PDF

function selectPDF(file) {

    if (!file) return;

    const isPdf =
        file.type === "application/pdf" ||
        file.name.toLowerCase().endsWith(".pdf");

    if (!isPdf) {
        showStatus("Please select a PDF file.", "error");
        return;
    }

    selectedFile = file;

    fileInfo.textContent =
        `Selected: ${file.name} (${(file.size / 1024 / 1024).toFixed(2)} MB)`;

    extractButton.disabled = false;

    showStatus("PDF selected successfully.", "success");

    resultsSection.hidden = true;
}


// 4. File selection event

pdfInput.addEventListener("change", (event) => {
    selectPDF(event.target.files[0]);
    // Allows choosing the same file again later
    pdfInput.value = "";
});


// 5. Drag and drop

uploadCard.addEventListener("dragover", (event) => {
    event.preventDefault();
    uploadCard.classList.add("dragging");
});

uploadCard.addEventListener("dragleave", () => {
    uploadCard.classList.remove("dragging");
});

uploadCard.addEventListener("drop", (event) => {
    event.preventDefault();
    uploadCard.classList.remove("dragging");
    selectPDF(event.dataTransfer.files[0]);
});

// Stops the browser from opening the PDF if it is dropped outside the card
window.addEventListener("dragover", (event) => event.preventDefault());
window.addEventListener("drop", (event) => event.preventDefault());


// 6. Create safe text elements

function createElement(tag, className, text) {

    const element = document.createElement(tag);

    if (className) {
        element.className = className;
    }

    if (text !== undefined && text !== null) {
        element.textContent = text;
    }

    return element;
}


// 7. Turn backend error details into a readable message

function getErrorMessage(detail, fallback) {

    if (!detail) return fallback;

    if (typeof detail === "string") return detail;

    // FastAPI validation errors (422) come as a list of objects
    if (Array.isArray(detail)) {
        return detail
            .map(item => item.msg || JSON.stringify(item))
            .join(", ");
    }

    return JSON.stringify(detail);
}


// 8. Extract PDF using FastAPI

extractButton.addEventListener("click", async () => {

    if (!selectedFile) {
        showStatus("Please select a PDF first.", "error");
        return;
    }

    const formData = new FormData();
    formData.append("file", selectedFile);

    extractButton.disabled = true;
    extractButton.textContent = "Processing PDF...";

    showStatus("Uploading and extracting your PDF. Please wait...");

    resultsSection.hidden = true;

    try {

        let response;

        try {
            response = await fetch(EXTRACT_ENDPOINT, {
                method: "POST",
                body: formData
            });
        } catch (networkError) {
            throw new Error(
                "Cannot connect to the backend. Make sure uvicorn is running " +
                "and open this page from http://127.0.0.1:8000/app/index.htm"
            );
        }

        let result;

        try {
            result = await response.json();
        } catch {
            throw new Error(
                `Server returned an invalid response (status ${response.status}). ` +
                "Check the uvicorn terminal for errors."
            );
        }

        if (!response.ok) {
            throw new Error(
                getErrorMessage(result.detail, "PDF extraction failed.")
            );
        }

        if (!result.success) {
            throw new Error(
                getErrorMessage(result.detail || result.message, "Extraction was not successful.")
            );
        }

        displayResults(result);

        showStatus("PDF extraction completed successfully!", "success");

        resultsSection.hidden = false;

        resultsSection.scrollIntoView({ behavior: "smooth" });

    } catch (error) {

        console.error("Extraction error:", error);

        showStatus(error.message || "Something went wrong.", "error");

    } finally {

        extractButton.disabled = false;
        extractButton.textContent = "Extract PDF →";

    }

});


// 9. Build a table from the extracted data

function buildTable(item) {

    const tableWrapper = createElement("div", "table-wrapper");
    const table = createElement("table", "result-table");

    const columns = item.columns || [];
    const rows = item.rows || [];

    const thead = document.createElement("thead");
    const headerRow = document.createElement("tr");

    columns.forEach(column => {
        headerRow.appendChild(createElement("th", "", column));
    });

    thead.appendChild(headerRow);

    const tbody = document.createElement("tbody");

    rows.forEach(row => {

        const tr = document.createElement("tr");

        columns.forEach((column, columnIndex) => {

            // Supports rows as objects ({col: value}) and as arrays ([value, ...])
            const value = Array.isArray(row) ? row[columnIndex] : row[column];

            tr.appendChild(createElement("td", "", value ?? ""));

        });

        tbody.appendChild(tr);

    });

    table.appendChild(thead);
    table.appendChild(tbody);
    tableWrapper.appendChild(table);

    return tableWrapper;
}


// 10. Build an image element from the extracted data

function buildImage(item) {

    const image = document.createElement("img");

    const url = item.image_url || "";

    image.src = /^https?:\/\//i.test(url) ? url : API_URL + url;
    image.alt = item.filename || "Extracted PDF image";
    image.className = "result-image";
    image.loading = "lazy";

    image.addEventListener("error", () => {
        image.replaceWith(
            createElement("p", "result-text", "Image could not be loaded.")
        );
    });

    return image;
}


// 11. Copy to clipboard helpers

async function copyToClipboard(text) {

    // Modern clipboard API (works on localhost and https)
    try {
        if (navigator.clipboard && window.isSecureContext) {
            await navigator.clipboard.writeText(text);
            return true;
        }
    } catch {
        // Falls through to the older method below
    }

    // Fallback for older browsers
    const area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();

    let copied = false;

    try {
        copied = document.execCommand("copy");
    } catch {
        copied = false;
    }

    area.remove();

    return copied;
}

function createCopyButton(label, getText, className = "copy-button") {

    const button = createElement("button", className, label);
    button.type = "button";

    let resetTimer = null;

    function flash(message, state) {

        button.textContent = message;
        button.classList.remove("copied", "failed");

        if (state) {
            button.classList.add(state);
        }

        clearTimeout(resetTimer);

        resetTimer = setTimeout(() => {
            button.textContent = label;
            button.classList.remove("copied", "failed");
        }, 2000);
    }

    button.addEventListener("click", async () => {

        const text = getText();

        if (!text || !text.trim()) {
            flash("Nothing to copy", "failed");
            return;
        }

        const copied = await copyToClipboard(text);

        if (copied) {
            flash("Copied ✓", "copied");
        } else {
            flash("Copy failed", "failed");
        }
    });

    return button;
}

// Converts a table to tab-separated text, so it pastes neatly into Excel or Google Sheets
function tableToText(item) {

    const columns = item.columns || [];
    const rows = item.rows || [];

    const lines = [columns.join("\t")];

    rows.forEach(row => {

        const cells = columns.map((column, columnIndex) => {

            const value = Array.isArray(row) ? row[columnIndex] : row[column];

            return String(value ?? "").replace(/[\t\r\n]+/g, " ");
        });

        lines.push(cells.join("\t"));
    });

    return lines.join("\n");
}


// 12. Display extraction results

function displayResults(result) {

    resultsContainer.replaceChildren();

    const content = result.content || [];

    resultSummary.textContent =
        `${result.filename || "Document"} | ${result.total_pages ?? "?"} pages | ${content.length} extracted items`;

    // All extracted text blocks joined together for the "Copy All Text" button
    const allText = content
        .filter(item => item.type === "text" && item.content)
        .map(item => item.content.trim())
        .filter(Boolean)
        .join("\n\n");

    if (content.length > 0) {

        const toolbar = createElement("div", "results-toolbar");

        toolbar.appendChild(
            createCopyButton("Copy All Text", () => allText, "copy-all-button")
        );

        resultsContainer.appendChild(toolbar);
    }

    content.forEach((item, index) => {

        const card = createElement("div", "result-card");

        const header = createElement("div", "card-header");

        header.appendChild(
            createElement(
                "h3",
                "",
                `Page ${item.page_number || "?"} - ${item.type} #${index + 1}`
            )
        );

        card.appendChild(header);

        if (item.type === "text") {

            header.appendChild(
                createCopyButton("Copy", () => item.content || "")
            );

            card.appendChild(
                createElement("pre", "result-text", item.content || "")
            );

        } else if (item.type === "table") {

            header.appendChild(
                createCopyButton("Copy Table", () => tableToText(item))
            );

            card.appendChild(buildTable(item));

        } else if (item.type === "image") {

            card.appendChild(buildImage(item));

        } else {

            card.appendChild(
                createElement("p", "result-text", "Unsupported content type.")
            );

        }

        resultsContainer.appendChild(card);

    });

    if (content.length === 0) {

        resultsContainer.appendChild(
            createElement(
                "p",
                "result-text",
                "No content was extracted from this PDF."
            )
        );

    }

}