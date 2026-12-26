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
        extractButton.textContent = "Extract PDF â†’";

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
            flash("Copied âœ“", "copied");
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




// 12. Display extraction results page-wise

function displayResults(result) {

    resultsContainer.replaceChildren();

    const rows = Array.isArray(result.row)
        ? result.row
        : [];

    const contentItems = Array.isArray(result.content)
        ? result.content
        : [];

    // Keep the existing document summary.
    resultSummary.textContent =
        `${result.filename || "Document"} | ` +
        `${result.total_pages ?? "?"} pages | ` +
        `${rows.length} extracted rows`;


    // =========================================
    // 1. USE STRUCTURED CONTENT FOR PAGE-WISE VIEW
    // =========================================

    const supportedItems = contentItems.filter(item =>
        item &&
        typeof item === "object" &&
        ["text", "table", "image"].includes(item.type)
    );


    if (supportedItems.length > 0) {

        const pages = new Map();

        // Group content using its original PDF page number.
        supportedItems.forEach(item => {

            const rawPageNumber = Number(item.page_number);

            const pageNumber =
                Number.isFinite(rawPageNumber) && rawPageNumber > 0
                    ? Math.floor(rawPageNumber)
                    : 1;

            if (!pages.has(pageNumber)) {
                pages.set(pageNumber, []);
            }

            pages.get(pageNumber).push(item);

        });


        // Maintain ascending PDF page order.
        const orderedPages = [...pages.entries()]
            .sort((a, b) => a[0] - b[0]);


        // =========================================
        // 2. PREPARE COPY ALL AND COPY TABLE
        // =========================================

        const allContentParts = [];
        const allTableParts = [];

        orderedPages.forEach(([pageNumber, pageItems]) => {

            const pageContentParts = [];
            let tableNumber = 0;

            pageItems.forEach(item => {

                if (item.type === "text") {

                    const text = String(
                        item.content || ""
                    ).trim();

                    if (text) {
                        pageContentParts.push(text);
                    }

                }

                else if (item.type === "table") {

                    tableNumber++;

                    const tableText = tableToText(item);

                    if (tableText.trim()) {

                        pageContentParts.push(tableText);

                        allTableParts.push(
                            `Page ${pageNumber} - Table ${tableNumber}\n` +
                            tableText
                        );

                    }

                }

            });


            if (pageContentParts.length > 0) {

                allContentParts.push(
                    `Page ${pageNumber}\n\n` +
                    pageContentParts.join("\n\n")
                );

            }

        });


        // =========================================
        // 3. GLOBAL RESULTS TOOLBAR
        // =========================================

        const toolbar = createElement(
            "div",
            "results-toolbar"
        );

        if (allContentParts.length > 0) {

            toolbar.appendChild(
                createCopyButton(
                    "Copy All",
                    () => allContentParts.join("\n\n"),
                    "copy-all-button"
                )
            );

        }


        if (allTableParts.length > 0) {

            toolbar.appendChild(
                createCopyButton(
                    "Copy Table",
                    () => allTableParts.join("\n\n")
                )
            );

        }


        if (toolbar.children.length > 0) {

            resultsContainer.appendChild(toolbar);

        }


        // =========================================
        // 4. DISPLAY EACH PAGE
        // =========================================

        orderedPages.forEach(([pageNumber, pageItems]) => {

            const pageCard = createElement(
                "div",
                "result-card"
            );

            const header = createElement(
                "div",
                "card-header"
            );

            header.appendChild(
                createElement(
                    "h3",
                    "",
                    `Page ${pageNumber}`
                )
            );


            // Collect only this page's text.
            const pageText = pageItems
                .filter(item => item.type === "text")
                .map(item => String(item.content || "").trim())
                .filter(Boolean)
                .join("\n\n");


            if (pageText) {

                header.appendChild(
                    createCopyButton(
                        "Copy Text",
                        () => pageText
                    )
                );

            }


            pageCard.appendChild(header);


            // =====================================
            // 5. DISPLAY TEXT, TABLE AND IMAGE
            //    IN THEIR ORIGINAL PAGE ORDER
            // =====================================

            let tableNumber = 0;
            let imageNumber = 0;


            pageItems.forEach(item => {


                // TEXT
                if (item.type === "text") {

                    const text = String(
                        item.content || ""
                    ).trim();

                    if (!text) return;

                    pageCard.appendChild(
                        createElement(
                            "pre",
                            "result-text",
                            text
                        )
                    );

                }


                // TABLE
                else if (item.type === "table") {

                    tableNumber++;

                    const tableBlock = createElement(
                        "div",
                        "page-table-block"
                    );

                    const tableHeader = createElement(
                        "div",
                        "card-header"
                    );

                    tableHeader.appendChild(
                        createElement(
                            "h3",
                            "",
                            `Table ${tableNumber}`
                        )
                    );

                    tableHeader.appendChild(
                        createCopyButton(
                            "Copy Table",
                            () => tableToText(item)
                        )
                    );

                    tableBlock.appendChild(tableHeader);

                    tableBlock.appendChild(
                        buildTable(item)
                    );

                    pageCard.appendChild(tableBlock);

                }


                
                // IMAGE - OPTIONAL PREVIEW
                else if (item.type === "image") {

                    imageNumber++;

                    const imageBlock = createElement(
                        "div",
                        "page-image-block"
                    );

                    const preview = document.createElement("details");
                    preview.className = "image-preview-details";

                    const summary = document.createElement("summary");
                    summary.textContent = `View Original Image ${imageNumber}`;

                    preview.appendChild(summary);

                    preview.appendChild(
                        buildImage(item)
                    );

                    imageBlock.appendChild(preview);

                    pageCard.appendChild(imageBlock);

                }

            });


            resultsContainer.appendChild(pageCard);

        });


        return;

    }


    // =========================================
    // 6. BACKWARD COMPATIBILITY
    //    FALLBACK TO EXISTING result.row
    // =========================================

    const textRows = rows.filter(row =>
        row &&
        typeof row === "object" &&
        Object.keys(row).length === 1 &&
        Object.prototype.hasOwnProperty.call(row, "Text")
    );


    const tableRows = rows.filter(row =>
        row &&
        typeof row === "object" &&
        !Array.isArray(row) &&
        !Object.prototype.hasOwnProperty.call(row, "Text")
    );


    const columns = [
        ...new Set(
            tableRows.flatMap(row => Object.keys(row))
        )
    ];


    const tableItem = {
        columns,
        rows: tableRows
    };


    const textContent = textRows
        .map(row => String(row.Text || "").trim())
        .filter(Boolean)
        .join("\n\n");


    const tableContent = tableRows.length
        ? tableToText(tableItem)
        : "";


    const allText = [
        textContent,
        tableContent
    ].filter(Boolean).join("\n\n");


    if (rows.length > 0) {

        const toolbar = createElement(
            "div",
            "results-toolbar"
        );

        toolbar.appendChild(
            createCopyButton(
                "Copy All",
                () => allText,
                "copy-all-button"
            )
        );

        resultsContainer.appendChild(toolbar);

    }


    textRows.forEach((row, index) => {

        const card = createElement(
            "div",
            "result-card"
        );

        const header = createElement(
            "div",
            "card-header"
        );

        header.appendChild(
            createElement(
                "h3",
                "",
                `Page ${index + 1}`
            )
        );

        header.appendChild(
            createCopyButton(
                "Copy Text",
                () => row.Text || ""
            )
        );

        card.appendChild(header);

        card.appendChild(
            createElement(
                "pre",
                "result-text",
                row.Text || ""
            )
        );

        resultsContainer.appendChild(card);

    });


    if (tableRows.length > 0) {

        const card = createElement(
            "div",
            "result-card"
        );

        const header = createElement(
            "div",
            "card-header"
        );

        header.appendChild(
            createElement(
                "h3",
                "",
                "Extracted Table"
            )
        );

        header.appendChild(
            createCopyButton(
                "Copy Table",
                () => tableToText(tableItem)
            )
        );

        card.appendChild(header);

        card.appendChild(
            buildTable(tableItem)
        );

        resultsContainer.appendChild(card);

    }


    if (rows.length === 0) {

        resultsContainer.appendChild(
            createElement(
                "p",
                "result-text",
                "No content was extracted from this PDF."
            )
        );

    }

}