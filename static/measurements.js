const tableBody = document.getElementById("measurements");
const message = document.getElementById("message");
const previous = document.getElementById("previous");
const next = document.getElementById("next");
const refresh = document.getElementById("refresh");
const pageInfo = document.getElementById("page-info");
const pageBadge = document.getElementById("page-badge");
const dateFormatter = new Intl.DateTimeFormat("sl-SI", {
  dateStyle: "medium",
  timeStyle: "short",
});
const numberFormatter = new Intl.NumberFormat("sl-SI", { maximumFractionDigits: 20 });

let page = 1;
let hasNext = false;
let loading = false;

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
  loading = true;
  updateControls();
  message.hidden = false;
  message.textContent = "Nalaganje meritev …";
  try {
    const response = await fetch(`/api/measures?page=${targetPage}`);
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const data = await response.json();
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
    console.error("Unable to load measurements:", error);
    message.textContent = "Meritev ni bilo mogoče naložiti. Poskusite znova.";
  } finally {
    loading = false;
    updateControls();
  }
}

previous.addEventListener("click", () => loadMeasurements(page - 1));
next.addEventListener("click", () => loadMeasurements(page + 1));
refresh.addEventListener("click", () => loadMeasurements(page));
loadMeasurements(page);
