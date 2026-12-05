/* ATLAS: GitHub-style calendar heatmap. Used on Admin > Statistics > Logins and on players' profiles.
 *
 *   atlasHeatmap(element, days, {noun: "login", nouns: "logins", colors: [...]})
 *
 * days: [{day: "YYYY-MM-DD", n: 3}, ...] oldest first (UTC days). Draws one column per week, Sunday on top.
 * opts.span: text for the period shown when it is not the last year, e.g. "5 Nov 2026 to 5 Dec 2026".
 */
(function () {
  if (window.atlasHeatmap) return;
  var MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  var DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
  var DEFAULT = ["#ebedf0", "#ffd2bd", "#fda57c", "#ec672c", "#a83f10"];

  function parse(s) { var p = s.split("-"); return new Date(Date.UTC(+p[0], +p[1] - 1, +p[2])); }
  function svgEl(name, attrs) {
    var e = document.createElementNS("http://www.w3.org/2000/svg", name);
    for (var k in attrs) e.setAttribute(k, attrs[k]);
    return e;
  }

  window.atlasHeatmap = function (el, days, opts) {
    opts = opts || {};
    var colors = opts.colors || DEFAULT, noun = opts.noun || "login", nouns = opts.nouns || "logins";
    var period = opts.span ? " from " + opts.span : " in the last year";   // opts.span: "5 Nov 2026 to 5 Dec 2026"
    el.innerHTML = "";
    if (!days || !days.length) { el.textContent = "No data."; return; }
    var max = 0, total = 0, active = 0;
    days.forEach(function (d) { max = Math.max(max, d.n); total += d.n; if (d.n) active++; });
    function level(n) {
      if (!n) return 0;
      if (max <= 4) return Math.min(4, n);
      var r = n / max;
      return r > 0.75 ? 4 : r > 0.5 ? 3 : r > 0.25 ? 2 : 1;
    }
    var cell = 11, gap = 3, left = 28, top = 16;
    var first = parse(days[0].day), lead = first.getUTCDay();
    var weeks = Math.ceil((days.length + lead) / 7);
    var w = left + weeks * (cell + gap), h = top + 7 * (cell + gap);
    var svg = svgEl("svg", { viewBox: "0 0 " + w + " " + h, width: "100%", role: "img",
      "aria-label": total + " " + (total === 1 ? noun : nouns) + period, "class": "atlasHeatmapSvg" });
    svg.style.maxWidth = (w * 1.35) + "px";
    [1, 3, 5].forEach(function (r) {
      var t = svgEl("text", { x: 0, y: top + r * (cell + gap) + cell - 2, "font-size": 9, fill: "currentColor", opacity: 0.6 });
      t.textContent = DAYS[r]; svg.appendChild(t);
    });
    var lastMonth = -1;
    days.forEach(function (d, i) {
      var idx = i + lead, col = Math.floor(idx / 7), row = idx % 7;
      var date = parse(d.day), x = left + col * (cell + gap), y = top + row * (cell + gap);
      // month name above the first week that starts in a new month (not squeezed in at the far left)
      if (row === 0 && date.getUTCMonth() !== lastMonth && col < weeks - 1) {
        if (lastMonth !== -1 || date.getUTCDate() <= 14) {
          var m = svgEl("text", { x: x, y: 10, "font-size": 9, fill: "currentColor", opacity: 0.7 });
          m.textContent = MONTHS[date.getUTCMonth()]; svg.appendChild(m);
        }
        lastMonth = date.getUTCMonth();
      }
      var attrs = { x: x, y: y, width: cell, height: cell, rx: 2, ry: 2, fill: colors[level(d.n)],
        "data-day": d.day, "data-n": d.n };
      if (d.inferred) { attrs.stroke = "#001253"; attrs["stroke-width"] = 0.8; attrs["stroke-dasharray"] = "1.5 1"; attrs["class"] = "inferred"; }
      var r = svgEl("rect", attrs);
      var t = svgEl("title", {});
      t.textContent = (d.n ? d.n + " " + (d.n === 1 ? noun : nouns) : "No " + nouns) + " on " +
        DAYS[date.getUTCDay()] + " " + date.getUTCDate() + " " + MONTHS[date.getUTCMonth()] + " " + date.getUTCFullYear() + " (UTC)" +
        (d.inferred ? ". Includes a day filled in from activity (flags or answers) with no login recorded" : "");
      r.appendChild(t); svg.appendChild(r);
    });
    var wrap = document.createElement("div"); wrap.className = "atlasHeatmap";
    var head = document.createElement("div"); head.className = "atlasHeatmapHead";
    head.textContent = total + " " + (total === 1 ? noun : nouns) + period + ", on " + active + (active === 1 ? " day" : " days");
    var legend = document.createElement("div"); legend.className = "atlasHeatmapLegend";
    legend.innerHTML = "<span>Less</span>" + colors.map(function (c) { return '<i style="background:' + c + '"></i>'; }).join("") + "<span>More</span>";
    wrap.appendChild(head); wrap.appendChild(svg); wrap.appendChild(legend);
    el.appendChild(wrap);
    if (!document.getElementById("atlasHeatmapStyle")) {
      var st = document.createElement("style"); st.id = "atlasHeatmapStyle";
      st.textContent = ".atlasHeatmap{overflow-x:auto}.atlasHeatmapHead{font-size:.85rem;margin-bottom:.3rem;opacity:.8}" +
        ".atlasHeatmapSvg rect:hover{stroke:#001253;stroke-width:1}" +
        ".atlasHeatmapLegend{display:flex;gap:3px;align-items:center;justify-content:flex-end;font-size:.72rem;opacity:.75;margin-top:.2rem}" +
        ".atlasHeatmapLegend i{display:inline-block;width:10px;height:10px;border-radius:2px}.atlasHeatmapLegend span{margin:0 .25rem}";
      document.head.appendChild(st);
    }
  };
})();
