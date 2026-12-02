// 根据当前已填写的挂点行，重建所有“指定挂点”下拉框，并维护挂点序号显示。
// 回填时服务端已按保存的手选序号渲染 <option selected> 与 data-selected；
// 这里的重建只服务于用户现场增改挂点行，且必须把原选择（手选挂点 vs
// “不指定（自动选点）”）原样保留。
(function () {
  const pointRows = Array.from(document.querySelectorAll(".point-row"));
  const pinSelects = Array.from(document.querySelectorAll(".pin-select"));
  const form = document.getElementById("plan-form");

  function activePoints() {
    const pts = [];
    pointRows.forEach((row) => {
      const x = row.querySelector(".point-x").value.trim();
      if (x !== "") {
        pts.push({
          ord: pts.length, // 后端忽略空行后按相同顺序生成挂点 id（紧凑序号）
          row: row.dataset.row,
          x,
        });
      }
    });
    return pts;
  }

  function refresh() {
    const pts = activePoints();

    // 挂点序号：有值的行按有效行紧凑编号，空行显示其物理行号。
    pointRows.forEach((row) => {
      const label = row.querySelector(".point-ord");
      const x = row.querySelector(".point-x").value.trim();
      if (x === "") {
        label.textContent = Number(row.dataset.row) + 1;
      }
    });
    pts.forEach((p) => {
      const row = pointRows.find((r) => r.dataset.row === p.row);
      if (row) row.querySelector(".point-ord").textContent = p.ord + 1;
    });

    pinSelects.forEach((sel) => {
      // 优先信任已保存/已同步的 data-selected，其次是浏览器当前值
      // （服务端首屏渲染的 selected 会体现在 sel.value 上）。
      const previous = sel.dataset.selected || sel.value || "";
      sel.innerHTML = '<option value="">不指定（自动选点）</option>';
      pts.forEach((p) => {
        const opt = document.createElement("option");
        opt.value = String(p.ord);
        opt.textContent = `第 ${p.ord + 1} 号挂点（${p.x}）`;
        sel.appendChild(opt);
      });
      const stillExists = pts.some((p) => String(p.ord) === previous);
      sel.value = stillExists ? previous : "";
      sel.dataset.selected = sel.value;
      // 给下拉一个可观测的状态标记，便于样式/测试区分手选与自动。
      sel.dataset.pinState = sel.value === "" ? "auto" : "manual";
    });
  }

  pointRows.forEach((row) => {
    row.querySelector(".point-x").addEventListener("input", refresh);
    row.querySelector(".point-hole").addEventListener("change", refresh);
  });

  pinSelects.forEach((sel) =>
    sel.addEventListener("change", () => {
      sel.dataset.selected = sel.value;
      sel.dataset.pinState = sel.value === "" ? "auto" : "manual";
    })
  );

  if (form) {
    form.addEventListener("submit", refresh);
  }
  // 浏览器前进/后退命中 bfcache 时，按当前 DOM 重新同步一次。
  window.addEventListener("pageshow", refresh);

  refresh();
})();
