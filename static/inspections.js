function renderInspection(inspection) {
  const row = document.createElement("tr");
  if (inspection.status === "DELETED") row.classList.add("is-deleted");
  cell(row, formatDate(inspection.finishedMs), "date-cell");
  cell(row, inspection.performedBy, "meter-cell");
  cell(row, formatDate(inspection.startedMs));
  cell(row, badge(`${inspection.okCount} OK`, "good"));
  cell(row, inspection.failCount ? badge(`${inspection.failCount} ni OK`, "bad") : badge("0", "muted"));
  cell(row, statusBadge(inspection.status));
  cell(row, inspection.sentBy);

  const detail = document.createElement("div");
  detail.className = "detail";
  const facts = document.createElement("dl");
  facts.className = "facts";
  facts.append(
    detailItem("OID", inspection.id),
    detailItem("Začetek", formatDate(inspection.startedMs)),
    detailItem("Konec", formatDate(inspection.finishedMs)),
    detailItem("Poslal", inspection.sentBy),
  );
  if (inspection.updatedBy) {
    facts.append(detailItem("Posodobil", `${inspection.updatedBy} (${formatDate(inspection.updatedMs)})`));
  }
  if (inspection.status === "DELETED") {
    facts.append(detailItem("Izbrisal", `${inspection.deletedBy ?? "–"} (${formatDate(inspection.deletedMs)})`));
  }
  detail.appendChild(facts);

  const table = document.createElement("table");
  table.className = "inner-table";
  table.innerHTML = "<thead><tr><th>Območje</th><th>Točka</th><th>Rezultat</th><th>Komentar</th><th>Odgovor</th></tr></thead>";
  const body = document.createElement("tbody");
  for (const item of inspection.items) {
    const itemRow = document.createElement("tr");
    if (!item.ok) itemRow.classList.add("is-fail");
    cell(itemRow, item.component ? `${item.area} / ${item.component}` : item.area);
    cell(itemRow, item.pointText, "wrap");
    cell(itemRow, item.ok ? badge("OK", "good") : badge("Ni OK", "bad"));
    cell(itemRow, item.comment, "wrap");
    cell(itemRow, formatDate(item.answeredMs));
    body.appendChild(itemRow);
  }
  table.appendChild(body);
  detail.appendChild(table);
  return { row, detail };
}

setupListPage({
  endpoint: "/api/inspections",
  listKey: "inspections",
  renderRow: renderInspection,
  columns: 7,
  loadingText: "Nalaganje obhodov …",
  emptyText: "Na tej strani ni obhodov.",
  errorText: "Obhodov ni bilo mogoče naložiti. Poskusite znova.",
});
