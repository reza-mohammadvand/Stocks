"use strict";

const monthlyReportState = {
    rows: [], loaded: false, loading: false, timer: null,
    sortKey: null, sortDirection: null, query: "", selected: new Set(),
    currentMonthOnly: false, currentPeriod: null, issues: [], refreshStatus: null
};

const monthlyReportDateFormatter = new Intl.DateTimeFormat("fa-IR", {
    timeZone: "Asia/Tehran", dateStyle: "short"
});

function formatMonthlyReportTimestamp(value) {
    const date = value ? new Date(value) : null;
    return date && Number.isFinite(date.getTime()) ? monthlyReportDateFormatter.format(date) : "—";
}

function monthlyReportRefreshMessage(refresh = {}, catalogError = "") {
    const format = getDashboardNumberFormatter();
    const completed = Number(refresh.completed) || 0;
    const total = Number(refresh.total) || 0;
    const fatal = refresh.fatal_error || (!refresh.running && refresh.error
        && (!total || completed < total) ? refresh.error : "");
    if (refresh.running) return {
        text: `در حال بررسی: ${format.format(completed)} از ${format.format(total)} نماد`, error: false
    };
    if (fatal) return { text: fatal, error: true };
    if (total && completed >= total) {
        const parts = [`پایان بررسی: ${format.format(total)} نماد`, `${format.format(refresh.updated || 0)} بروزرسانی`];
        if (refresh.errors) parts.push(`${format.format(refresh.errors)} نیازمند بررسی`);
        if (refresh.skipped) parts.push(`${format.format(refresh.skipped)} بدون گزارش جدید`);
        if (catalogError) parts.push(catalogError);
        return { text: parts.join(" · "), error: Boolean(catalogError) };
    }
    return { text: catalogError || "", error: Boolean(catalogError) };
}

function formatMonthlyReportFiscalYear(value) {
    const date = /^(\d{4})\/(\d{1,2})\/(\d{1,2})$/.exec(value || "");
    if (!date) return "—";
    const month = Number(date[2]), day = Number(date[3]);
    const months = ["فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور", "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند"];
    if (month < 1 || month > 12 || day < 1 || day > 31) return "—";
    return `${getDashboardNumberFormatter({ useGrouping: false }).format(day)} ${months[month - 1]}`;
}

function updateMonthlyReportSelection() {
    const state = monthlyReportState;
    const all = document.getElementById("monthly-reports-select-all");
    const count = state.rows.filter(row => state.selected.has(row.symbol)).length;
    // Keep the underlying checked flag true for a partial selection too, so
    // clicking the mixed checkbox clears all selected symbols in one step.
    all.checked = count > 0;
    all.indeterminate = count > 0 && count < state.rows.length;
}

function renderMonthlyReportIssues() {
    const list = document.getElementById("monthly-reports-issues-list");
    list.replaceChildren();
    document.getElementById("monthly-reports-issues-count").textContent = getDashboardNumberFormatter().format(monthlyReportState.issues.length);
    if (!monthlyReportState.issues.length) {
        const empty = document.createElement("p");
        empty.textContent = "دادهٔ ناقص یا خطای دریافت وجود ندارد.";
        list.append(empty);
    }
    monthlyReportState.issues.forEach(issue => {
        const section = document.createElement("section");
        section.className = "monthly-report-issue";
        const title = document.createElement("h4");
        title.textContent = issue.symbol;
        const reasons = document.createElement("ul");
        (issue.reasons || []).forEach(reason => {
            const item = document.createElement("li");
            item.textContent = reason;
            reasons.append(item);
        });
        section.append(title, reasons);
        list.append(section);
    });
}

function monthlyReportCompare(left, right, key, direction) {
    const a = left[key], b = right[key];
    if (a == null && b == null) return 0;
    if (a == null) return 1;
    if (b == null) return -1;
    const result = typeof a === "number" && typeof b === "number"
        ? a - b : String(a).localeCompare(String(b), "fa");
    return direction === "asc" ? result : -result;
}

