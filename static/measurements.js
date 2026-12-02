const tableBody = document.getElementById("measurements");
const message = document.getElementById("message");
const previous = document.getElementById("previous");
const next = document.getElementById("next");
const refresh = document.getElementById("refresh");
const exportButton = document.getElementById("export");
const pageInfo = document.getElementById("page-info");
const pageBadge = document.getElementById("page-badge");
const filters = document.getElementById("filters");
const filterError = document.getElementById("filter-error");
const exportError = document.getElementById("export-error");
const siteFilter = document.getElementById("site-filter");
const groupFilter = document.getElementById("group-filter");
const subgroupFilter = document.getElementById("subgroup-filter");
const meterFilter = document.getElementById("meter-filter");
const enteredByFilter = document.getElementById("entered-by-filter");
const dateFormatter = new Intl.DateTimeFormat("sl-SI", {
  dateStyle: "medium",
  timeStyle: "short",
});
const numberFormatter = new Intl.NumberFormat("sl-SI", { maximumFractionDigits: 20 });

let page = 1;
let hasNext = false;
let loading = false;
let currentRequest;
let searchTimer;

async function loadFilters() {
  try {
    const response = await fetch("/api/measure-filters");
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const data = await response.json();
    for (const [select, options] of [
      [siteFilter, data.sites],
      [groupFilter, data.groups],
      [subgroupFilter, data.subGroups],
    ]) {
      const selected = select.value;
      select.replaceChildren(select.options[0]);
      for (const option of options) {
        select.add(new Option(option.name, option.id));
      }
      select.value = Array.from(select.options).some(option => option.value === selected) ? selected : "";
      select.disabled = false;
    }
    filterError.hidden = true;
  } catch (error) {
    console.error("Unable to load measurement filters:", error);
    filterError.textContent = "Filtrov ni bilo mogoče naložiti. Poskusite osvežiti podatke.";
    filterError.hidden = false;
  }
}

function cell(row, text, className = "") {
  const element = document.createElement("td");
  element.textContent = text;
  element.className = className;
  row.appendChild(element);
}

function formatDate(timestamp) {
  const date = new Date(timestamp);
  return Number.isNaN(date.getTime()) ? `${timestamp} ms` : dateFormatter.format(date);
}

function updateControls() {
  previous.disabled = loading || page <= 1;
  next.disabled = loading || !hasNext;
  refresh.disabled = loading;
  pageInfo.textContent = `Stran ${page}`;
  pageBadge.textContent = `Stran ${page}`;
}

async function loadMeasurements(targetPage) {
  if (currentRequest) currentRequest.abort();
  const controller = new AbortController();
  currentRequest = controller;
  page = targetPage;
  hasNext = false;
  loading = true;
  updateControls();
  message.hidden = false;
  message.textContent = "Nalaganje meritev …";
  tableBody.replaceChildren();
  try {
    const params = new URLSearchParams(new FormData(filters));
    params.set("page", targetPage);
    const response = await fetch(`/api/measures?${params}`, { signal: controller.signal });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const data = await response.json();
    if (currentRequest !== controller) return;
    const rows = document.createDocumentFragment();
    for (const measure of data.measures) {
      const row = document.createElement("tr");
      cell(row, formatDate(measure.timestampMs), "date-cell");
      cell(row, measure.site, "site-cell");
      cell(row, `${measure.group} / ${measure.subGroup}`);
      cell(row, measure.meterName, "meter-cell");
      cell(row, `${numberFormatter.format(measure.value)} ${measure.unit}`, "value-cell");
      cell(row, measure.enteredBy);
      cell(row, measure.id, "oid-cell");
      rows.appendChild(row);
    }
    tableBody.replaceChildren(rows);
    page = data.page;
    hasNext = data.hasNext;
    message.hidden = data.measures.length > 0;
    message.textContent = "Na tej strani ni meritev.";
  } catch (error) {
    if (controller.signal.aborted) return;
    console.error("Unable to load measurements:", error);
    hasNext = false;
    message.textContent = "Meritev ni bilo mogoče naložiti. Poskusite znova.";
  } finally {
    if (currentRequest === controller) {
      currentRequest = null;
      loading = false;
      updateControls();
    }
  }
}

previous.addEventListener("click", () => loadMeasurements(page - 1));
next.addEventListener("click", () => loadMeasurements(page + 1));
refresh.addEventListener("click", () => {
  if (!filterError.hidden) loadFilters();
  loadMeasurements(page);
});
exportButton.addEventListener("click", async () => {
  exportButton.disabled = true;
  exportError.hidden = true;
  try {
    const params = new URLSearchParams(new FormData(filters));
    const response = await fetch(`/api/export/measures?${params}`);
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement("a");
    link.href = url;
    link.download = "meritve.xlsx";
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
  } catch (error) {
    console.error("Unable to export measurements:", error);
    exportError.textContent = "Meritev ni bilo mogoče izvoziti. Poskusite znova.";
    exportError.hidden = false;
  } finally {
    exportButton.disabled = false;
  }
});
filters.addEventListener("submit", event => event.preventDefault());
for (const select of [siteFilter, groupFilter, subgroupFilter]) {
  select.addEventListener("change", () => {
    clearTimeout(searchTimer);
    loadMeasurements(1);
  });
}
for (const input of [meterFilter, enteredByFilter]) {
  input.addEventListener("input", () => {
    clearTimeout(searchTimer);
    if (currentRequest) currentRequest.abort();
    currentRequest = null;
    page = 1;
    hasNext = false;
    loading = true;
    updateControls();
    tableBody.replaceChildren();
    message.hidden = false;
    message.textContent = "Nalaganje meritev …";
    searchTimer = setTimeout(() => loadMeasurements(1), 300);
  });
}
loadFilters();
loadMeasurements(page);
