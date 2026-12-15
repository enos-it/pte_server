const supplierFilter = document.getElementById("supplier-filter");

async function loadSuppliers() {
  try {
    const response = await fetch("/api/reference-data");
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const data = await response.json();
    for (const supplier of data.chipSuppliers) supplierFilter.add(new Option(supplier.name, supplier.id));
  } catch (error) {
    console.error("Unable to load suppliers:", error);
  }
}

function weighingsTable(weighings) {
  const table = document.createElement("table");
  table.className = "inner-table";
  table.innerHTML = "<thead><tr><th>Tehtanje</th><th>Prihod</th><th>Bruto (kg)</th><th>Tara (kg)</th><th>Neto (kg)</th></tr></thead>";
  const body = document.createElement("tbody");
  for (const weighing of weighings) {
    const row = document.createElement("tr");
    cell(row, weighing.weighingId);
    cell(row, formatDate(weighing.arrivedMs));
    cell(row, numberFormatter.format(weighing.grossKg));
    cell(row, numberFormatter.format(weighing.tareKg));
    cell(row, numberFormatter.format(weighing.netKg));
    body.appendChild(row);
  }
  table.appendChild(body);
  return table;
}

function samplesTable(samples) {
  const table = document.createElement("table");
  table.className = "inner-table";
  table.innerHTML = "<thead><tr><th>Vzorec</th><th>Mokra (g)</th><th>Suha (g)</th><th>Tara (g)</th><th>Vlaga (%)</th></tr></thead>";
  const body = document.createElement("tbody");
  samples.forEach((sample, index) => {
    const row = document.createElement("tr");
    cell(row, index + 1);
    cell(row, numberFormatter.format(sample.wetG));
    cell(row, numberFormatter.format(sample.dryG));
    cell(row, numberFormatter.format(sample.tareG));
    cell(row, numberFormatter.format(sample.moisture));
    body.appendChild(row);
  });
  table.appendChild(body);
  return table;
}

function renderDelivery(delivery) {
  const row = document.createElement("tr");
  if (delivery.status === "DELETED") row.classList.add("is-deleted");
  cell(row, formatDate(delivery.dryingStartedMs), "date-cell");
  cell(row, delivery.number, "meter-cell");
  cell(row, delivery.supplier, "site-cell");
  cell(row, delivery.plate);
  cell(row, `${numberFormatter.format(delivery.netKg)} kg`, "value-cell");
  cell(row, `${numberFormatter.format(delivery.moistureAvg)} %`);
  cell(row, statusBadge(delivery.status));
  cell(row, delivery.sentBy);

  const detail = document.createElement("div");
  detail.className = "detail";
  const facts = document.createElement("dl");
  facts.className = "facts";
  facts.append(
    detailItem("OID", delivery.id),
    detailItem("Komplet vzorcev", delivery.sampleSet),
    detailItem("Začetek sušenja", formatDate(delivery.dryingStartedMs)),
    detailItem("Konec sušenja", formatDate(delivery.driedMs)),
    detailItem("Ustvaril", delivery.createdBy),
    detailItem("Vzorčil", delivery.sampledBy),
    detailItem("Sušil", delivery.driedBy),
    detailItem("Posodobil", `${delivery.updatedBy} (${formatDate(delivery.updatedMs)})`),
    detailItem("Poslal", delivery.sentBy),
  );
  if (delivery.status === "DELETED") {
    facts.append(detailItem("Izbrisal", `${delivery.deletedBy ?? "–"} (${formatDate(delivery.deletedMs)})`));
  }
  detail.appendChild(facts);
  const heading = (text) => Object.assign(document.createElement("h3"), { textContent: text });
  detail.append(heading("Vzorci"), samplesTable(delivery.samples), heading("Tehtanja"));
  if (delivery.weighings.length) detail.appendChild(weighingsTable(delivery.weighings));
  else detail.append(Object.assign(document.createElement("p"), { className: "muted", textContent: "Ni tehtanj." }));
  return { row, detail };
}

loadSuppliers();
setupListPage({
  endpoint: "/api/chip/deliveries",
  listKey: "deliveries",
  renderRow: renderDelivery,
  columns: 8,
  loadingText: "Nalaganje dostav …",
  emptyText: "Na tej strani ni dostav.",
  errorText: "Dostav ni bilo mogoče naložiti. Poskusite znova.",
});