function renderMonthlyReports() {
    const state = monthlyReportState;
    const table = document.getElementById("monthly-reports-table");
    const wrapper = document.getElementById("monthly-reports-table-wrap");
    if (!table || !wrapper) return;
    const rows = state.rows.filter(row => normalizeSymbol(row.symbol).includes(state.query)
        && (!state.currentMonthOnly || (state.currentPeriod && row.report_period === state.currentPeriod)));
    const key = state.sortKey || "market_value";
    const direction = state.sortDirection || "desc";
    rows.sort((a, b) => monthlyReportCompare(a, b, key, direction)
        || String(a.symbol).localeCompare(String(b.symbol), "fa"));
    table.querySelectorAll("[data-monthly-sort]").forEach(header => {
        const active = header.dataset.monthlySort === key;
        header.setAttribute("aria-sort", active ? (direction === "asc" ? "ascending" : "descending") : "none");
        header.querySelector(".monthly-sort-indicator").textContent = active ? (direction === "asc" ? "↑" : "↓") : "↕";
    });
    const format = getDashboardNumberFormatter({ maximumFractionDigits: 2 });
    const growthFormat = getDashboardNumberFormatter({ maximumFractionDigits: 0, signDisplay: "exceptZero" });
    const createRow = row => {
        const tr = document.createElement("tr");
        tr.title = state.issues.find(issue => issue.symbol === row.symbol)?.reasons?.join(" ") || "";
        ["symbol", "company", "report_period", "updated_at", "fiscal_year", "market_value",
            "cumulative_growth", "monthly_growth", "annual_expected_sales", "expected_net_margin",
            "expected_net_profit", "expected_pe", "expected_ps"].forEach(column => {
            const cell = document.createElement("td");
            const value = row[column];
            if (column === "symbol") cell.className = "stocks-pinned-symbol";
            if (column === "symbol") {
                const label = document.createElement("label");
                label.className = "monthly-report-symbol";
                const checkbox = document.createElement("input");
                checkbox.type = "checkbox";
                checkbox.className = "monthly-report-select";
                checkbox.checked = state.selected.has(row.symbol);
                checkbox.setAttribute("aria-label", `انتخاب ${row.symbol}`);
                checkbox.addEventListener("change", () => {
                    if (checkbox.checked) state.selected.add(row.symbol);
                    else state.selected.delete(row.symbol);
                    updateMonthlyReportSelection();
                });
                label.append(checkbox, document.createTextNode(row.symbol));
                cell.append(label);
            } else if (column === "fiscal_year") {
                cell.textContent = formatMonthlyReportFiscalYear(value);
                if (value) cell.title = value;
            } else if (column === "market_value") {
                cell.textContent = value == null ? "—" : format.format(value / 1e13);
                if (value != null) cell.title = `${format.format(value)} ریال`;
            } else if (column === "annual_expected_sales") {
                cell.textContent = value == null ? "—" : format.format(value / 1e13);
                if (value != null) {
                    cell.title = `${format.format(value / 1e6)} میلیون ریال\nفروش واقعی: ${format.format(row.fiscal_ytd_sales / 1e13)} همت\nبرآورد ماه‌های باقی‌مانده: ${format.format(row.forecast_sales_total / 1e13)} همت\nبرآورد دلاری وزن‌دار با نرخ‌های Dollar.xlsx`;
                }
            } else if (column === "expected_net_margin") {
                cell.textContent = value == null ? "—" : `${format.format(value)}٪`;
                cell.dir = "ltr";
                if (value != null) {
                    cell.style.color = value < 0 ? "var(--negative)" : value > 0 ? "var(--positive)" : "";
                    cell.title = `۵۰٪ آخرین فصل: ${format.format(row.net_margin_latest)}٪\n۳۰٪ میانگین چهار فصل: ${format.format(row.net_margin_four_quarter_average)}٪\n۲۰٪ فصل مشابه سال قبل (${row.net_margin_seasonal_period}): ${format.format(row.net_margin_seasonal)}٪\nفصل برآوردی: ${row.net_margin_next_period}`;
                    const componentLabels = { latest: "آخرین فصل", four_quarter_average: "میانگین چهار فصل", seasonal: "فصل مشابه سال قبل" };
                    for (const adjustment of row.net_margin_adjustments || []) {
                        cell.title += `\nجایگزینی ${componentLabels[adjustment.component]} با حاشیه سود ناخالص (${adjustment.periods.join("، ")}): ${format.format(adjustment.original)}٪ ← ${format.format(adjustment.replacement)}٪`;
                    }
                    if (row.net_margin_twelve_quarter_average != null) {
                        cell.title += `\nمیانگین حاشیه سود خالص ۱۲ فصل: ${format.format(row.net_margin_twelve_quarter_average)}٪`;
                    }
                    if (row.net_margin_history_missing || row.net_margin_gross_missing) {
                        cell.title += "\nبررسی جایگزینی ناقص است؛ جزئیات در فهرست مشکلات دریافت داده.";
                    }
                }
            } else if (column === "expected_net_profit") {
                cell.textContent = value == null ? "—" : format.format(value / 1e13);
                cell.dir = "ltr";
                if (value != null) {
                    if (value < 0) cell.style.color = "var(--negative)";
                    cell.title = `${format.format(value / 1e6)} میلیون ریال\nفروش سالیانه انتظاری × حاشیه سود انتظاری`;
                }
            } else if (column === "expected_pe" || column === "expected_ps") {
                cell.textContent = value == null ? "—" : format.format(value);
                cell.dir = "ltr";
                if (value != null) {
                    if (value < 0) cell.style.color = "var(--negative)";
                    const salesRatio = column === "expected_ps";
                    const denominator = salesRatio ? row.annual_expected_sales : row.expected_net_profit;
                    cell.title = `ارزش بازار ${format.format(row.market_value / 1e13)} همت ÷ ${salesRatio ? "فروش سالیانه انتظاری" : "سود خالص"} ${format.format(denominator / 1e13)} همت`;
                }
            } else if (column.endsWith("_growth")) {
                cell.textContent = value == null ? "—" : `${growthFormat.format(value)}٪`;
                cell.dir = "ltr";
                if (value != null) cell.style.color = value > 0 ? "var(--positive)" : value < 0 ? "var(--negative)" : "";
            } else if (column === "report_period") {
                cell.textContent = row.report_month_label || "—";
                if (row.report_date) cell.title = `پایان دوره: ${row.report_date}`;
            } else if (column === "updated_at") {
                cell.textContent = formatMonthlyReportTimestamp(value);
                cell.dir = "ltr";
                if (column === "updated_at" && row.checked_at) cell.title = `آخرین بررسی: ${formatMonthlyReportTimestamp(row.checked_at)}`;
            } else {
                cell.textContent = value || "—";
            }
            tr.append(cell);
        });
        return tr;
    };
    wrapper.hidden = rows.length === 0;
    const empty = document.getElementById("monthly-reports-empty");
    empty.hidden = !state.loaded || rows.length > 0;
    empty.textContent = state.currentMonthOnly ? "گزارشی برای ماه قبل یافت نشد." : "نمادی یافت نشد.";
    renderWindowedTableBody(wrapper, table, rows, createRow, { columns: 13, rowHeight: 64 });
    initializeFrozenStockTable(wrapper, table);
    updateMonthlyReportSelection();
}

