// 根据当前已填写的挂点行，重建所有“指定挂点”下拉框，并维护挂点序号显示。
(function () {
  const pointRows = Array.from(document.querySelectorAll(".point-row"));
  const pinSelects = Array.from(document.querySelectorAll(".pin-select"));

  function activePoints() {
    const pts = [];
    pointRows.forEach((row) => {
      const x = row.querySelector(".point-x").value.trim();
      if (x !== "") {
        pts.push({
          ord: pts.length + 1, // 后端会忽略空行，序号按有效行重新编号
          row: row.dataset.row,
          x,
        });
      }
    });
    return pts;
  }

  function refresh() {
    const pts = activePoints();
    pointRows.forEach((row) => {
      const label = row.querySelector(".point-ord");
      const x = row.querySelector(".point-x").value.trim();
      if (x === "") {
        label.textContent = pointRows.indexOf(row) + 1;
      }
    });
    // 有效行的展示序号
    pts.forEach((p, i) => {
      const row = pointRows.find((r) => r.dataset.row === p.row);
      row.querySelector(".point-ord").textContent = i + 1;
    });

    pinSelects.forEach((sel) => {
      const previous = sel.dataset.selected || sel.value || "";
      sel.innerHTML = '<option value="">不指定（自动选点）</option>';
      pts.forEach((p, i) => {
        const opt = document.createElement("option");
        opt.value = String(i); // 后端忽略空行后按相同顺序生成挂点 id
        opt.textContent = `第 ${i + 1} 号挂点（${p.x}）`;
        sel.appendChild(opt);
      });
      sel.value = pts.some((_, i) => String(i) === previous) ? previous : "";
      sel.dataset.selected = sel.value;
    });
  }

  pointRows.forEach((row) => {
    row.querySelector(".point-x").addEventListener("input", refresh);
    row.querySelector(".point-hole").addEventListener("change", refresh);
  });
  pinSelects.forEach((sel) =>
    sel.addEventListener("change", () => {
      sel.dataset.selected = sel.value;
    })
  );

  document.getElementById("plan-form").addEventListener("submit", refresh);
  refresh();
})();
