const dateFormatter = new Intl.DateTimeFormat("sl-SI", { dateStyle: "medium", timeStyle: "short" });
const numberFormatter = new Intl.NumberFormat("sl-SI", { maximumFractionDigits: 2 });

function formatDate(timestamp) {
  if (timestamp === null || timestamp === undefined) return "";
  const date = new Date(timestamp);
  return Number.isNaN(date.getTime()) ? `${timestamp} ms` : dateFormatter.format(date);
}

function cell(row, content, className = "") {
  const element = document.createElement("td");
  if (content instanceof Node) element.appendChild(content);
  else element.textContent = content ?? "";
  element.className = className;
  row.appendChild(element);
  return element;
}

function badge(text, kind) {
  const element = document.createElement("span");
  element.className = `badge badge-${kind}`;
  element.textContent = text;
  return element;
}

function statusBadge(status) {
  return status === "DELETED" ? badge("Izbrisano", "bad") : badge("Zaključeno", "good");
}

function detailItem(label, value) {
  const wrap = document.createElement("div");
  const term = document.createElement("dt");
  term.textContent = label;
  const description = document.createElement("dd");
  description.textContent = value === null || value === undefined || value === "" ? "–" : value;
  wrap.append(term, description);
  return wrap;
}

// Sets up a paginated, filterable list page. renderRow(item) returns { row, detail }
// where detail is an optional element shown when the row is clicked.
function setupListPage({ endpoint, listKey, renderRow, columns, emptyText, errorText, loadingText }) {
  const tableBody = document.getElementById("rows");
  const message = document.getElementById("message");
  const previous = document.getElementById("previous");
  const next = document.getElementById("next");
  const refresh = document.getElementById("refresh");
  const pageInfo = document.getElementById("page-info");
  const pageBadge = document.getElementById("page-badge");
  const filters = document.getElementById("filters");
  let page = 1;
  let hasNext = false;
  let loading = false;
  let currentRequest = null;
  let searchTimer;

  function updateControls() {
    previous.disabled = loading || page <= 1;
    next.disabled = loading || !hasNext;
    refresh.disabled = loading;
    pageInfo.textContent = `Stran ${page}`;
    pageBadge.textContent = `Stran ${page}`;
  }

  function showLoading() {
    message.hidden = false;
    message.textContent = loadingText;
    tableBody.replaceChildren();
  }

  function appendRow(fragment, item) {
    const { row, detail } = renderRow(item);
    row.classList.add("expandable");
    row.tabIndex = 0;
    row.setAttribute("aria-expanded", "false");
    const detailRow = document.createElement("tr");
    detailRow.className = "detail-row";
    detailRow.hidden = true;
    const detailCell = document.createElement("td");
    detailCell.colSpan = columns;
    detailCell.appendChild(detail);
    detailRow.appendChild(detailCell);
    const toggle = () => {
      detailRow.hidden = !detailRow.hidden;
      row.setAttribute("aria-expanded", String(!detailRow.hidden));
    };
    row.addEventListener("click", toggle);
    row.addEventListener("keydown", event => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        toggle();
      }
    });
    fragment.append(row, detailRow);
  }

  async function load(targetPage) {
    if (currentRequest) currentRequest.abort();
    const controller = new AbortController();
    currentRequest = controller;
    page = targetPage;
    hasNext = false;
    loading = true;
    updateControls();
    showLoading();
    try {
      const params = new URLSearchParams(new FormData(filters));
      params.set("page", targetPage);
      const response = await fetch(`${endpoint}?${params}`, { signal: controller.signal });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const data = await response.json();
      if (currentRequest !== controller) return;
      const fragment = document.createDocumentFragment();
      for (const item of data[listKey]) appendRow(fragment, item);
      tableBody.replaceChildren(fragment);
      page = data.page;
      hasNext = data.hasNext;
      message.hidden = data[listKey].length > 0;
      message.textContent = emptyText;
    } catch (error) {
      if (controller.signal.aborted) return;
      console.error("Unable to load list:", error);
      hasNext = false;
      message.hidden = false;
      message.textContent = errorText;
    } finally {
      if (currentRequest === controller) {
        currentRequest = null;
        loading = false;
        updateControls();
      }
    }
  }

  previous.addEventListener("click", () => load(page - 1));
  next.addEventListener("click", () => load(page + 1));
  refresh.addEventListener("click", () => load(page));
  filters.addEventListener("submit", event => event.preventDefault());
  for (const element of filters.elements) {
    if (element.tagName === "SELECT" || element.type === "checkbox") {
      element.addEventListener("change", () => {
        clearTimeout(searchTimer);
        load(1);
      });
    } else {
      element.addEventListener("input", () => {
        clearTimeout(searchTimer);
        if (currentRequest) currentRequest.abort();
        currentRequest = null;
        page = 1;
        hasNext = false;
        loading = true;
        updateControls();
        showLoading();
        searchTimer = setTimeout(() => load(1), 300);
      });
    }
  }
  load(1);
  return { load };
}