async function loadMonthlyReports({ refresh = false } = {}) {
    const state = monthlyReportState;
    if (state.loading) return;
    const daysInput = document.getElementById("monthly-reports-days");
    if (refresh && !daysInput.reportValidity()) return;
    state.loading = true;
    window.clearTimeout(state.timer);
    const button = document.getElementById("monthly-reports-refresh");
    const status = document.getElementById("monthly-reports-status");
    button.disabled = true;
    button.setAttribute("aria-busy", "true");
    let running = refresh || Boolean(state.refreshStatus?.running);
    try {
        const response = await fetch(refresh ? "/monthly-reports/refresh" : "/monthly-reports", {
            cache: "no-store",
            ...(refresh ? { method: "POST", headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ days: Number(daysInput.value || 0), symbols: [...state.selected] }) } : {})
        });
        const data = await response.json();
        if (!response.ok) {
            if (response.status < 500) running = false;
            throw new Error(data.error || "دریافت گزارش ماهیانه ناموفق بود.");
        }
        if (!Array.isArray(data.stocks)) throw new Error("پاسخ گزارش ماهیانه معتبر نیست.");
        state.rows = data.stocks;
        const symbols = new Set(state.rows.map(row => row.symbol));
        state.selected.forEach(symbol => { if (!symbols.has(symbol)) state.selected.delete(symbol); });
        state.currentPeriod = data.expected_report_period;
        state.issues = data.issues || [];
        state.refreshStatus = data.refresh;
        state.loaded = true;
        running = Boolean(data.refresh?.running);
        const updated = document.getElementById("monthly-reports-updated");
        updated.textContent = `آخرین بروزرسانی: ${formatMonthlyReportTimestamp(data.last_updated)}`;
        document.getElementById("monthly-reports-current-month").title = data.expected_report_month_label || "";
        const message = monthlyReportRefreshMessage(data.refresh, data.catalog_error);
        status.textContent = message.text;
        status.classList.toggle("has-error", message.error);
        renderMonthlyReportIssues();
        renderMonthlyReports();
    } catch (error) {
        status.textContent = error.message || "دریافت گزارش ماهیانه ناموفق بود.";
        status.classList.add("has-error");
    } finally {
        state.loading = false;
        button.disabled = running;
        button.setAttribute("aria-busy", String(running));
        if (running) state.timer = window.setTimeout(() => loadMonthlyReports(), 1500);
    }
}

