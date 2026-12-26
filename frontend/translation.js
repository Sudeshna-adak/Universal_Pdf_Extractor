(() => {
    "use strict";

    const API_BASE =
        window.location.port === "5500"
            ? "http://127.0.0.1:8000"
            : "";

    const TRANSLATE_URL =
        `${API_BASE}/universal-translation/translate-content`;

    const DOWNLOAD_PDF_URL =
        `${API_BASE}/universal-translation/download-translated-pdf`;

    const LANGUAGES = [
        ["eng_Latn", "English"],
        ["ben_Beng", "Bengali"],
        ["hin_Deva", "Hindi"],
        ["tam_Taml", "Tamil"],
        ["guj_Gujr", "Gujarati"],
        ["kan_Knda", "Kannada"],
        ["mal_Mlym", "Malayalam"],
        ["tel_Telu", "Telugu"],
        ["ory_Orya", "Odia"],
        ["pan_Guru", "Punjabi"],
        ["asm_Beng", "Assamese"],
        ["awa_Deva", "Awadhi"],
        ["bho_Deva", "Bhojpuri"],
        ["brx_Deva", "Bodo"],
        ["doi_Deva", "Dogri"],
        ["gom_Deva", "Konkani"],
        ["gon_Deva", "Gondi"],
        ["hne_Deva", "Chhattisgarhi"],
        ["kas_Arab", "Kashmiri (Arabic)"],
        ["kas_Deva", "Kashmiri (Devanagari)"],
        ["kha_Latn", "Khasi"],
        ["lus_Latn", "Mizo"],
        ["mag_Deva", "Magahi"],
        ["mai_Deva", "Maithili"],
        ["mar_Deva", "Marathi"],
        ["mni_Beng", "Manipuri (Bengali)"],
        ["mni_Mtei", "Manipuri (Meitei)"],
        ["npi_Deva", "Nepali"],
        ["san_Deva", "Sanskrit"],
        ["sat_Olck", "Santali"],
        ["snd_Arab", "Sindhi (Arabic)"],
        ["snd_Deva", "Sindhi (Devanagari)"],
        ["unr_Deva", "Mundari"],
        ["urd_Arab", "Urdu"]
    ];

    let currentExtraction = null;
    let translatedContent = null;
    let translatedLanguage = null;
    let originalDisplayResults = null;

    function element(tag, className, text) {
        const node = document.createElement(tag);

        if (className) node.className = className;
        if (text !== undefined) node.textContent = text;

        return node;
    }

    function contentToText(content) {
        const output = [];

        for (const item of content || []) {

            if (item.type === "text") {
                const value = String(item.content || "").trim();
                if (value) output.push(value);
            }

            if (item.type === "table") {
                const columns = item.columns || [];
                const rows = item.rows || [];

                if (columns.length) {
                    output.push(columns.join("\t"));
                }

                for (const row of rows) {
                    const values = Array.isArray(row)
                        ? row
                        : columns.map(column => row?.[column] ?? "");

                    output.push(
                        values.map(value => String(value ?? ""))
                            .join("\t")
                    );
                }
            }
        }

        return output.join("\n\n");
    }

    function downloadBlob(blob, filename) {
        const url = URL.createObjectURL(blob);
        const link = document.createElement("a");

        link.href = url;
        link.download = filename;

        document.body.appendChild(link);
        link.click();
        link.remove();

        setTimeout(() => URL.revokeObjectURL(url), 3000);
    }

    function downloadText(text, filename) {
        const blob = new Blob(
            ["\uFEFF", text],
            { type: "text/plain;charset=utf-8" }
        );

        downloadBlob(blob, filename);
    }

    function safeFilename(name) {
        return String(name || "document.pdf")
            .replace(/\.pdf$/i, "")
            .replace(/[^\w-]+/g, "_")
            .slice(0, 80) || "document";
    }

    function detectSourceLanguage(content) {
        const text = contentToText(content);

        const ranges = [
            ["ben_Beng", 0x0980, 0x09FF],
            ["hin_Deva", 0x0900, 0x097F],
            ["pan_Guru", 0x0A00, 0x0A7F],
            ["guj_Gujr", 0x0A80, 0x0AFF],
            ["ory_Orya", 0x0B00, 0x0B7F],
            ["tam_Taml", 0x0B80, 0x0BFF],
            ["tel_Telu", 0x0C00, 0x0C7F],
            ["kan_Knda", 0x0C80, 0x0CFF],
            ["mal_Mlym", 0x0D00, 0x0D7F],
            ["urd_Arab", 0x0600, 0x06FF],
            ["mni_Mtei", 0xABC0, 0xABFF]
        ];

        const scores = ranges.map(([code, start, end]) => {
            let count = 0;

            for (const character of text) {
                const cp = character.codePointAt(0);
                if (cp >= start && cp <= end) count++;
            }

            return { code, count };
        });

        scores.sort((a, b) => b.count - a.count);

        if (scores[0]?.count > 0) {
            return scores[0].code;
        }

        const latinCount = (text.match(/[A-Za-z]/g) || []).length;

        if (latinCount > 3) return "eng_Latn";

        return null;
    }

    function languageName(code) {
        return LANGUAGES.find(item => item[0] === code)?.[1] || code;
    }

    function addExtractedDownload(result) {
        const toolbar =
            document.querySelector("#resultsContainer .results-toolbar");

        if (!toolbar) return;

        const button = element(
            "button",
            "copy-button download-text-button",
            "Download Extracted TXT"
        );

        button.type = "button";

        button.addEventListener("click", () => {
            let text = contentToText(result.content || []);

            if (!text && Array.isArray(result.row)) {
                text = result.row.map(row =>
                    Object.entries(row)
                        .map(([key, value]) => `${key}: ${value}`)
                        .join("\t")
                ).join("\n");
            }

            if (!text.trim()) {
                alert("No extracted text is available to download.");
                return;
            }

            downloadText(
                text,
                safeFilename(result.filename) + "_extracted.txt"
            );
        });

        toolbar.appendChild(button);
    }

    function buildTranslationPanel(result) {
        const panel = element("div", "translation-panel");

        const heading = element("div", "translation-heading");
        heading.appendChild(
            element("h2", "", "Translate Your PDF (Optional)")
        );
        heading.appendChild(
            element(
                "p",
                "",
                "Choose a target language. Languages are detected automatically for each paragraph. Your original extraction will remain unchanged."
            )
        );

        panel.appendChild(heading);

        const controls = element("div", "translation-controls");

        const targetField = element("div", "translation-field");
        targetField.appendChild(
            element("label", "", "Target Language")
        );

        const targetSelect = element("select", "translation-select");

        LANGUAGES.forEach(([code, label]) => {
            targetSelect.appendChild(new Option(label, code));
        });

        targetSelect.value = "eng_Latn";
        targetField.appendChild(targetSelect);

        controls.appendChild(targetField);

        panel.appendChild(controls);

        panel.appendChild(
            element(
                "p",
                "translation-hint",
                "Each paragraph is checked separately. Text already in the target language stays unchanged. Uncertain or unsupported text is kept as-is."
            )
        );

        const actionRow = element("div", "translation-actions");

        const translateButton = element(
            "button",
            "translation-primary-button",
            "Translate →"
        );

        translateButton.type = "button";

        const status = element("p", "translation-status", "");

        actionRow.appendChild(translateButton);
        panel.appendChild(actionRow);
        panel.appendChild(status);

        const output = element("div", "translation-output");
        panel.appendChild(output);

        const resultToolbar = element(
            "div",
            "translation-result-toolbar"
        );

        output.appendChild(resultToolbar);

        const resultText = element(
            "pre",
            "translated-result-text"
        );

        output.appendChild(resultText);

        output.hidden = true;
        resultToolbar.hidden = true;

        translateButton.addEventListener("click", async () => {

            if (!Array.isArray(result.content) || !result.content.length) {
                status.textContent =
                    "Structured extraction data is missing. Please extract the PDF again.";
                return;
            }

            const targetCode = targetSelect.value;

            status.textContent =
                `Detecting paragraph languages and translating into ${languageName(targetCode)}...`;

            translateButton.disabled = true;
            translateButton.textContent = "Translating...";

            output.hidden = true;
            translatedContent = null;
            translatedLanguage = null;

            try {
                const response = await fetch(TRANSLATE_URL, {
                    method: "POST",
                    headers: {
                        "Content-Type": "application/json"
                    },
                    body: JSON.stringify({
                        content: result.content,
                        target_language: targetCode,
                        original_filename: result.filename || "document.pdf"
                    })
                });

                const data = await response.json();

                if (!response.ok || !data.success) {
                    throw new Error(
                        data.detail || data.error || "Translation failed."
                    );
                }

                translatedContent = data.translated_content;
                translatedLanguage = targetCode;

                const plainText = contentToText(translatedContent);

                resultToolbar.replaceChildren();

                resultToolbar.appendChild(
                    createCopyButton(
                        "Copy Translation",
                        () => plainText,
                        "copy-all-button"
                    )
                );

                const txtButton = element(
                    "button",
                    "copy-button",
                    "Download Translation TXT"
                );

                txtButton.type = "button";

                txtButton.addEventListener("click", () => {
                    downloadText(
                        plainText,
                        safeFilename(result.filename) +
                        `_translated_${targetCode}.txt`
                    );
                });

                resultToolbar.appendChild(txtButton);

                const pdfButton = element(
                    "button",
                    "translation-primary-button",
                    "Download Translated PDF"
                );

                pdfButton.type = "button";

                pdfButton.addEventListener("click", async () => {
                    pdfButton.disabled = true;
                    pdfButton.textContent = "Creating PDF...";

                    try {
                        const pdfResponse = await fetch(
                            DOWNLOAD_PDF_URL,
                            {
                                method: "POST",
                                headers: {
                                    "Content-Type": "application/json"
                                },
                                body: JSON.stringify({
                                    content: translatedContent,
                                    target_language: translatedLanguage,
                                    original_filename: result.filename || "document.pdf"
                                })
                            }
                        );

                        if (!pdfResponse.ok) {
                            const errorData = await pdfResponse.json();
                            throw new Error(
                                errorData.detail || "PDF download failed."
                            );
                        }

                        const blob = await pdfResponse.blob();

                        const disposition =
                            pdfResponse.headers.get("Content-Disposition") || "";

                        const match = disposition.match(
                            /filename="?([^";]+)"?/i
                        );

                        const filename = match
                            ? match[1]
                            : safeFilename(result.filename) +
                              `_translated_${targetCode}.pdf`;

                        downloadBlob(blob, filename);

                        status.textContent =
                            "Translated PDF downloaded successfully.";

                    } catch (error) {
                        status.textContent = error.message;
                    } finally {
                        pdfButton.disabled = false;
                        pdfButton.textContent = "Download Translated PDF";
                    }
                });

                resultToolbar.appendChild(pdfButton);

                resultText.textContent = plainText;

                output.hidden = false;
                resultToolbar.hidden = false;

                const detection = data.language_detection || {};
                const translatedCount = Number(detection.translated_paragraphs || 0);
                const unchangedCount = Number(detection.unchanged_target_language || 0);
                const skippedCount =
                    Number(detection.skipped_uncertain || 0) +
                    Number(detection.skipped_unsupported || 0);

                status.textContent =
                    `Translation completed into ${languageName(targetCode)}. ` +
                    `${translatedCount} paragraph(s) translated; ` +
                    `${unchangedCount} already in the target language.` +
                    (skippedCount > 0
                        ? ` ${skippedCount} paragraph(s) kept unchanged because language detection was uncertain or unsupported.`
                        : "");

                output.scrollIntoView({ behavior: "smooth", block: "start" });

            } catch (error) {
                console.error("Translation error:", error);
                status.textContent = error.message || "Translation failed.";
            } finally {
                translateButton.disabled = false;
                translateButton.textContent = "Translate →";
            }
        });

        return panel;
    }

    // Extend the existing extraction results without replacing its behavior.
    originalDisplayResults = displayResults;

    displayResults = function(result) {
        originalDisplayResults(result);

        currentExtraction = result;
        translatedContent = null;
        translatedLanguage = null;

        addExtractedDownload(result);

        resultsContainer.appendChild(
            buildTranslationPanel(currentExtraction)
        );
    };

    console.log("SmartPDF AI Translation UI loaded.");

})();
