"use strict";

let currentScan = null;
let scanResults = [];
let selectedFinding = null;

const elements = {
    form: document.getElementById("scan-form"),
    path: document.getElementById("repo-path"),
    scanButton: document.getElementById("scan-button"),
    scanStatus: document.getElementById("scan-status"),
    error: document.getElementById("error-banner"),
    search: document.getElementById("search"),
    statusFilter: document.getElementById("status-filter"),
    severityFilter: document.getElementById("severity-filter"),
    severityFilterField: document.getElementById("severity-filter-field"),
    severityHeading: document.getElementById("severity-heading"),
    resultsBody: document.getElementById("results-body"),
    emptyState: document.getElementById("empty-state"),
    dialog: document.getElementById("details-dialog"),
    details: document.getElementById("details-content"),
    aiButton: document.getElementById("ai-explain"),
    aiStatus: document.getElementById("ai-status"),
    aiContent: document.getElementById("ai-content"),
};

function setText(element, value) {
    element.textContent = value === null || value === undefined || value === ""
        ? "Unavailable"
        : String(value);
}

function createCell(className, text) {
    const cell = document.createElement("td");
    if (className) {
        cell.className = className;
    }
    if (text !== undefined) {
        cell.textContent = text;
    }
    return cell;
}

function createEndpointCell(method, route, file, line, source) {
    const cell = document.createElement("td");
    if (!method && !route) {
        cell.textContent = "No exact matching endpoint identified";
        cell.className = "muted";
        return cell;
    }

    const methodLabel = document.createElement("span");
    methodLabel.className = "method";
    methodLabel.textContent = method || "Method unavailable";
    cell.append(methodLabel);

    const endpoint = document.createElement("code");
    endpoint.textContent = route || "Route unavailable";
    cell.append(endpoint);

    const location = document.createElement("small");
    location.textContent = file
        ? `${file}${line ? `:${line}` : ""}`
        : "Source location unavailable";
    cell.append(location);

    if (source) {
        const sourceText = document.createElement("small");
        sourceText.className = "source-preview";
        sourceText.textContent = source;
        cell.append(sourceText);
    }
    return cell;
}

function addDetailSection(title, text, source) {
    const section = document.createElement("section");
    section.className = "evidence";

    const heading = document.createElement("h3");
    heading.textContent = title;
    section.append(heading);

    const description = document.createElement("p");
    description.textContent = text || "Unavailable";
    section.append(description);

    if (source) {
        const code = document.createElement("pre");
        code.textContent = source;
        section.append(code);
    }
    elements.details.append(section);
}

function showDetails(result) {
    selectedFinding = result;
    elements.details.replaceChildren();
    elements.aiContent.replaceChildren();
    elements.aiStatus.textContent = "";
    elements.aiButton.disabled = result.status === "Exact match";
    elements.aiButton.textContent = result.status === "Exact match"
        ? "No explanation needed for exact match"
        : "Explain with AI";

    const badge = document.createElement("span");
    badge.className = `badge badge-${statusClass(result.status)}`;
    badge.textContent = result.status;
    elements.details.append(badge);

    addDetailSection("Finding", result.message);
    addDetailSection(
        "Frontend evidence",
        `${result.frontend_method} ${result.frontend_route}\n` +
            `${result.frontend_file || "Source location unavailable"}` +
            `${result.frontend_line ? `:${result.frontend_line}` : ""}`,
        result.frontend_source,
    );
    addDetailSection(
        "Backend evidence",
        result.backend_method && result.backend_route
            ? `${result.backend_method} ${result.backend_route}\n` +
                `${result.backend_file || "Source location unavailable"}` +
                `${result.backend_line ? `:${result.backend_line}` : ""}`
            : "No exact matching backend endpoint or source location was identified.",
        result.backend_source,
    );
    addDetailSection(
        "Expected versus detected route",
        `Frontend route: ${result.expected_route || "Unavailable"}\n` +
            `Backend route: ${result.detected_route || "No exact route identified"}`,
    );
    addDetailSection(
        "HTTP method comparison",
        `Frontend method: ${result.frontend_method || "Unavailable"}\n` +
            `Backend method: ${result.backend_method || "No exact method match identified"}`,
    );

    const nextSteps = ["Exact match", "Pattern match", "Matched"].includes(result.status)
        ? "The scanner found an exact method and route pair. Review the application contract and runtime behavior separately."
        : "Check controller and class-level mappings, API prefixes or gateway rewrites, dynamic route segments, and whether the scanner supports the annotation format.";
    addDetailSection("Suggested investigation", nextSteps);
    addDetailSection(
        "Limitations",
        (currentScan?.limitations || []).join(" "),
    );

    if (result.ai_analysis) {
        renderAIAnalysis(result.ai_analysis);
        elements.aiStatus.textContent = "Showing the saved AI explanation for this scan.";
        elements.aiButton.textContent = "Show AI explanation";
    }
    elements.dialog.showModal();
}