function initializeMonthlyReportControls() {
    document.getElementById("monthly-reports-refresh")?.addEventListener("click", () => loadMonthlyReports({ refresh: true }));
    document.getElementById("monthly-reports-search")?.addEventListener("input", event => {
        monthlyReportState.query = normalizeSymbol(event.target.value);
        renderMonthlyReports();
    });
    document.getElementById("monthly-reports-current-month")?.addEventListener("change", event => {
        monthlyReportState.currentMonthOnly = event.target.checked;
        renderMonthlyReports();
    });
    document.getElementById("monthly-reports-select-all")?.addEventListener("change", event => {
        monthlyReportState.selected.clear();
        if (event.target.checked) monthlyReportState.rows.forEach(row => monthlyReportState.selected.add(row.symbol));
        renderMonthlyReports();
    });
    const dialog = document.getElementById("monthly-reports-issues-dialog");
    document.getElementById("monthly-reports-issues-button")?.addEventListener("click", () => {
        renderMonthlyReportIssues();
        dialog.showModal();
    });
    dialog?.addEventListener("click", event => {
        if (event.target !== dialog) return;
        const rect = dialog.getBoundingClientRect();
        if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) dialog.close();
    });
    document.querySelectorAll("[data-monthly-sort]").forEach(header => {
        header.querySelector("button").addEventListener("click", () => {
            const key = header.dataset.monthlySort;
            const state = monthlyReportState;
            if (state.sortKey !== key) {
                state.sortKey = key;
                state.sortDirection = "asc";
            } else if (state.sortDirection === "asc") {
                state.sortDirection = "desc";
            } else {
                state.sortKey = null;
                state.sortDirection = null;
            }
            renderMonthlyReports();
        });
    });
    initializeStockTableDragScroll("monthly-reports-table-wrap");
    // Poll SQLite only; contacting the report provider is explicitly manual after bootstrap.
    window.setInterval(() => {
        if (monthlyReportState.loaded) loadMonthlyReports();
    }, DASHBOARD_AUTO_REFRESH_INTERVAL);
}