function addAITextSection(parent, title, text) {
    const section = document.createElement("section");
    section.className = "ai-result-section";
    const heading = document.createElement("h4");
    heading.textContent = title;
    const content = document.createElement("p");
    content.textContent = text || "Unavailable";
    section.append(heading, content);
    parent.append(section);
}

function addAIListSection(parent, title, items) {
    const section = document.createElement("section");
    section.className = "ai-result-section";
    const heading = document.createElement("h4");
    heading.textContent = title;
    const list = document.createElement("ul");
    for (const value of items || []) {
        const item = document.createElement("li");
        item.textContent = value;
        list.append(item);
    }
    if (!list.children.length) {
        const item = document.createElement("li");
        item.textContent = "None supplied.";
        list.append(item);
    }
    section.append(heading, list);
    parent.append(section);
}

function renderAIAnalysis(payload) {
    const analysis = payload.analysis;
    if (!analysis) {
        elements.aiStatus.textContent = "No validated AI explanation is available.";
        return;
    }
    elements.aiContent.replaceChildren();
    const label = document.createElement("p");
    label.className = "ai-generated-label";
    label.textContent = `AI-generated · ${payload.model} · ${payload.analyzed_at}`;
    elements.aiContent.append(label);
    addAITextSection(elements.aiContent, "Summary", analysis.summary);
    addAITextSection(elements.aiContent, "Why it matters", analysis.why_it_matters);
    addAITextSection(elements.aiContent, "Evidence assessment", analysis.evidence_assessment);
    addAIListSection(elements.aiContent, "Possible causes", analysis.possible_causes);
    addAIListSection(elements.aiContent, "Suggested investigation steps", analysis.suggested_steps);
    addAITextSection(
        elements.aiContent,
        "Suggested fix (review; not applied)",
        analysis.suggested_fix.description,
    );
    if (analysis.suggested_fix.file) {
        addAITextSection(elements.aiContent, "Suggested file", analysis.suggested_fix.file);
    }
    if (analysis.suggested_fix.code_example) {
        const codeSection = document.createElement("section");
        codeSection.className = "ai-result-section";
        const heading = document.createElement("h4");
        heading.textContent = "Illustrative code (not applied)";
        const code = document.createElement("pre");
        code.textContent = analysis.suggested_fix.code_example;
        codeSection.append(heading, code);
        elements.aiContent.append(codeSection);
    }
    addAIListSection(elements.aiContent, "Uncertainties", analysis.uncertainties);
    addAITextSection(
        elements.aiContent,
        `Estimated confidence: ${analysis.confidence}`,
        payload.confidence_note || "AI confidence is an estimate, not a calibrated probability.",
    );
    elements.aiStatus.textContent = "Explanation complete. Verify suggestions against your code and configuration.";
}

function statusClass(status) {
    if (status === "Exact match" || status === "Matched") {
        return "green";
    }
    if (status === "Pattern match") {
        return "blue";
    }
    if (status === "Potential mismatch") {
        return "red";
    }
    return "orange";
}

function renderRow(result) {
    const row = document.createElement("tr");
    row.dataset.status = result.status;

    row.append(createEndpointCell(
        result.frontend_method,
        result.frontend_route,
        result.frontend_file,
        result.frontend_line,
        result.frontend_source,
    ));
    row.append(createEndpointCell(
        result.backend_method,
        result.backend_route,
        result.backend_file,
        result.backend_line,
        result.backend_source,
    ));

    const statusCell = createCell();
    const badge = document.createElement("span");
    badge.className = `badge badge-${statusClass(result.status)}`;
    badge.textContent = result.status;
    statusCell.append(badge);
    row.append(statusCell);

    if (elements.severityHeading.hidden === false) {
        row.append(createCell("severity", result.severity || "Unavailable"));
    }

    const actionCell = createCell();
    const detailsButton = document.createElement("button");
    detailsButton.type = "button";
    detailsButton.className = "details-button";
    detailsButton.textContent = "View details";
    detailsButton.setAttribute("aria-label", `View details for ${result.frontend_method} ${result.frontend_route}`);
    detailsButton.addEventListener("click", () => showDetails(result));
    actionCell.append(detailsButton);
    row.append(actionCell);

    row.dataset.search = [
        result.frontend_method,
        result.frontend_route,
        result.frontend_file,
        result.backend_method,
        result.backend_route,
        result.backend_file,
        result.message,
    ].filter(Boolean).join(" ").toLowerCase();
    row.dataset.severity = result.severity || "";
    return row;
}

function applyFilters() {
    const query = elements.search.value.trim().toLowerCase();
    const status = elements.statusFilter.value;
    const severity = elements.severityFilter.value;
    let visibleCount = 0;

    for (const row of elements.resultsBody.rows) {
        const visible = row.dataset.search.includes(query) &&
            (status === "All" || row.dataset.status === status) &&
            (severity === "All" || row.dataset.severity === severity);
        row.hidden = !visible;
        if (visible) {
            visibleCount += 1;
        }
    }

    if (!currentScan) {
        elements.emptyState.querySelector("h3").textContent = "No scan results yet";
        elements.emptyState.querySelector("p").textContent =
            "Scan a repository to see detected calls and route comparisons.";
    } else if (scanResults.length === 0) {
        elements.emptyState.querySelector("h3").textContent = "No API calls detected";
        elements.emptyState.querySelector("p").textContent =
            "The scanner found no supported literal frontend API calls in this repository.";
    } else {
        elements.emptyState.querySelector("h3").textContent = "No results match";
        elements.emptyState.querySelector("p").textContent =
            "Try a different search term or clear the selected filters.";
    }
    elements.emptyState.hidden = visibleCount > 0;
}

function renderScan(scan) {
    currentScan = scan;
    scanResults = scan.results || [];
    setText(document.getElementById("metric-files"), scan.files_scanned_count);
    setText(document.getElementById("metric-calls"), scan.frontend_calls_count);
    setText(document.getElementById("metric-backend"), scan.backend_endpoints_count);
    setText(document.getElementById("metric-exact"), scan.exact_matches_count);
    setText(document.getElementById("metric-pattern"), scan.pattern_matches_count);
    setText(document.getElementById("metric-mismatches"), scan.potential_mismatches_count);
    setText(document.getElementById("metric-unverified"), scan.unverified_calls_count);
    setText(document.getElementById("repository-label"), scan.repository);
    setText(
        document.getElementById("endpoint-count"),
        `${scan.backend_endpoints_count} backend mapping(s) detected`,
    );
    document.getElementById("json-report").hidden = false;
    document.getElementById("html-report").hidden = false;

    const severities = [...new Set(
        scanResults.map(result => result.severity).filter(Boolean),
    )];
    elements.severityFilterField.hidden = severities.length === 0;
    elements.severityHeading.hidden = severities.length === 0;
    elements.severityFilter.replaceChildren(new Option("All severities", "All"));
    for (const severity of severities) {
        elements.severityFilter.add(new Option(severity, severity));
    }

    elements.resultsBody.replaceChildren(...scanResults.map(renderRow));

    const limitations = document.getElementById("limitations-list");
    limitations.replaceChildren();
    const scanNotes = [
        ...(scan.warnings || []),
        ...(scan.limitations || []),
    ];
    for (const limitation of scanNotes) {
        const item = document.createElement("li");
        item.textContent = limitation;
        limitations.append(item);
    }
    applyFilters();
}

function showError(message) {
    elements.error.textContent = message;
    elements.error.hidden = false;
}

async function loadLatestResults() {
    const response = await fetch("/api/results");
    const payload = await response.json();
    if (!response.ok) {
        throw new Error(payload.error || "Unable to load previous scan results.");
    }
    if (payload.scan) {
        renderScan(payload.scan);
        elements.scanStatus.textContent = "Showing the latest completed scan.";
        elements.path.value = payload.scan.repository;
    }
}

elements.form.addEventListener("submit", async event => {
    event.preventDefault();
    elements.error.hidden = true;
    elements.scanButton.disabled = true;
    elements.scanButton.textContent = "Scanning…";
    elements.scanStatus.textContent = "Scanning source files. This may take a moment.";

    try {
        const response = await fetch("/api/scan", {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({repo_path: elements.path.value}),
        });
        const payload = await response.json();
        if (!response.ok) {
            throw new Error(payload.error || "The repository scan failed.");
        }
        renderScan(payload);
        elements.scanStatus.textContent = "Scan completed successfully.";
    } catch (error) {
        showError(error.message || "Unable to complete the scan.");
        elements.scanStatus.textContent = "Scan failed. Check the path and try again.";
    } finally {
        elements.scanButton.disabled = false;
        elements.scanButton.textContent = "Scan repository";
    }
});

document.getElementById("refresh-button").addEventListener("click", async () => {
    elements.error.hidden = true;
    try {
        await loadLatestResults();
    } catch (error) {
        showError(error.message || "Unable to refresh scan results.");
    }
});

document.getElementById("clear-filters").addEventListener("click", () => {
    elements.search.value = "";
    elements.statusFilter.value = "All";
    elements.severityFilter.value = "All";
    applyFilters();
});

elements.search.addEventListener("input", applyFilters);
elements.statusFilter.addEventListener("change", applyFilters);
elements.severityFilter.addEventListener("change", applyFilters);
document.getElementById("close-dialog").addEventListener("click", () => elements.dialog.close());
document.getElementById("dialog-done").addEventListener("click", () => elements.dialog.close());

elements.aiButton.addEventListener("click", async () => {
    if (!selectedFinding || selectedFinding.status === "Exact match") {
        return;
    }
    if (selectedFinding.ai_analysis) {
        renderAIAnalysis(selectedFinding.ai_analysis);
        return;
    }

    elements.aiButton.disabled = true;
    elements.aiButton.textContent = "Analyzing…";
    elements.aiStatus.textContent = "Sending redacted evidence to OpenAI for an explanation.";
    elements.aiContent.replaceChildren();
    try {
        const response = await fetch("/api/ai/explain", {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({finding_id: selectedFinding.id}),
        });
        const payload = await response.json();
        if (!response.ok) {
            throw new Error(payload.error || "AI explanation is unavailable.");
        }
        selectedFinding.ai_analysis = payload;
        renderAIAnalysis(payload);
    } catch (error) {
        elements.aiStatus.textContent = error.message || "AI explanation failed. You can retry.";
    } finally {
        elements.aiButton.disabled = false;
        elements.aiButton.textContent = selectedFinding.ai_analysis
            ? "Show AI explanation"
            : "Retry AI explanation";
    }
});

loadLatestResults().catch(error => showError(error.message || "Unable to load scan results."));
