/* ATLAS admin additions, added to every admin page:
 *   Admin > Submissions: a "Question answers" tab next to CTF's own list of final-flag submissions.
 *   Admin > Statistics:  tabs Overview (CTF's own page) | Players | Geolocation | Map | IP addresses |
 *                        Solves & timing | Logins.
 * CTF's admin templates are not changed: the existing page content becomes the first tab.
 */
(function () {
  "use strict";
  var API = "/plugins/atlas/admin/";
  var path = location.pathname.replace(/\/+$/, "");

  function esc(s) { var d = document.createElement("div"); d.textContent = s == null ? "" : String(s); return d.innerHTML; }
  function get(url) {
    return fetch(url, { credentials: "same-origin", headers: { Accept: "application/json" } })
      .then(function (r) { return r.json(); });
  }
  function when(iso) {
    if (!iso) return "-";
    var d = new Date(iso);
    try {
      return new Intl.DateTimeFormat(undefined, { year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit",
        second: "2-digit", hour12: false, timeZone: window.ATLAS_TZ || "UTC", timeZoneName: "short" }).format(d);
    } catch (e) { return d.toISOString().replace("T", " ").slice(0, 19) + " UTC"; }
  }
  function stamp(iso) { return iso ? '<span data-time="' + esc(iso) + '">' + esc(when(iso)) + "</span>" : "-"; }
  function ago(iso) {
    if (!iso) return "never";
    var s = (Date.now() - new Date(iso).getTime()) / 1000;
    if (s < 90) return "just now";
    if (s < 5400) return Math.round(s / 60) + " min ago";
    if (s < 129600) return Math.round(s / 3600) + " h ago";
    return Math.round(s / 86400) + " days ago";
  }
  function dur(s) {
    if (s === null || s === undefined) return "N/A";
    if (s < 60) return s + " s";
    var m = Math.round(s / 60); if (m < 60) return m + " min";
    var h = Math.floor(m / 60); if (h < 48) return h + " h " + (m % 60) + " min";
    return Math.round(h / 24) + " days";
  }
  function flag(code) {
    if (!code || code.length !== 2) return "";
    return String.fromCodePoint.apply(null, code.toUpperCase().split("").map(function (c) { return 127397 + c.charCodeAt(0); })) + " ";
  }
  function userLink(id, name) {
    return id ? '<a href="/admin/users/' + id + '">' + esc(name || ("#" + id)) + "</a>" : esc(name || "-");
  }
  function kpis(items) {
    return '<div class="atlasKpis">' + items.map(function (k) {
      return '<div class="atlasKpi"><span>' + esc(k[0]) + "</span><strong>" + esc(k[1]) + "</strong>" +
        (k[2] ? "<small>" + esc(k[2]) + "</small>" : "") + "</div>";
    }).join("") + "</div>";
  }
  function bars(rows, label, value, opts) {
    opts = opts || {};
    var max = rows.reduce(function (m, r) { return Math.max(m, value(r)); }, 0) || 1;
    if (!rows.length) return '<p class="text-muted">Nothing yet.</p>';
    return '<div class="atlasBars">' + rows.map(function (r) {
      var v = value(r);
      return '<div class="atlasBar" title="' + esc(label(r, true)) + ": " + v + '"><span class="atlasBarLabel">' + label(r) +
        '</span><span class="atlasBarTrack"><span style="width:' + (100 * v / max) + '%"></span></span><span class="atlasBarValue">' + v + "</span></div>";
    }).join("") + "</div>";
  }
  function columns(values, labels, title) {
    var max = Math.max.apply(null, values.concat([1]));
    return '<div class="atlasCols" aria-label="' + esc(title) + '">' + values.map(function (v, i) {
      return '<div class="atlasCol" title="' + esc(labels[i]) + ": " + v + '"><span style="height:' + (100 * v / max) + '%"></span><small>' +
        esc(labels[i].length > 5 ? "" : labels[i]) + "</small></div>";
    }).join("") + "</div>";
  }
  function table(head, rows, empty) {
    if (!rows.length) return '<p class="text-muted">' + (empty || "Nothing yet.") + "</p>";
    return '<div class="table-responsive atlasTableWrap"><table class="table table-sm table-striped atlasTable"><thead><tr>' +
      head.map(function (h) { return "<th" + (h.charAt(0) === "#" ? ' class="text-right"' : "") + ">" + esc(h.replace(/^#/, "")) + "</th>"; }).join("") +
      "</tr></thead><tbody>" + rows.map(function (r) { return "<tr>" + r.map(function (c, i) {
        return "<td" + (head[i].charAt(0) === "#" ? ' class="text-right"' : "") + ">" + c + "</td>"; }).join("") + "</tr>"; }).join("") +
      "</tbody></table></div>";
  }
  function section(title, body, note) {
    return '<div class="card mb-3 atlasCard" data-title="' + esc(title) + '"><div class="card-header d-flex align-items-center"><strong>' + esc(title) + "</strong>" +
      (note ? ' <small class="text-muted ml-2">' + esc(note) + "</small>" : "") +
      '<button type="button" class="btn btn-sm btn-link ml-auto atlasCsv" title="Download this table as CSV">CSV</button></div>' +
      '<div class="card-body">' + body + "</div></div>";
  }

  var GO_ICON = '<svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true" style="vertical-align:-2px"><path fill="currentColor" d="M9.5 3a6.5 6.5 0 0 1 5.2 10.4l5.4 5.4-1.4 1.4-5.4-5.4A6.5 6.5 0 1 1 9.5 3m0 2a4.5 4.5 0 1 0 0 9 4.5 4.5 0 0 0 0-9"/></svg>';
  function goButton(attr) {
    return '<button type="button" class="btn btn-sm btn-primary atlasGo" ' + attr + ' title="Search now (or press Enter). Results also update as you type.">' + GO_ICON + " Search</button>";
  }
  /* Enter in any text box of `box` runs `run` at once (no waiting for the typing pause). */
  function onEnter(box, run) {
    box.addEventListener("keydown", function (e) {
      if (e.key === "Enter" && e.target.matches("input:not([type=checkbox]):not([type=radio]), select")) { e.preventDefault(); run(); }
    });
  }
  function fmtDay(iso) {
    var p = (iso || "").split("-"); if (p.length !== 3) return iso || "";
    return +p[2] + " " + ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][+p[1] - 1] + " " + p[0];
  }
  /* "5 Nov 2026 to 5 Dec 2026" for a window {from, to, days} sent by the server. */
  function span(w, fallback) {
    if (!w) return fallback || "";
    return w.from === w.to ? fmtDay(w.from) : fmtDay(w.from) + " to " + fmtDay(w.to);
  }

  /* CSV of the table shown in a card, in the order it is sorted on screen. */
  function tableCsv(tableEl) {
    function cell(td) { return '"' + td.innerText.replace(/[\u25B2\u25BC]/g, "").replace(/\s+/g, " ").trim().replace(/"/g, '""') + '"'; }
    var lines = [];
    tableEl.querySelectorAll("tr").forEach(function (tr) {
      lines.push([].map.call(tr.querySelectorAll("th,td"), function (c) {
        var v = cell(c);
        return /^"[=+\-@]/.test(v) && !/^"-?\d/.test(v) ? '"\'' + v.slice(1) : v;   // no spreadsheet formulas
      }).join(","));
    });
    return "\ufeff" + lines.join("\r\n");
  }
  function download(name, text, mime) {
    var a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([text], { type: mime || "text/csv" }));
    a.download = name; document.body.appendChild(a); a.click();
    setTimeout(function () { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
  }
  function slug(s) { return (s || "export").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 60); }
  document.addEventListener("click", function (e) {
    var b = e.target.closest(".atlasCsv"); if (!b) return;
    var card = b.closest(".atlasCard"), t = card && card.querySelector("table");
    var all = card && card.querySelector('[data-pt="csv"]');
    if (all) { all.click(); return; }            // a table split into pages: export every row, not only the page
    if (!t) { alert("There is no table to export here."); return; }
    download(slug(card.getAttribute("data-title")) + "-" + new Date().toISOString().slice(0, 10) + ".csv", tableCsv(t));
  });


  /* A table whose columns sort on click. cols: [{key, label, num, html(row), sort(row)}] */
  function sortable(el, cols, rows, opts) {
    opts = opts || {};
    var state = { key: opts.key || cols[0].key, dir: opts.dir || (cols.filter(function (c) { return c.key === (opts.key || cols[0].key); })[0].num ? -1 : 1) };
    function val(c, r) { return c.sort ? c.sort(r) : r[c.key]; }
    function render() {
      var c = cols.filter(function (x) { return x.key === state.key; })[0];
      var sorted = rows.slice().sort(function (a, b) {
        var x = val(c, a), y = val(c, b);
        if (x === null || x === undefined) x = c.num ? -Infinity : "";
        if (y === null || y === undefined) y = c.num ? -Infinity : "";
        if (typeof x === "string") x = x.toLowerCase();
        if (typeof y === "string") y = y.toLowerCase();
        return (x < y ? -1 : x > y ? 1 : 0) * state.dir;
      });
      if (!rows.length) { el.innerHTML = '<p class="text-muted">' + (opts.empty || "Nothing matches.") + "</p>"; return; }
      el.innerHTML = '<div class="table-responsive atlasTableWrap"><table class="table table-sm table-striped atlasTable atlasSortable"><thead><tr>' +
        cols.map(function (x) {
          var arrow = x.key === state.key ? (state.dir > 0 ? " &#9650;" : " &#9660;") : "";
          return '<th data-key="' + x.key + '"' + (x.num ? ' class="text-right"' : "") + ' title="Sort">' + esc(x.label) + arrow + "</th>";
        }).join("") + "</tr></thead><tbody>" +
        sorted.map(function (r) { return "<tr>" + cols.map(function (x) {
          return "<td" + (x.num ? ' class="text-right"' : "") + ">" + (x.html ? x.html(r) : esc(r[x.key])) + "</td>"; }).join("") + "</tr>"; }).join("") +
        "</tbody></table></div>" + (opts.footer ? '<small class="text-muted">' + opts.footer(sorted.length) + "</small>" : "");
    }
    el.onclick = function (e) {
      var th = e.target.closest("th[data-key]"); if (!th) return;
      var k = th.getAttribute("data-key"), c = cols.filter(function (x) { return x.key === k; })[0];
      if (state.key === k) state.dir = -state.dir; else { state.key = k; state.dir = c.num ? -1 : 1; }
      render();
    };
    render();
  }
  /* Page numbers: First, Prev, 1 ... 4 5 [6] 7 8 ... 20, Next, Last, and a "Page" list to jump anywhere. */
  function pagerHtml(page, pages) {
    if (pages <= 1) return "";
    var h = '<ul class="pagination pagination-sm mb-0 atlasPager">' +
      '<li class="page-item' + (page === 1 ? " disabled" : "") + '"><a class="page-link" href="#" data-pg="1" title="First page">&laquo;</a></li>' +
      '<li class="page-item' + (page === 1 ? " disabled" : "") + '"><a class="page-link" href="#" data-pg="' + (page - 1) + '" title="Previous page">&lsaquo;</a></li>';
    for (var p = 1; p <= pages; p++) {
      if (p > 2 && p < pages - 1 && Math.abs(p - page) > 2) { if (p === 3 || p === pages - 2) h += '<li class="page-item disabled"><span class="page-link">...</span></li>'; continue; }
      h += '<li class="page-item' + (p === page ? " active" : "") + '"><a class="page-link" href="#" data-pg="' + p + '">' + p + "</a></li>";
    }
    h += '<li class="page-item' + (page === pages ? " disabled" : "") + '"><a class="page-link" href="#" data-pg="' + (page + 1) + '" title="Next page">&rsaquo;</a></li>' +
      '<li class="page-item' + (page === pages ? " disabled" : "") + '"><a class="page-link" href="#" data-pg="' + pages + '" title="Last page">&raquo;</a></li></ul>';
    if (pages > 1) {
      h += '<label class="mb-0 small atlasPgJump">Page <select class="form-control form-control-sm d-inline-block" data-pgsel style="width:auto">';
      for (var q = 1; q <= Math.min(pages, 1000); q++) h += "<option" + (q === page ? " selected" : "") + ">" + q + "</option>";
      h += "</select> of " + pages + "</label>";
    }
    return h;
  }
  /* A table split into pages, with sortable columns, rows per page, an optional "Show top N" choice and search.
     cols: [{key, label, num, html(row), sort(row), csv(row)}]; opts: {per, top: [10, 20, ...], topLabel, search(row, q),
     empty, csvName, key, dir}. The CSV button exports every row that matches (not only the page shown). */
  function pagedTable(host, cols, rows, opts) {
    opts = opts || {};
    var el = document.createElement("div");      // a fresh box each call, so handlers never pile up
    host.innerHTML = ""; host.appendChild(el);
    var st = { key: opts.key || null, dir: opts.dir || 1, page: 1, per: opts.per || 25, top: opts.topDefault || 0, q: "" };
    var PERS = [10, 25, 50, 100, 250];
    el.innerHTML = '<div class="atlasPgBar">' +
      (opts.top ? '<label class="mb-0 small">' + esc(opts.topLabel || "Show") + ' <select class="form-control form-control-sm d-inline-block" data-pt="top" style="width:auto">' +
        opts.top.map(function (n) { return '<option value="' + n + '"' + (n === st.top ? " selected" : "") + ">" + (n ? "Top " + n : "All") + "</option>"; }).join("") + "</select></label>" : "") +
      (opts.search ? '<input class="form-control form-control-sm" data-pt="q" placeholder="' + esc(opts.searchLabel || "Find in this table") + '" style="max-width:220px">' + goButton('data-pt="go"') : "") +
      '<label class="mb-0 small">Rows per page <select class="form-control form-control-sm d-inline-block" data-pt="per" style="width:auto">' +
        PERS.map(function (n) { return "<option" + (n === st.per ? " selected" : "") + ">" + n + "</option>"; }).join("") + "</select></label>" +
      (opts.csvName ? '<button type="button" class="btn btn-sm btn-outline-secondary" data-pt="csv" title="Every matching row, not only this page">CSV (all rows)</button>' : "") +
      '<small class="text-muted ml-auto" data-pt="count"></small></div><div data-pt="body"></div><div class="atlasPgNav" data-pt="nav"></div>';
    function val(c, r) { return c.sort ? c.sort(r) : r[c.key]; }
    function current() {
      var list = st.top ? rows.slice(0, st.top) : rows;          // top N in the order given (rank order)
      if (st.q) list = list.filter(function (r) { return opts.search(r, st.q); });
      if (st.key !== null) {
        var c = cols.filter(function (x) { return x.key === st.key; })[0];
        list = list.slice().sort(function (a, b) {
          var x = val(c, a), y = val(c, b);
          if (x === null || x === undefined || x === "") x = c.num ? -Infinity : "~";
          if (y === null || y === undefined || y === "") y = c.num ? -Infinity : "~";
          if (typeof x === "string") x = x.toLowerCase();
          if (typeof y === "string") y = y.toLowerCase();
          return (x < y ? -1 : x > y ? 1 : 0) * st.dir;
        });
      }
      return list;
    }
    function render() {
      var list = current(), pages = Math.max(1, Math.ceil(list.length / st.per));
      if (st.page > pages) st.page = pages;
      var start = (st.page - 1) * st.per, shown = list.slice(start, start + st.per);
      el.querySelector('[data-pt="count"]').textContent = list.length ? "Showing " + (start + 1) + "-" + (start + shown.length) + " of " + list.length +
        (list.length !== rows.length ? " (" + rows.length + " in total)" : "") : "";
      el.querySelector('[data-pt="body"]').innerHTML = !list.length ? '<p class="text-muted">' + esc(opts.empty || "Nothing matches.") + "</p>" :
        '<div class="table-responsive atlasTableWrap"><table class="table table-sm table-striped atlasTable atlasSortable"><thead><tr>' +
        cols.map(function (x) {
          var arrow = x.key === st.key ? (st.dir > 0 ? " &#9650;" : " &#9660;") : "";
          return '<th data-key="' + x.key + '"' + (x.num ? ' class="text-right"' : "") + ' title="Sort">' + esc(x.label) + arrow + "</th>";
        }).join("") + "</tr></thead><tbody>" +
        shown.map(function (r) { return "<tr>" + cols.map(function (x) {
          return "<td" + (x.num ? ' class="text-right"' : "") + ">" + (x.html ? x.html(r) : esc(r[x.key])) + "</td>"; }).join("") + "</tr>"; }).join("") +
        "</tbody></table></div>";
      el.querySelector('[data-pt="nav"]').innerHTML = pagerHtml(st.page, pages);
    }
    el.addEventListener("click", function (e) {
      var th = e.target.closest("th[data-key]");
      if (th) {
        var k = th.getAttribute("data-key"); k = isNaN(+k) ? k : (typeof cols[0].key === "number" ? +k : k);
        var c = cols.filter(function (x) { return String(x.key) === String(k); })[0];
        if (String(st.key) === String(c.key)) st.dir = -st.dir; else { st.key = c.key; st.dir = c.num ? -1 : 1; }
        st.page = 1; render(); return;
      }
      var a = e.target.closest("[data-pg]");
      if (a) { e.preventDefault(); if (a.parentNode.classList.contains("disabled")) return; st.page = +a.getAttribute("data-pg"); render(); el.scrollIntoView({ block: "nearest" }); return; }
      if (e.target.closest('[data-pt="go"]')) { st.q = el.querySelector('[data-pt="q"]').value.trim().toLowerCase(); st.page = 1; render(); return; }
      if (e.target.closest('[data-pt="csv"]')) {
        var list = current();
        var lines = [cols.map(function (c) { return '"' + c.label.replace(/"/g, '""') + '"'; }).join(",")].concat(list.map(function (r) {
          return cols.map(function (c) {
            var v = c.csv ? c.csv(r) : r[c.key]; v = v === null || v === undefined ? "" : String(v);
            if (/^[=+\-@]/.test(v) && !/^-?\d/.test(v)) v = "'" + v;
            return '"' + v.replace(/"/g, '""') + '"';
          }).join(",");
        }));
        download(slug(opts.csvName) + "-" + new Date().toISOString().slice(0, 10) + ".csv", "\ufeff" + lines.join("\r\n"));
      }
    });
    el.addEventListener("change", function (e) {
      if (e.target.matches("[data-pgsel]")) { st.page = +e.target.value; render(); }
      else if (e.target.matches('[data-pt="per"]')) { st.per = +e.target.value; st.page = 1; render(); }
      else if (e.target.matches('[data-pt="top"]')) { st.top = +e.target.value; st.page = 1; render(); }
    });
    var qt = null;
    el.addEventListener("input", function (e) {
      if (!e.target.matches('[data-pt="q"]')) return;
      clearTimeout(qt); qt = setTimeout(function () { st.q = e.target.value.trim().toLowerCase(); st.page = 1; render(); }, 250);
    });
    el.addEventListener("keydown", function (e) {
      if (e.key === "Enter" && e.target.matches('[data-pt="q"]')) { e.preventDefault(); clearTimeout(qt); st.q = e.target.value.trim().toLowerCase(); st.page = 1; render(); }
    });
    render();
    return { render: render, state: st };
  }

  /* A row of filters. fields: any of from, to, user, challenge, ip, kind. Calls onChange(querystring, values). */
  function filterBar(el, fields, onChange, extra) {
    var labels = { from: "From", to: "To", user: "User", challenge: "Challenge", ip: "IP address", kind: "What", country: "Country",
      institution: "Institution", status: "Status", type: "Result", q: "Text", category: "Category", seen_from: "Seen since" };
    extra = extra || {};
    el.innerHTML = '<div class="atlasFilters">' + fields.map(function (f) {
      if (f === "from" || f === "to" || f === "seen_from") return '<label><span>' + (extra.labels && extra.labels[f] || labels[f]) + '</span><input type="date" class="form-control form-control-sm" data-f="' + f + '"></label>';
      if (extra.options && extra.options[f]) return '<label><span>' + (extra.labels && extra.labels[f] || labels[f]) + '</span><select class="form-control form-control-sm" data-f="' + f + '"><option value="">All</option>' +
        extra.options[f].map(function (o) { return '<option value="' + esc(o[0]) + '">' + esc(o[1]) + "</option>"; }).join("") + "</select></label>";
      if (f === "kind") return '<label><span>' + labels[f] + '</span><select class="form-control form-control-sm" data-f="kind"><option value="">Everything</option>' +
        (extra && extra.kinds || []).map(function (k) { return '<option value="' + k[0] + '">' + esc(k[1]) + "</option>"; }).join("") + "</select></label>";
      var ph = { user: "name or email", challenge: "name", ip: "e.g. 102.89.", institution: "name", q: "what was typed", category: "name" }[f] || "";
      return '<label><span>' + labels[f] + '</span><input class="form-control form-control-sm" data-f="' + f + '" placeholder="' + ph + '"></label>';
    }).join("") + goButton("data-f-go") + '<button type="button" class="btn btn-sm btn-outline-secondary" data-f-clear>Clear</button>' +
      '<small class="text-muted atlasFHint">Updates as you type. Enter or Search runs it at once.</small></div>';
    var timer = null;
    function fire() {
      var v = {}, qs = [];
      el.querySelectorAll("[data-f]").forEach(function (i) { v[i.getAttribute("data-f")] = i.value.trim(); if (i.value.trim()) qs.push(i.getAttribute("data-f") + "=" + encodeURIComponent(i.value.trim())); });
      onChange(qs.join("&"), v);
    }
    el.addEventListener("input", function (e) { if (e.target.matches("input:not([type=date])")) { clearTimeout(timer); timer = setTimeout(fire, 300); } });
    el.addEventListener("change", function (e) { if (e.target.matches("[type=date], select")) fire(); });
    el.querySelector("[data-f-clear]").onclick = function () { el.querySelectorAll("[data-f]").forEach(function (i) { i.value = ""; }); fire(); };
    el.querySelector("[data-f-go]").onclick = function () { clearTimeout(timer); fire(); };
    onEnter(el, function () { clearTimeout(timer); fire(); });
  }
  function inRange(iso, v) {           // v.from / v.to are YYYY-MM-DD (UTC days, both included)
    if (!v.from && !v.to) return true;
    var d = (iso || "").slice(0, 10);
    if (!d) return false;
    return (!v.from || d >= v.from) && (!v.to || d <= v.to);
  }
  /* Every other table in the admin pages gets a filter bar: text, a list for each column with few values, and
     From / To dates when a column holds dates. It filters the rows shown; paginated pages say so. */
  function tableTools(root, force) {
    (root || document).querySelectorAll("table").forEach(function (t) {
      if (t.dataset.atlasTools) return;
      if (!force && (t.classList.contains("atlasTable") || t.closest(".atlasPane:not([data-pane=overview]), .atlasOwn, .modal, #lab-settings, .atlasServerFilter"))) return;
      if (!force && /^\/plugins\/atlas\/admin/.test(path)) return;           // the ATLAS page has its own filters
      var body = t.tBodies[0]; if (!body) return;
      var rows = [].slice.call(body.rows).filter(function (r) { return r.cells.length > 1; });
      if (rows.length < 2) return;
      t.dataset.atlasTools = "1";
      var heads = [].slice.call((t.tHead && t.tHead.rows[0] || rows[0]).cells).map(function (c) { return c.innerText.trim(); });
      var cols = [], dateCol = -1;
      heads.forEach(function (h, i) {
        if (!h) return;
        var vals = rows.map(function (r) { return r.cells[i] ? r.cells[i].innerText.trim() : ""; });
        var hasTime = rows.some(function (r) { return r.cells[i] && r.cells[i].querySelector("[data-time]"); });
        if (hasTime || /date|time|created|submitted|joined|seen|^when$|last run|next run|registered/i.test(h)) { if (dateCol < 0) dateCol = i; return; }
        var uniq = vals.filter(function (v, k) { return v && vals.indexOf(v) === k; });
        if (uniq.length >= 2 && uniq.length <= 15 && uniq.length < rows.length) cols.push({ i: i, name: h, values: uniq.sort() });
      });
      function rowDate(r) {
        var c = r.cells[dateCol]; if (!c) return "";
        var el = c.querySelector("[data-time]");
        var d = new Date(el ? el.getAttribute("data-time") : c.innerText.trim());
        return isNaN(d) ? "" : d.toISOString().slice(0, 10);
      }
      var bar = document.createElement("div");
      bar.className = "atlasFilters atlasTableTools";
      bar.innerHTML = '<label><span>Filter rows</span><input class="form-control form-control-sm" data-tt="q" placeholder="any text"></label>' +
        cols.map(function (c) { return '<label><span>' + esc(c.name) + '</span><select class="form-control form-control-sm" data-tt="c' + c.i + '"><option value="">All</option>' +
          c.values.map(function (v) { return '<option>' + esc(v) + "</option>"; }).join("") + "</select></label>"; }).join("") +
        (dateCol >= 0 ? '<label><span>' + esc(heads[dateCol]) + ' from</span><input type="date" class="form-control form-control-sm" data-tt="from"></label>' +
          '<label><span>to</span><input type="date" class="form-control form-control-sm" data-tt="to"></label>' : "") +
        goButton('data-tt="go"') + '<button type="button" class="btn btn-sm btn-outline-secondary" data-tt="clear">Clear</button><small class="text-muted atlasTtCount"></small>' +
        (!force && document.querySelector(".pagination") ? '<small class="text-muted">Filters the rows on this page.</small>' : "");
      var anchor = t.closest(".table-responsive") || t;
      anchor.parentNode.insertBefore(bar, anchor);
      function apply() {
        var q = bar.querySelector('[data-tt="q"]').value.trim().toLowerCase();
        var from = (bar.querySelector('[data-tt="from"]') || {}).value, to = (bar.querySelector('[data-tt="to"]') || {}).value, shown = 0;
        rows.forEach(function (r) {
          var ok = !q || r.innerText.toLowerCase().indexOf(q) >= 0;
          cols.forEach(function (c) { var v = bar.querySelector('[data-tt="c' + c.i + '"]').value; if (ok && v && (r.cells[c.i] ? r.cells[c.i].innerText.trim() : "") !== v) ok = false; });
          if (ok && (from || to)) { var d = rowDate(r); ok = !!d && (!from || d >= from) && (!to || d <= to); }
          r.style.display = ok ? "" : "none"; if (ok) shown++;
        });
        bar.querySelector(".atlasTtCount").textContent = shown + " of " + rows.length + " rows";
      }
      bar.addEventListener("input", apply); bar.addEventListener("change", apply);
      bar.querySelector('[data-tt="clear"]').onclick = function () { bar.querySelectorAll("[data-tt]").forEach(function (i) { if (i.tagName !== "BUTTON") i.value = ""; }); apply(); };
      bar.querySelector('[data-tt="go"]').onclick = apply; onEnter(bar, apply);
      apply();
    });
  }

  /* Lists that are not tables (Admin > Notifications): text and From / To date filters. */
  function listTools(list, itemSel) {
    if (!list || list.dataset.atlasTools) return;
    var items = [].slice.call(list.querySelectorAll(itemSel));
    if (items.length < 2) return;
    list.dataset.atlasTools = "1";
    var bar = document.createElement("div");
    bar.className = "atlasFilters atlasTableTools";
    bar.innerHTML = '<label><span>Filter</span><input class="form-control form-control-sm" data-lt="q" placeholder="title or text"></label>' +
      '<label><span>From</span><input type="date" class="form-control form-control-sm" data-lt="from"></label>' +
      '<label><span>To</span><input type="date" class="form-control form-control-sm" data-lt="to"></label>' +
      goButton('data-lt="go"') + '<button type="button" class="btn btn-sm btn-outline-secondary" data-lt="clear">Clear</button><small class="text-muted atlasTtCount"></small>';
    list.parentNode.insertBefore(bar, list);
    function apply() {
      var q = bar.querySelector('[data-lt="q"]').value.trim().toLowerCase(), from = bar.querySelector('[data-lt="from"]').value, to = bar.querySelector('[data-lt="to"]').value, n = 0;
      items.forEach(function (it) {
        var t = it.querySelector("[data-time]"), d = t ? new Date(t.getAttribute("data-time")).toISOString().slice(0, 10) : "";
        var ok = (!q || it.innerText.toLowerCase().indexOf(q) >= 0) && (!from || (d && d >= from)) && (!to || (d && d <= to));
        it.style.display = ok ? "" : "none"; if (ok) n++;
      });
      bar.querySelector(".atlasTtCount").textContent = n + " of " + items.length;
    }
    bar.addEventListener("input", apply); bar.addEventListener("change", apply);
    bar.querySelector('[data-lt="clear"]').onclick = function () { bar.querySelectorAll("input").forEach(function (i) { i.value = ""; }); apply(); };
    bar.querySelector('[data-lt="go"]').onclick = apply; onEnter(bar, apply);
    apply();
  }

  /* Filters across all pages for the platform's long lists (Final flags, Users): results replace the list. */
  function serverFiltered(opts) {
    var holder = document.createElement("div");
    holder.className = "container-fluid atlasServerFilter";
    holder.innerHTML = '<div class="d-flex align-items-center flex-wrap" style="gap:.5rem"><strong>' + esc(opts.title) + '</strong>' +
      '<small class="text-muted">' + esc(opts.note) + '</small></div><div class="atlasSfBar"></div><div class="atlasSfResults"></div>';
    opts.mount.parentNode.insertBefore(holder, opts.mount);
    var state = { qs: "", page: 1 };
    function load() {
      var res = holder.querySelector(".atlasSfResults");
      var active = !!state.qs;
      opts.hide.forEach(function (el) { if (el) el.style.display = active ? "none" : ""; });
      if (!active) { res.innerHTML = ""; return; }
      res.innerHTML = '<p class="text-muted">Searching...</p>';
      get(API + opts.endpoint + "?" + state.qs + "&page=" + state.page).then(function (d) {
        if (!d.success) { res.innerHTML = '<p class="text-danger">' + esc(d.error || "Could not search.") + "</p>"; return; }
        var nav = "";
        if (d.pages > 1) {
          nav = '<ul class="pagination pagination-sm mb-0">';
          for (var p = 1; p <= d.pages; p++) {
            if (p > 2 && p < d.pages - 1 && Math.abs(p - d.page) > 2) { if (p === 3 || p === d.pages - 2) nav += '<li class="page-item disabled"><span class="page-link">...</span></li>'; continue; }
            nav += '<li class="page-item' + (p === d.page ? " active" : "") + '"><a class="page-link" href="#" data-sfp="' + p + '">' + p + "</a></li>";
          }
          nav += "</ul>";
        }
        res.innerHTML = '<div class="d-flex align-items-center flex-wrap mb-2" style="gap:.6rem"><strong>' + d.total + (d.total === 1 ? " match" : " matches") + "</strong>" +
          '<a class="btn btn-sm btn-outline-secondary" href="' + API + opts.endpoint + ".csv?" + state.qs + '">Download CSV</a>' + nav +
          '<small class="text-muted">Clear the filters to go back to the full list.</small></div>' + table(opts.headers, d.rows.map(opts.row), "Nothing matches these filters.");
      });
    }
    filterBar(holder.querySelector(".atlasSfBar"), opts.fields, function (qs) { state.qs = qs; state.page = 1; load(); }, opts.extra);
    holder.addEventListener("click", function (e) { var a = e.target.closest("[data-sfp]"); if (!a) return; e.preventDefault(); state.page = +a.getAttribute("data-sfp"); load(); });
  }

  function lookupLink(kind, value, label) {
    return '<a href="#lookup" class="atlasLookup" data-' + kind + '="' + esc(value) + '" title="Open in User lookup">' + (label || esc(value)) + "</a>";
  }
  function loc(r) {
    if (r.private) return '<span class="text-muted">private network</span>';
    return r.country ? flag(r.country) + esc((r.city ? r.city + ", " : "") + (r.country_name || r.country)) : '<span class="text-muted">unknown</span>';
  }

  /* Turn the current page content into tab 1 and add more tabs. tabs: [{id, label, load(pane)}] */
  function makeTabs(firstLabel, tabs, opts) {
    opts = opts || {};
    var jumbo = document.querySelector(".jumbotron");
    if (!jumbo) return;
    var parent = jumbo.parentNode, rest = [], n = jumbo.nextSibling;
    while (n) { rest.push(n); n = n.nextSibling; }
    var bar = document.createElement("div");
    bar.className = "container-fluid atlasTabsBar";
    var ul = '<ul class="nav nav-tabs atlasTabs" role="tablist"><li class="nav-item"><a class="nav-link active" href="#overview" data-tab="overview">' + esc(firstLabel) + "</a></li>" +
      tabs.map(function (t) { return '<li class="nav-item"><a class="nav-link" href="#' + t.id + '" data-tab="' + t.id + '">' + t.label + "</a></li>"; }).join("") + "</ul>";
    bar.innerHTML = ul + (opts.exportFor ? '<div class="atlasExportBar"><span class="text-muted small">Export this tab:</span> ' +
      '<button type="button" class="btn btn-sm btn-outline-primary" data-export="pdf">PDF</button> ' +
      '<button type="button" class="btn btn-sm btn-outline-primary" data-export="csv">CSV</button> ' +
      '<button type="button" class="btn btn-sm btn-outline-secondary" data-export="print" title="Print the tab as you see it, charts included, or save it as PDF">Print</button></div>' : "");
    var first = document.createElement("div"); first.className = "atlasPane"; first.setAttribute("data-pane", "overview");
    rest.forEach(function (node) {
      if (node.nodeType === 1 && (node.tagName === "SCRIPT" || node.tagName === "STYLE")) return;
      first.appendChild(node);
    });
    parent.insertBefore(bar, jumbo.nextSibling);
    parent.insertBefore(first, bar.nextSibling);
    if (opts.firstLoad) {          // our own first tab; the platform's page goes into a closed box at the bottom
      var orig = document.createElement("details"); orig.className = "atlasOriginal container-fluid";
      orig.innerHTML = "<summary>The platform's original statistics page</summary>";
      while (first.firstChild) orig.appendChild(first.firstChild);
      var own = document.createElement("div"); own.className = "container-fluid atlasOwn";
      first.appendChild(own); first.appendChild(orig);
      orig.addEventListener("toggle", function () { setTimeout(function () { window.dispatchEvent(new Event("resize")); }, 50); });
      opts.firstLoad(own);
    }
    var panes = { overview: first }, loaded = {};
    var after = first;
    tabs.forEach(function (t) {
      var p = document.createElement("div"); p.className = "atlasPane container-fluid"; p.setAttribute("data-pane", t.id);
      p.style.display = "none"; p.innerHTML = '<p class="text-muted p-3">Loading...</p>';
      parent.insertBefore(p, after.nextSibling); after = p; panes[t.id] = p;
    });
    function open(id) {
      if (!panes[id]) id = "overview";
      current = id;
      Object.keys(panes).forEach(function (k) { panes[k].style.display = k === id ? "" : "none"; });
      bar.querySelectorAll(".nav-link").forEach(function (a) { a.classList.toggle("active", a.getAttribute("data-tab") === id); });
      var t = tabs.filter(function (x) { return x.id === id; })[0];
      if (t && !loaded[id]) { loaded[id] = true; t.load(panes[id]); }
      if (id === "overview") window.dispatchEvent(new Event("resize"));   // CTF's own charts
    }
    var current = "overview";
    bar.addEventListener("click", function (e) {
      var x = e.target.closest("[data-export]");
      if (x) {
        var kind = x.getAttribute("data-export");
        if (kind === "print") { document.body.classList.add("atlasPrinting"); window.print(); setTimeout(function () { document.body.classList.remove("atlasPrinting"); }, 500); return; }
        var secs = opts.exportFor[current];
        if (!secs) { alert("This tab has no export. Use Print, or the CSV button on each table."); return; }
        var fb = (panes[current] || document).querySelector(".atlasFilters"), extraQs = "";
        if (fb) fb.querySelectorAll('[data-f="from"],[data-f="to"]').forEach(function (i) { if (i.value) extraQs += "&" + i.getAttribute("data-f") + "=" + i.value; });
        location.href = API + "reports/download?format=" + kind + extraQs + "&period=all&name=" + encodeURIComponent((tabs.filter(function (t) { return t.id === current; })[0] || { label: firstLabel }).label.replace(/&amp;/g, "and").replace(/<[^>]+>/g, "")) + "&sections=" + secs.join(",");
        return;
      }
      var a = e.target.closest("[data-tab]"); if (!a) return;
      e.preventDefault(); var id = a.getAttribute("data-tab");
      if (history.replaceState) history.replaceState(null, "", id === "overview" ? location.pathname + location.search : "#" + id);
      open(id);
    });
    open((location.hash || "").slice(1).split("?")[0] || "overview");
    var ctl = { open: open, reload: function (id) { loaded[id] = false; }, pane: function (id) { return panes[id]; } };
    document.addEventListener("click", function (e) {
      var l = e.target.closest(".atlasToCompare"); if (!l || !panes.compare) return;
      e.preventDefault(); if (history.replaceState) history.replaceState(null, "", "#compare"); open("compare"); window.scrollTo(0, 0);
    });
    window.atlasTabs = ctl;
    return ctl;
  }

  /* ------------------------------------------------------------------ Submissions */
  function submissionsPage() {
    var m = path.match(/^\/admin\/submissions(?:\/(correct|incorrect))?$/);
    if (!m) return;
    var type = m[1] || "";
    var flagsPane = null;
    makeTabs("Final flags", [{ id: "questions", label: 'Question answers <span class="badge badge-pill badge-secondary" id="atlasQCount"></span>', load: function (pane) {
      var state = { type: type, q: "", page: 1 };
      pane.innerHTML =
        '<div class="row mb-2"><div class="col-md-12 d-flex flex-wrap align-items-center" style="gap:.5rem">' +
        '<div class="btn-group" role="group" id="atlasQType">' +
        ['', 'correct', 'incorrect'].map(function (t) { return '<button type="button" class="btn btn-sm btn-outline-primary" data-type="' + t + '">' + (t ? t.charAt(0).toUpperCase() + t.slice(1) : "All") + ' <span class="badge badge-light" data-count="' + (t || "all") + '"></span></button>'; }).join("") +
        '</div><input class="form-control form-control-sm" id="atlasQSearch" placeholder="Search user, challenge, question, answer or IP" style="max-width:380px">' + goButton('id="atlasQGo"') +
        '<a class="btn btn-sm btn-outline-secondary ml-auto" id="atlasQCsv" href="#">Download CSV</a></div></div>' +
        '<div id="atlasQFilters"></div>' +
        '<p class="small text-muted">Answers to questions inside ATLAS challenges. Final flags are in the first tab. Points are shown for the answer that earned them.</p>' +
        '<div id="atlasQTable"></div><nav id="atlasQPages" class="mt-2"></nav>';
      state.filters = "";
      filterBar(pane.querySelector("#atlasQFilters"), ["from", "to", "user", "challenge", "ip"], function (qs) { state.filters = qs; state.page = 1; load(); });
      var timer = null;
      pane.querySelector("#atlasQSearch").addEventListener("input", function (e) {
        clearTimeout(timer); timer = setTimeout(function () { state.q = e.target.value; state.page = 1; load(); }, 300);
      });
      function qNow() { clearTimeout(timer); state.q = pane.querySelector("#atlasQSearch").value; state.page = 1; load(); }
      pane.querySelector("#atlasQGo").onclick = qNow;
      pane.querySelector("#atlasQSearch").addEventListener("keydown", function (e) { if (e.key === "Enter") { e.preventDefault(); qNow(); } });
      pane.querySelector("#atlasQType").addEventListener("click", function (e) {
        var b = e.target.closest("[data-type]"); if (!b) return; state.type = b.getAttribute("data-type"); state.page = 1; load();
      });
      pane.querySelector("#atlasQPages").addEventListener("click", function (e) {
        var b = e.target.closest("[data-page]"); if (!b) return; e.preventDefault(); state.page = +b.getAttribute("data-page"); load();
      });
      function load() {
        var qs = "type=" + encodeURIComponent(state.type) + "&q=" + encodeURIComponent(state.q) + (state.filters ? "&" + state.filters : "");
        pane.querySelector("#atlasQCsv").href = API + "question-submissions.csv?" + qs;
        pane.querySelectorAll("#atlasQType [data-type]").forEach(function (b) { b.classList.toggle("active", b.getAttribute("data-type") === state.type); });
        get(API + "question-submissions?" + qs + "&page=" + state.page).then(function (d) {
          if (!d.success) { pane.querySelector("#atlasQTable").innerHTML = '<p class="text-danger">' + esc(d.error || "Could not load.") + "</p>"; return; }
          Object.keys(d.counts).forEach(function (k) { var el = pane.querySelector('[data-count="' + k + '"]'); if (el) el.textContent = d.counts[k]; });
          var teams = d.rows.some(function (r) { return r.team; });
          pane.querySelector("#atlasQTable").innerHTML = table(
            ["#ID", "Date"].concat(teams ? ["User", "Team"] : ["User"]).concat(["Challenge", "Question", "Answer given", "Result", "#Points", "IP"]),
            d.rows.map(function (r) {
              return ["" + r.id, '<span title="' + esc(r.date) + ' UTC">' + esc(when(r.date)) + "</span>"]
                .concat(teams ? [userLink(r.user_id, r.user), esc(r.team || "-")] : [userLink(r.user_id, r.user)])
                .concat(['<a href="/admin/challenges/' + r.challenge_id + '">' + esc(r.challenge) + "</a>",
                  "<strong>Q" + esc(r.number || "?") + "</strong> " + esc((r.prompt || "").slice(0, 90)),
                  "<code>" + esc(r.provided || "") + "</code>",
                  r.correct ? '<span class="badge badge-success">correct</span>' : '<span class="badge badge-danger">incorrect</span>',
                  r.points ? "+" + r.points : "0", esc(r.ip || "-")]);
            }), "No question answers match.");
          var nav = "";
          if (d.pages > 1) {
            nav = '<ul class="pagination pagination-sm">';
            for (var p = 1; p <= d.pages; p++) {
              if (p > 2 && p < d.pages - 1 && Math.abs(p - d.page) > 2) { if (p === 3 || p === d.pages - 2) nav += '<li class="page-item disabled"><span class="page-link">...</span></li>'; continue; }
              nav += '<li class="page-item' + (p === d.page ? " active" : "") + '"><a class="page-link" href="#" data-page="' + p + '">' + p + "</a></li>";
            }
            nav += "</ul>";
          }
          pane.querySelector("#atlasQPages").innerHTML = nav + '<small class="text-muted">' + d.total + " answers</small>";
        });
      }
      load();
    } }]);
    flagsPane = document.querySelector('.atlasPane[data-pane="overview"]');
    if (flagsPane) {
      var firstRow = flagsPane.querySelector(".row");
      serverFiltered({ mount: flagsPane.firstElementChild, title: "Search all final-flag submissions",
        note: "dates, user, challenge, IP, result and what was typed, across every page",
        endpoint: "flag-submissions", fields: ["from", "to", "user", "challenge", "category", "ip", "type", "q"],
        extra: { options: { type: [["correct", "Correct"], ["incorrect", "Incorrect"]] } },
        hide: [].slice.call(flagsPane.children).filter(function (el) { return !el.classList.contains("atlasServerFilter"); }),
        headers: ["#ID", "Date", "User", "Team", "Challenge", "Category", "Result", "Submitted", "IP"],
        row: function (r) {
          return ["" + r.id, esc(when(r.date)), userLink(r.user_id, r.user), esc(r.team || "-"), '<a href="/admin/challenges/' + r.challenge_id + '">' + esc(r.challenge || "") + "</a>",
            esc(r.category || ""), r.type === "correct" ? '<span class="badge badge-success">correct</span>' : '<span class="badge badge-danger">' + esc(r.type) + "</span>",
            "<code>" + esc(r.provided) + "</code>", esc(r.ip || "-")];
        } });
      if (type) { var sel = flagsPane.querySelector('[data-f="type"]'); if (sel) sel.value = type; }
    }
    get(API + "question-submissions?type=" + type + "&page=1").then(function (d) {
      var el = document.getElementById("atlasQCount"); if (el && d.success) el.textContent = d.total;
    });
  }

  /* ------------------------------------------------------------------ Statistics */
  function statisticsPage() {
    if (path !== "/admin/statistics") return;
    var geoCache = {};
    function geoData(qs) { qs = qs || ""; return geoCache[qs] || (geoCache[qs] = get(API + "stats/geo" + (qs ? "?" + qs : ""))); }

    function players(pane, qs) {
      if (!pane.querySelector(".atlasUsTop")) {
        pane.innerHTML = '<div class="atlasUsTop"><p class="text-muted">Loading...</p></div><div class="atlasUsFilters"></div><div class="atlasUsList"></div>';
      }
      get(API + "stats/players" + (qs ? "?" + qs : "")).then(function (d) {
        var t = d.totals, top = pane.querySelector(".atlasUsTop");
        var first = !top.dataset.done;
        top.dataset.done = "1";
        top.innerHTML = (d.filtered ? '<p class="small atlasRangeNote">Numbers and charts below count the <strong>' + t.players + " of " + t.all_players +
            "</strong> users matching the filters" + (d.window && (qs || "").match(/(^|&)(from|to)=/) ? ", registered " + esc(span(d.window)) : "") + ".</p>" : "") +
          kpis([
            ["Users", t.players, t.teams !== null ? t.teams + " teams" : ""], ["Active today", t.active_24h, "last 24 hours"],
            ["Active this week", t.active_7d, t.active_30d + " in 30 days"], ["Solved a challenge", t.with_solves, t.with_answers + " answered questions"],
            ["Never played", t.never_played, "no flag or answer"], ["Verified email", t.verified, ""],
            ["Banned / hidden", t.banned + " / " + t.hidden, t.admins + " admins (not counted)"]]) +
            section("Registrations per day", columns(d.registrations.map(function (r) { return r.n; }), d.registrations.map(function (r) { return r.day; }), "Registrations"),
              (d.filtered && (qs || "").match(/(^|&)(from|to)=/) ? span(d.window) : "last 60 days") + ", UTC") +
            '<div class="row"><div class="col-lg-6">' +
            section("Users by country (profile)", bars(d.countries.slice(0, 20), function (r) { return flag(r.code) + esc(r.name); }, function (r) { return r.n; }), "from the Country field") +
            '</div><div class="col-lg-6">' +
            section("Users by institution", bars(d.institutions.slice(0, 20), function (r) { return esc(r.name); }, function (r) { return r.n; }), "from the Affiliation field") +
            "</div></div>";
        if (first) {
          filterBar(pane.querySelector(".atlasUsFilters"), ["from", "to", "user", "country", "institution", "status"], function (q) { players(pane, q); }, {
            labels: { from: "Registered from", to: "Registered to" },
            options: { country: d.countries.map(function (c) { return [c.code, c.name]; }),
              status: [["active", "Active (not banned or hidden)"], ["verified", "Email verified"], ["unverified", "Email not verified"], ["banned", "Banned"], ["hidden", "Hidden"]] } });
        }
        pane.querySelector(".atlasUsList").innerHTML =
          section((d.filtered ? "Users matching the filters" : "Newest users") + " (" + d.recent.length + (d.recent.length === 500 ? "+" : "") + ")",
            table(["User", "Email", "Country", "Institution", "Registered", "Last seen", "Status"], d.recent.map(function (u) {
              return [lookupLink("uid", u.id, esc(u.name)), esc(u.email || ""), flag(u.country) + esc(u.country || "-"), esc(u.institution || "-"),
                esc(when(u.created)), '<span title="' + esc(when(u.last_seen)) + '">' + esc(ago(u.last_seen)) + "</span>",
                (u.banned ? '<span class="badge badge-danger">banned</span> ' : "") + (u.hidden ? '<span class="badge badge-secondary">hidden</span> ' : "") +
                (u.verified ? '<span class="badge badge-success">verified</span>' : "") + (u.solved ? ' <span class="badge badge-light">solved</span>' : "")];
            }), "No users match these filters."));
      });
    }

    function geography(outer, qs) {
      if (!outer.querySelector(".atlasGeoFilters")) {
        outer.innerHTML = '<div class="atlasGeoFilters"></div><div class="atlasGeoBody"><p class="text-muted">Loading...</p></div>';
        filterBar(outer.querySelector(".atlasGeoFilters"), ["from", "to"], function (q) { geography(outer, q); },
          { labels: { from: "Active from", to: "Active to" } });
      }
      var pane = outer.querySelector(".atlasGeoBody");
      Promise.all([geoData(qs), fetch("/plugins/atlas/assets/world.json").then(function (r) { return r.json(); })]).then(function (res) {
        var d = res[0], world = res[1];
        pane.innerHTML =
          (qs ? '<p class="small atlasRangeNote">Map, countries and cities count only activity (logins, visits, pages) between the dates chosen.</p>' : "") +
          '<p class="small text-muted">Where users connect from, worked out from their IP addresses (city database bundled with CTF), next to the country on their profile. ' +
          "Addresses on private networks (VPN, LAN) cannot be located" + (d.unknown_ips ? ": " + d.unknown_ips + " address(es) here" : "") + ".</p>" +
          section("Map", '<div class="d-flex flex-wrap align-items-center mb-2" style="gap:.75rem">' +
            '<div class="btn-group btn-group-sm" id="atlasMapMode"><button class="btn btn-outline-primary active" data-mode="ip_players">Users by IP location</button>' +
            '<button class="btn btn-outline-primary" data-mode="profile_players">Users by profile country</button>' +
            '<button class="btn btn-outline-primary" data-mode="logins">Logins</button></div>' +
            '<label class="mb-0 small"><input type="checkbox" id="atlasMapCities" checked> Show cities</label>' +
            '<span class="small text-muted ml-auto" id="atlasMapHover">Point at a country or city.</span></div>' +
            '<div class="atlasMap" id="atlasMapBox"></div><div class="atlasMapLegend" id="atlasMapLegend"></div>') +
          '<div class="row"><div class="col-lg-7">' +
          section("Countries", '<div id="atlasGeoCountries"></div>', "click a column to sort") + '</div><div class="col-lg-5">' +
          section("Cities", '<div id="atlasGeoCities"></div>') + "</div></div>" +
          section("Profile country differs from where they connect", '<div id="atlasGeoMismatch"></div>', "can mean travel, a VPN, or a wrong profile");
        sortable(pane.querySelector("#atlasGeoCountries"), [
          { key: "name", label: "Country", html: function (c) { return flag(c.code) + esc(c.name || c.code); } },
          { key: "ip_players", label: "Users (by IP)", num: true }, { key: "profile_players", label: "Users (profile)", num: true },
          { key: "ips", label: "IP addresses", num: true }, { key: "logins", label: "Logins", num: true },
          { key: "failed", label: "Failed logins", num: true, html: function (c) { return c.failed ? '<span class="text-danger">' + c.failed + "</span>" : "0"; } }
        ], d.countries, { key: "ip_players", dir: -1 });
        sortable(pane.querySelector("#atlasGeoCities"), [
          { key: "city", label: "City", html: function (c) { return flag(c.country) + esc(c.city) + ' <small class="text-muted">' + esc(c.country_name || "") + "</small>"; } },
          { key: "players", label: "Users", num: true }, { key: "ips", label: "IPs", num: true }
        ], d.cities, { key: "players", dir: -1 });
        sortable(pane.querySelector("#atlasGeoMismatch"), [
          { key: "name", label: "User", html: function (m) { return lookupLink("uid", m.id, esc(m.name)); } },
          { key: "profile", label: "Profile says", html: function (m) { return flag(m.profile) + esc(m.profile_name || m.profile); } },
          { key: "seen", label: "Seen from", sort: function (m) { return m.seen.join(","); }, html: function (m) { return m.seen.map(function (c) { return flag(c) + esc(c); }).join(", "); } }
        ], d.mismatch, { empty: "Every located user connects from the country on their profile." });
        var mode = "ip_players", byCode = {}; d.countries.forEach(function (c) { byCode[c.code] = c; });
        function draw() {
          var max = 0; d.countries.forEach(function (c) { max = Math.max(max, c[mode] || 0); });
          var ramp = ["#f1ece9", "#ffd2bd", "#fda57c", "#ec672c", "#b8460f", "#001253"];
          function color(v) { if (!v) return ramp[0]; var r = v / (max || 1); return ramp[r > .8 ? 5 : r > .6 ? 4 : r > .4 ? 3 : r > .2 ? 2 : 1]; }
          var svg = '<svg viewBox="' + world.viewBox + '" width="100%" role="img" aria-label="World map">';
          Object.keys(world.countries).forEach(function (code) {
            var c = byCode[code], v = c ? (c[mode] || 0) : 0, w = world.countries[code];
            svg += '<path d="' + w.d + '" fill="' + color(v) + '" stroke="#fff" stroke-width=".15" data-code="' + code + '"><title>' +
              esc(w.n) + ": " + v + " " + (mode === "logins" ? "logins" : "users") + "</title></path>";
          });
          if (pane.querySelector("#atlasMapCities").checked) {
            var cmax = d.cities.reduce(function (m, c) { return Math.max(m, c.players || c.ips); }, 1);
            d.cities.forEach(function (c) {
              if (c.lat === null || c.lon === null) return;
              var r = 0.6 + 2.2 * Math.sqrt((c.players || c.ips) / cmax);
              svg += '<circle cx="' + (c.lon + 180) + '" cy="' + (84 - c.lat) + '" r="' + r.toFixed(2) + '" fill="#001253" fill-opacity=".75" stroke="#fff" stroke-width=".2"><title>' +
                esc(c.city + ", " + (c.country_name || c.country)) + ": " + c.players + " users, " + c.ips + " IPs</title></circle>";
            });
          }
          svg += "</svg>";
          pane.querySelector("#atlasMapBox").innerHTML = svg;
          pane.querySelector("#atlasMapLegend").innerHTML = "<span>0</span>" + ramp.map(function (c) { return '<i style="background:' + c + '"></i>'; }).join("") + "<span>" + max + "</span>";
        }
        pane.querySelector("#atlasMapMode").addEventListener("click", function (e) {
          var b = e.target.closest("[data-mode]"); if (!b) return; mode = b.getAttribute("data-mode");
          pane.querySelectorAll("#atlasMapMode .btn").forEach(function (x) { x.classList.toggle("active", x === b); }); draw();
        });
        pane.querySelector("#atlasMapCities").addEventListener("change", draw);
        pane.querySelector("#atlasMapBox").addEventListener("mousemove", function (e) {
          var t = e.target.querySelector && e.target.querySelector("title");
          pane.querySelector("#atlasMapHover").textContent = t ? t.textContent : "Point at a country or city.";
        });
        draw();
      });
    }

    /* Overview: our own charts, roomy and readable (the platform's page is kept, closed, at the bottom). */
    function overviewTab(own, qs) {
      if (!own.querySelector(".atlasOvFilters")) {
        own.innerHTML = '<div class="atlasOvFilters"></div><div class="atlasOvBody"><p class="text-muted p-3">Loading...</p></div>';
        var ovHost = own;      // the tab itself: "own" is pointed at the results box below
        filterBar(own.querySelector(".atlasOvFilters"), ["from", "to"], function (q) { overviewTab(ovHost, q); },
          { labels: { from: "Solves from", to: "Solves to" } });
      }
      var outerOwn = own;
      own = outerOwn.querySelector(".atlasOvBody");
      get(API + "stats/overview" + (qs ? "?" + qs : "")).then(function (d) {
        var t = d.totals;
        function hbars(rows, label, value, fmt, color) {
          var max = rows.reduce(function (m, r) { return Math.max(m, value(r)); }, 0) || 1;
          if (!rows.length) return '<p class="text-muted">Nothing yet.</p>';
          return '<div class="atlasHBars">' + rows.map(function (r) {
            var v = value(r);
            return '<div class="atlasHBar"><div class="atlasHBarLabel" title="' + esc(label(r, true)) + '">' + label(r) + '</div>' +
              '<div class="atlasHBarTrack"><span style="width:' + Math.max(v ? 1.5 : 0, 100 * v / max) + "%;" + (color ? "background:" + color : "") + '"></span></div>' +
              '<div class="atlasHBarValue">' + (fmt ? fmt(v, r) : v) + "</div></div>";
          }).join("") + "</div>";
        }
        var chals = d.challenges.filter(function (c) { return c.state === "visible"; });
        var attempts = chals.slice().sort(function (a, b) { return (b.solves + b.wrong) - (a.solves + a.wrong); }).slice(0, 15);
        var catMax = d.categories.reduce(function (m, c) { return Math.max(m, c.points); }, 1);
        var binMax = d.score_bins.reduce(function (m, b) { return Math.max(m, b.n); }, 1);
        var ranged = !!d.window, rn = ranged ? span(d.window) : "";
        own.innerHTML = (ranged ? '<p class="small atlasRangeNote">Flags, answers, hints, IP addresses, the score bands and the top 20 count <strong>' + esc(rn) +
            "</strong> only. Users, challenges and points available are for the whole event.</p>" : "") + kpis([
            ["Users", t.users, ranged ? t.active_users + " active in the range" : (t.teams !== null ? t.teams + " teams" : "")], ["IP addresses", t.ips, ranged ? "seen in the range" : ""],
            ["Challenges", t.challenges, t.hidden_challenges ? t.hidden_challenges + " hidden" : "all visible"],
            ["Points available", t.points, "flags + questions"], ["Users with points", t.scored, ""],
            ["Right flags", t.solves, t.wrong + " wrong"], ["Flag accuracy", t.accuracy === null ? "N/A" : t.accuracy + "%", ""],
            ["Questions answered", t.answers, t.wrong_answers + " wrong"], ["Hints unlocked", t.hints, ""]]) +
          '<div class="row"><div class="col-xl-6">' +
          section("Solves per challenge", hbars(chals, function (c, plain) { return plain ? c.name : esc(c.name) + ' <small class="text-muted">' + esc(c.category) + "</small>"; },
            function (c) { return c.solves; }), "final flags, users only" + (ranged ? ", " + rn : "")) +
          '</div><div class="col-xl-6">' +
          section("Solve rate per challenge", hbars(chals.slice().sort(function (a, b) { return b.solve_pct - a.solve_pct; }),
            function (c, plain) { return plain ? c.name : esc(c.name); }, function (c) { return c.solve_pct; }, function (v) { return v + "%"; }, "linear-gradient(90deg,#2e9e5b,#43c47a)"),
            "share of all users who solved it" + (ranged ? ", " + rn : "")) +
          "</div></div>" +
          '<div class="row"><div class="col-xl-6">' +
          section("Right and wrong flags", attempts.length ? '<div class="atlasHBars">' + attempts.map(function (c) {
            var all = c.solves + c.wrong || 1;
            return '<div class="atlasHBar"><div class="atlasHBarLabel" title="' + esc(c.name) + '">' + esc(c.name) + '</div><div class="atlasHBarTrack atlasSplit">' +
              '<span style="width:' + (100 * c.solves / all) + '%;background:#2e9e5b" title="' + c.solves + ' right"></span>' +
              '<span style="width:' + (100 * c.wrong / all) + '%;background:#e5484d" title="' + c.wrong + ' wrong"></span></div>' +
              '<div class="atlasHBarValue">' + c.solves + " / " + c.wrong + "</div></div>";
          }).join("") + "</div>" : '<p class="text-muted">Nothing yet.</p>', "right / wrong, the 15 most attempted" + (ranged ? ", " + rn : "")) +
          '</div><div class="col-xl-6">' +
          section("Categories", d.categories.length ? '<div class="atlasHBars">' + d.categories.map(function (c) {
            return '<div class="atlasHBar"><div class="atlasHBarLabel">' + esc(c.name) + '</div><div class="atlasHBarTrack"><span style="width:' + (100 * c.points / catMax) + '%"></span></div>' +
              '<div class="atlasHBarValue">' + c.points + " P</div></div>" +
              '<div class="atlasHBarSub">' + c.challenges + (c.challenges === 1 ? " challenge" : " challenges") + ", " + c.solves + " solves</div>";
          }).join("") + "</div>" : '<p class="text-muted">Nothing yet.</p>', "points available per category") +
          "</div></div>" +
          '<div class="row"><div class="col-xl-12">' +
          section("Score distribution", d.score_bins.length ? '<div class="atlasHist">' + d.score_bins.map(function (b) {
            return '<div class="atlasHistCol" title="' + b.n + " users with " + b.from + "-" + b.to + ' points"><b>' + (b.n || "") + '</b><span style="height:' + (100 * b.n / binMax) + '%"></span><small>' + b.from + "</small></div>";
          }).join("") + '</div><div class="small text-muted text-center">points (each bar starts at the number shown)</div>' : '<p class="text-muted">Nobody has points yet.</p>', ranged ? "users per band of points earned " + rn : "users per points band") +
          "</div></div>" +
          section("Ranking: every user", '<p class="small mb-2"><a href="#compare" class="atlasToCompare">Compare the best users side by side (radar, score lines, every measure) &rarr;</a></p><div id="atlasTop"></div>',
            (ranged ? "points earned " + rn + "; " : "") + "choose Top N, search, sort by any column, page through all users") ;
        var rk = d.ranking || d.top, topMax = rk.reduce(function (m, r) { return Math.max(m, r.points); }, 1);
        pagedTable(own.querySelector("#atlasTop"), [
          { key: "rank", label: "#", num: true },
          { key: "name", label: "User", html: function (r) { return lookupLink("uid", r.id, esc(r.name)); } },
          { key: "country_name", label: "Country", html: function (r) { return r.country ? flag(r.country) + esc(r.country_name || r.country) : "-"; } },
          { key: "institution", label: "Institution", html: function (r) { return esc(r.institution || "-"); } },
          { key: "points", label: "Points", num: true, html: function (r) { return '<span class="atlasMini"><span style="width:' + (100 * r.points / topMax) + '%"></span></span> ' + r.points; } },
          { key: "solved", label: "Challenges", num: true }, { key: "questions", label: "Questions", num: true },
          { key: "wrong", label: "Wrong flags", num: true },
          { key: "accuracy", label: "Accuracy", num: true, html: function (r) { return r.accuracy === null || r.accuracy === undefined ? "N/A" : r.accuracy + "%"; } },
          { key: "hints", label: "Hints", num: true },
          { key: "last_solve", label: "Last solve", html: function (r) { return r.last_solve ? '<span title="' + esc(when(r.last_solve)) + '">' + esc(ago(r.last_solve)) + "</span>" : "-"; }, csv: function (r) { return r.last_solve || ""; } },
          { key: "last_seen", label: "Last seen", html: function (r) { return r.last_seen ? '<span title="' + esc(when(r.last_seen)) + '">' + esc(ago(r.last_seen)) + "</span>" : "-"; }, csv: function (r) { return r.last_seen || ""; } }
        ], rk, { per: 25, top: [0, 10, 20, 50, 100, 250], topDefault: 0, topLabel: "Show",
          search: function (r, q) { return (r.name + " " + (r.country_name || "") + " " + (r.institution || "")).toLowerCase().indexOf(q) >= 0; },
          searchLabel: "Find a user, country or institution", csvName: "ranking" + (ranged ? "-" + d.window.from + "-to-" + d.window.to : ""),
          empty: ranged ? "Nobody earned points in this range." : "No users yet." });
      });
    }

    function ipTab(pane) {
      pane.innerHTML = '<div class="d-flex flex-wrap align-items-center mb-2" style="gap:.6rem">' +
        '<div class="btn-group btn-group-sm" id="atlasIpView"><button class="btn btn-outline-primary active" data-view="players">By user</button>' +
        '<button class="btn btn-outline-primary" data-view="ips">By address</button></div>' +
        '<input class="form-control form-control-sm" id="atlasIpQ" placeholder="Filter: user, IP, city or country" style="max-width:300px">' +
        '<select class="form-control form-control-sm" id="atlasIpCountry" style="max-width:220px"><option value="">All countries</option></select>' +
        '<label class="mb-0 small">Last seen from <input type="date" class="form-control form-control-sm d-inline-block" id="atlasIpFrom" style="width:auto"></label>' +
        '<label class="mb-0 small">to <input type="date" class="form-control form-control-sm d-inline-block" id="atlasIpTo" style="width:auto"></label>' +
        '<label class="mb-0 small"><input type="checkbox" id="atlasIpShared"> Shared addresses only</label>' +
        '<label class="mb-0 small"><input type="checkbox" id="atlasIpPrivate"> Hide private addresses</label>' +
        goButton('id="atlasIpGo"') +
        '<small class="text-muted ml-auto">Click a column to sort. Click a user or address to see everything they did.</small></div>' +
        '<div id="atlasIpKpis"></div><div id="atlasIpBody"><p class="text-muted">Loading...</p></div>';
      var data = null, view = "players";
      function draw() {
        if (!data) return;
        var q = pane.querySelector("#atlasIpQ").value.trim().toLowerCase(), ctry = pane.querySelector("#atlasIpCountry").value;
        var shared = pane.querySelector("#atlasIpShared").checked, hidePriv = pane.querySelector("#atlasIpPrivate").checked;
        var dr = { from: pane.querySelector("#atlasIpFrom").value, to: pane.querySelector("#atlasIpTo").value };
        var body = pane.querySelector("#atlasIpBody");
        if (view === "ips") {
          var rows = data.rows.filter(function (r) {
            if (shared && (r.accounts.length < 2 || r.private)) return false;
            if (!inRange(r.last, dr)) return false;
            if (hidePriv && r.private) return false;
            if (ctry && r.country !== ctry) return false;
            if (q && (r.ip + " " + (r.city || "") + " " + (r.country_name || "") + " " + r.accounts.map(function (a) { return a.name; }).join(" ")).toLowerCase().indexOf(q) < 0) return false;
            return true;
          }).map(function (r) { r.n_accounts = r.accounts.length; return r; });
          sortable(body, [
            { key: "ip", label: "IP address", html: function (r) { return lookupLink("q", r.ip, "<code>" + esc(r.ip) + "</code>") + (r.admin ? ' <span class="badge badge-info">admin</span>' : ""); } },
            { key: "country", label: "Location", html: loc, sort: function (r) { return (r.country_name || "~") + (r.city || ""); } },
            { key: "n_accounts", label: "Accounts", num: true, html: function (r) {
              return (r.accounts.length > 1 && !r.private ? '<span class="badge badge-warning">' + r.accounts.length + "</span> " : "") +
                r.accounts.map(function (a) { return lookupLink("uid", a.id, esc(a.name)); }).join(", "); } },
            { key: "logins", label: "Logins", num: true },
            { key: "failed", label: "Failed", num: true, html: function (r) { return r.failed ? '<span class="text-danger">' + r.failed + "</span>" : "0"; } },
            { key: "first", label: "First seen", html: function (r) { return esc(when(r.first)); } },
            { key: "last", label: "Last seen", html: function (r) { return '<span title="' + esc(when(r.last)) + '">' + esc(ago(r.last)) + "</span>"; } }
          ], rows, { key: "last", dir: -1, footer: function (n) { return n + " addresses"; } });
        } else {
          var byIp = {}; data.rows.forEach(function (r) { byIp[r.ip] = r; });
          var players = data.players.filter(function (p) {
            if (shared && !p.shared_with.length) return false;
            if (!inRange(p.last, dr)) return false;
            if (ctry && p.countries.indexOf(ctry) < 0) return false;
            if (q && (p.name + " " + p.ips.join(" ") + " " + p.shared_with.map(function (a) { return a.name; }).join(" ")).toLowerCase().indexOf(q) < 0) return false;
            return true;
          }).map(function (p) {
            p.shown_ips = p.ips.filter(function (ip) { return !(hidePriv && byIp[ip] && byIp[ip].private); });
            p.n_shared = p.shared_with.length; return p;
          });
          sortable(body, [
            { key: "name", label: "User", html: function (p) { return lookupLink("uid", p.id, "<strong>" + esc(p.name) + "</strong>"); } },
            { key: "ip_count", label: "Addresses", num: true },
            { key: "ips", label: "IP addresses (where)", sort: function (p) { return p.shown_ips[0] || ""; }, html: function (p) {
              return p.shown_ips.slice(0, 6).map(function (ip) { var r = byIp[ip] || {}; return lookupLink("q", ip, "<code>" + esc(ip) + "</code>") + " " + (r.country ? flag(r.country) : ""); }).join("<br>") +
                (p.shown_ips.length > 6 ? '<br><small class="text-muted">+' + (p.shown_ips.length - 6) + " more</small>" : ""); } },
            { key: "countries", label: "Countries", sort: function (p) { return p.countries.join(","); }, html: function (p) { return p.countries.map(function (c) { return flag(c) + esc(c); }).join(" "); } },
            { key: "n_shared", label: "Shares an address with", num: true, html: function (p) {
              return p.shared_with.length ? '<span class="badge badge-warning">' + p.shared_with.length + "</span> " + p.shared_with.map(function (a) { return lookupLink("uid", a.id, esc(a.name)); }).join(", ") : "-"; } },
            { key: "last", label: "Last seen", html: function (p) { return '<span title="' + esc(when(p.last)) + '">' + esc(ago(p.last)) + "</span>"; } }
          ], players, { key: "last", dir: -1, footer: function (n) { return n + " users"; } });
        }
      }
      function fetchIps() {
        var from = pane.querySelector("#atlasIpFrom").value, to = pane.querySelector("#atlasIpTo").value;
        var qs = (from ? "from=" + from : "") + (to ? (from ? "&" : "") + "to=" + to : "");
        pane.querySelector("#atlasIpBody").innerHTML = '<p class="text-muted">Loading...</p>';
        get(API + "stats/ips" + (qs ? "?" + qs : "")).then(function (d) {
          data = d;
          var rn = qs ? " (" + (from ? fmtDay(from) : "start") + " to " + (to ? fmtDay(to) : "today") + ")" : "";
          pane.querySelector("#atlasIpKpis").innerHTML = kpis([["IP addresses", d.total, rn ? "seen" + rn : ""], ["Users with addresses", d.players.length, rn ? "active" + rn : ""],
            ["Shared by 2+ accounts", d.shared, "public addresses only; VPN and LAN addresses are left out"]]);
          var keep = pane.querySelector("#atlasIpCountry").value;
          var cs = {}; d.rows.forEach(function (r) { if (r.country) cs[r.country] = r.country_name || r.country; });
          pane.querySelector("#atlasIpCountry").innerHTML = '<option value="">All countries</option>' +
            Object.keys(cs).sort(function (a, b) { return cs[a].localeCompare(cs[b]); }).map(function (c) { return '<option value="' + c + '">' + flag(c) + esc(cs[c]) + "</option>"; }).join("");
          if (cs[keep]) pane.querySelector("#atlasIpCountry").value = keep;
          draw();
        });
      }
      fetchIps();
      var timer = null;
      pane.querySelector("#atlasIpQ").addEventListener("input", function () { clearTimeout(timer); timer = setTimeout(draw, 200); });
      ["#atlasIpCountry", "#atlasIpShared", "#atlasIpPrivate"].forEach(function (sel) { pane.querySelector(sel).addEventListener("change", draw); });
      ["#atlasIpFrom", "#atlasIpTo"].forEach(function (sel) { pane.querySelector(sel).addEventListener("change", fetchIps); });
      pane.querySelector("#atlasIpGo").onclick = function () { clearTimeout(timer); draw(); };
      onEnter(pane.querySelector(".d-flex"), function () { clearTimeout(timer); draw(); });
      pane.querySelector("#atlasIpView").addEventListener("click", function (e) {
        var b = e.target.closest("[data-view]"); if (!b) return; view = b.getAttribute("data-view");
        pane.querySelectorAll("#atlasIpView .btn").forEach(function (x) { x.classList.toggle("active", x === b); }); draw();
      });
    }

    /* Player lookup: search a name, email or IP; see the account, its addresses and everything it did. */
    function lookupTab(pane) {
      pane.innerHTML = '<div class="d-flex flex-wrap align-items-center mb-2" style="gap:.6rem">' +
        '<input class="form-control" id="atlasLkQ" placeholder="User name, email, institution or IP address (or its start, e.g. 102.89.)" style="max-width:520px" autocomplete="off">' +
        '<button class="btn btn-primary btn-sm" id="atlasLkGo">' + GO_ICON + ' Search</button></div>' +
        '<div id="atlasLkDates"></div><div id="atlasLkResults"></div><div id="atlasLkDetail"></div>';
      var lkQs = "", lkUid = null;
      filterBar(pane.querySelector("#atlasLkDates"), ["from", "to"], function (q) { lkQs = q; if (lkUid) show(lkUid); },
        { labels: { from: "Activity from", to: "Activity to" } });
      var input = pane.querySelector("#atlasLkQ");
      function search(q) {
        input.value = q;
        pane.querySelector("#atlasLkDetail").innerHTML = "";
        get(API + "stats/lookup?q=" + encodeURIComponent(q)).then(function (d) {
          var res = pane.querySelector("#atlasLkResults");
          if (!d.users.length) { res.innerHTML = '<p class="text-muted">No user matches "' + esc(q) + '".</p>'; return; }
          if (d.users.length === 1 && !d.by_ip) { res.innerHTML = ""; show(d.users[0].id); return; }
          res.innerHTML = section(d.by_ip ? "Accounts that used " + q : "Users matching " + q,
            '<div class="list-group">' + d.users.map(function (u) {
              return '<button type="button" class="list-group-item list-group-item-action py-2" data-uid="' + u.id + '"><strong>' + esc(u.name) + "</strong> " +
                '<small class="text-muted">' + esc(u.email || "") + (u.institution ? " &middot; " + esc(u.institution) : "") + "</small> " + flag(u.country) +
                (u.admin ? ' <span class="badge badge-info">admin</span>' : "") + (u.banned ? ' <span class="badge badge-danger">banned</span>' : "") +
                (u.hidden ? ' <span class="badge badge-secondary">hidden</span>' : "") + "</button>";
            }).join("") + "</div>", d.users.length + " found");
        });
      }
      function show(uid) {
        lkUid = uid;
        var box = pane.querySelector("#atlasLkDetail");
        box.innerHTML = '<p class="text-muted">Loading...</p>';
        get(API + "stats/player/" + uid + (lkQs ? "?" + lkQs : "")).then(function (d) {
          if (!d.success) { box.innerHTML = '<p class="text-danger">' + esc(d.error) + "</p>"; return; }
          var u = d.user, c = d.counts;
          var kinds = Object.keys(c).sort();
          box.innerHTML =
            '<div class="card mb-3"><div class="card-body d-flex flex-wrap align-items-center" style="gap:1rem">' +
            '<div><h3 class="mb-0">' + esc(u.name) + (u.admin ? ' <span class="badge badge-info">admin</span>' : "") + (u.banned ? ' <span class="badge badge-danger">banned</span>' : "") +
            (u.hidden ? ' <span class="badge badge-secondary">hidden</span>' : "") + "</h3>" +
            '<div class="text-muted">' + esc(u.email || "") + (u.verified ? ' <span class="badge badge-success">verified</span>' : ' <span class="badge badge-light">not verified</span>') + "</div>" +
            "<div>" + (u.country ? flag(u.country) + esc(u.country_name) + " &middot; " : "") + esc(u.institution || "no institution") +
            (u.team ? ' &middot; team <a href="/admin/teams/' + u.team_id + '">' + esc(u.team) + "</a>" : "") + " &middot; registered " + esc(when(u.created)) + "</div></div>" +
            '<div class="ml-auto"><a class="btn btn-sm btn-outline-primary" href="/admin/users/' + u.id + '">Admin page</a> ' +
            '<a class="btn btn-sm btn-outline-secondary" href="/users/' + u.id + '" target="_blank">Public profile</a></div></div></div>' +
            (d.window ? '<p class="small atlasRangeNote">Addresses, counts, calendars and activity below cover <strong>' + esc(span(d.window)) +
              "</strong>. The score " + (u.score_in_range !== null ? "earned in the range is " + u.score_in_range + " of " + u.score + " points" : "is the whole event") + ".</p>" : "") +
            kpis([d.window ? ["Score in the range", u.score_in_range, u.score + " in total"] : ["Score", u.score, "points"], ["IP addresses", d.addresses.length, d.countries.length + (d.countries.length === 1 ? " country" : " countries")],
              ["Logins", (c.login || 0) + (c.registered || 0), (c.visit || 0) + " visits"], ["Failed logins", c["failed login"] || 0, ""],
              ["Final flags", c["final flag"] || 0, (c["wrong flag"] || 0) + " wrong"], ["Answers", c.answer || 0, (c["wrong answer"] || 0) + " wrong"],
              ["Shares addresses with", d.shared_with.length, d.shared_with.slice(0, 3).join(", ")]]) +
            '<div class="row"><div class="col-xl-6">' + section("Logins and visits", '<div id="atlasLkCal"></div>', (d.window ? span(d.window) + "; " : "") + "dotted = filled in from activity") +
            '</div><div class="col-xl-6">' + section("Days active", '<div id="atlasLkAct"></div>', (d.window ? span(d.window) + "; " : "") + "flags, answers, hints") + "</div></div>" +
            section("IP addresses", '<div id="atlasLkIps"></div>', "click a column to sort") +
            section("Activity", '<div class="d-flex flex-wrap mb-2" style="gap:.4rem" id="atlasLkKinds">' +
              '<button class="btn btn-sm btn-outline-primary active" data-kind="">All (' + d.feed_total + ")</button>" +
              kinds.map(function (k) { return '<button class="btn btn-sm btn-outline-primary" data-kind="' + esc(k) + '">' + esc(k) + " (" + c[k] + ")</button>"; }).join("") +
              '</div><div id="atlasLkFeed"></div>',
              (d.feed_total > d.feed.length ? "latest " + d.feed.length + " of " + d.feed_total : "newest first") + (d.window ? ", " + span(d.window) : ""));
          var wr = d.window ? span(d.window) : "";
          window.atlasHeatmap(box.querySelector("#atlasLkCal"), d.calendar, { noun: "login or visit", nouns: "logins and visits", span: wr });
          window.atlasHeatmap(box.querySelector("#atlasLkAct"), d.activity, { noun: "action", nouns: "actions", span: wr, colors: ["#ebedf0", "#c6e9d2", "#7fd19c", "#2e9e5b", "#1b6b3c"] });
          d.addresses.forEach(function (a) { a.n_others = a.others.length; });
          sortable(box.querySelector("#atlasLkIps"), [
            { key: "ip", label: "IP address", html: function (a) { return lookupLink("q", a.ip, "<code>" + esc(a.ip) + "</code>"); } },
            { key: "country", label: "Location", html: loc, sort: function (a) { return (a.country_name || "~") + (a.city || ""); } },
            { key: "logins", label: "Logins", num: true }, { key: "failed", label: "Failed", num: true },
            { key: "n_others", label: "Also used by", num: true, html: function (a) { return a.others.length ? a.others.map(function (o) { return lookupLink("uid", o.id, esc(o.name)); }).join(", ") : "-"; } },
            { key: "first", label: "First seen", html: function (a) { return esc(when(a.first)); } },
            { key: "last", label: "Last seen", html: function (a) { return esc(when(a.last)); } }
          ], d.addresses, { key: "last", dir: -1, empty: "No addresses recorded." });
          var kind = "";
          var badge = { "final flag": "success", "wrong flag": "danger", answer: "primary", "wrong answer": "warning", hint: "danger",
            login: "success", registered: "info", visit: "light", "failed login": "danger", opened: "secondary", machine: "dark" };
          function feed() {
            var rows = d.feed.filter(function (f) { return !kind || f.kind === kind; });
            pagedTable(box.querySelector("#atlasLkFeed"), [
              { key: "date", label: "When", html: function (f) { return '<span title="' + esc(f.date) + ' UTC">' + esc(when(f.date)) + "</span>"; } },
              { key: "kind", label: "What", html: function (f) { return '<span class="badge badge-' + (badge[f.kind] || "secondary") + '">' + esc(f.kind) + "</span>"; } },
              { key: "text", label: "Details", html: function (f) { return esc(f.text) + (f.extra ? ' <small class="text-muted"><code>' + esc(f.extra) + "</code></small>" : ""); },
                csv: function (f) { return f.text + (f.extra ? " (" + f.extra + ")" : ""); } },
              { key: "ip", label: "IP address", html: function (f) { return f.ip ? lookupLink("q", f.ip, "<code>" + esc(f.ip) + "</code>") : "-"; } },
              { key: "where", label: "Location", html: function (f) { return esc(f.where || "-"); } }
            ], rows, { per: 25, empty: "No activity matches.", csvName: "activity-" + u.name, searchLabel: "Filter by challenge, IP or text",
              search: function (f, q) { return (f.text + " " + (f.ip || "") + " " + (f.where || "") + " " + (f.extra || "")).toLowerCase().indexOf(q) >= 0; } });
          }
          box.querySelector("#atlasLkKinds").addEventListener("click", function (e) {
            var b = e.target.closest("[data-kind]"); if (!b) return; kind = b.getAttribute("data-kind");
            box.querySelectorAll("#atlasLkKinds [data-kind]").forEach(function (x) { x.classList.toggle("active", x === b); }); feed();
          });
          feed();
          if (history.replaceState) history.replaceState(null, "", "#lookup?uid=" + uid);
        });
      }
      pane.querySelector("#atlasLkGo").addEventListener("click", function () { if (input.value.trim()) search(input.value.trim()); });
      input.addEventListener("keydown", function (e) { if (e.key === "Enter" && input.value.trim()) search(input.value.trim()); });
      pane.addEventListener("click", function (e) { var b = e.target.closest("#atlasLkResults [data-uid]"); if (b) show(+b.getAttribute("data-uid")); });
      window.atlasLookup = { search: search, show: show };
      var m = location.hash.match(/uid=(\d+)/), mq = location.hash.match(/[?&]q=([^&]+)/);
      if (m) show(+m[1]); else if (mq) search(decodeURIComponent(mq[1]));
    }

    function solvesTab(pane, qs) {
      if (!pane.querySelector("#atlasSolvesFilters")) {
        pane.innerHTML = '<div id="atlasSolvesFilters"></div><div id="atlasSolvesBody"><p class="text-muted">Loading...</p></div>';
        var svHost = pane;     // the tab itself: "pane" is pointed at the results box below
        filterBar(pane.querySelector("#atlasSolvesFilters"), ["from", "to", "challenge"], function (q) { solvesTab(svHost, q); });
      }
      var outer = pane;
      pane = outer.querySelector("#atlasSolvesBody");
      get(API + "stats/solves" + (qs ? "?" + qs : "")).then(function (d) {
        var hours = []; for (var h = 0; h < 24; h++) hours.push((h < 10 ? "0" : "") + h);
        pane.innerHTML = kpis([["Solves", d.total, "final flags, users only"], ["Challenges", d.challenges.length, d.challenges.filter(function (c) { return c.solves; }).length + " solved at least once"]]) +
          (qs && /(^|&)(from|to)=/.test(qs) ? '<p class="small atlasRangeNote">Everything below counts <strong>' + esc(span(d.window)) + "</strong> only.</p>" : "") +
          section("Solves calendar", '<div class="btn-group btn-group-sm mb-2" id="atlasSolveCalMode">' +
            '<button class="btn btn-outline-primary active" data-mode="flags">Final flags</button>' +
            '<button class="btn btn-outline-primary" data-mode="answers">Questions answered</button>' +
            '<button class="btn btn-outline-primary" data-mode="both">Both</button></div><div id="atlasSolveCal"></div>', "users only, UTC days, " + span(d.calendar_window)) +
          '<div class="row"><div class="col-lg-6">' + section("Solves per day", columns(d.by_day.map(function (r) { return r.n; }), d.by_day.map(function (r) { return r.day; }), "Solves per day"), span(d.window, "last 30 days") + ", UTC") +
          '</div><div class="col-lg-6">' + section("Solves by hour of day", columns(d.by_hour, hours, "Solves by hour"), "UTC" + (qs && /(^|&)(from|to)=/.test(qs) ? ", " + span(d.window) : "")) + "</div></div>" +
          section("Per challenge", table(["Challenge", "Category", "#Solves", "#Opened", "#Solve rate", "First blood", "#Average", "#Median", "#Fastest", "#Wrong flags", "#Answers right / wrong"],
            d.challenges.map(function (c) {
              return ['<a href="/admin/challenges/' + c.id + '">' + esc(c.name) + "</a>" + (c.state !== "visible" ? ' <span class="badge badge-secondary">' + esc(c.state) + "</span>" : ""),
                esc(c.category), "" + c.solves, "" + c.opened, c.solve_rate === null ? "N/A" : c.solve_rate + "%",
                c.first_blood ? userLink(c.first_blood.user_id, c.first_blood.user) + ' <small class="text-muted">' + esc(when(c.first_blood.date)) + "</small>" : "-",
                dur(c.avg_seconds), dur(c.median_seconds), dur(c.fastest_seconds), "" + c.wrong_flags,
                c.questions ? c.answers_right + " / " + c.answers_wrong : "N/A"];
            })), "time = from first opening the challenge to the final flag") +
          section("Latest solves", table(["When", "User", "Challenge", "#Time taken"], d.recent.map(function (r) {
            return [esc(when(r.date)), lookupLink("uid", r.user_id, esc(r.user)), esc(r.challenge), dur(r.seconds)];
          })));
        function cal(mode) {
          var days = mode === "flags" ? d.calendar_flags : mode === "answers" ? d.calendar_answers :
            d.calendar_flags.map(function (x, i) { return { day: x.day, n: x.n + d.calendar_answers[i].n }; });
          var nouns = mode === "flags" ? ["final flag", "final flags"] : mode === "answers" ? ["question answered", "questions answered"] : ["flag or answer", "flags and answers"];
          window.atlasHeatmap(pane.querySelector("#atlasSolveCal"), days, { noun: nouns[0], nouns: nouns[1], span: span(d.calendar_window),
            colors: ["#ebedf0", "#c6e9d2", "#7fd19c", "#2e9e5b", "#1b6b3c"] });
        }
        pane.querySelector("#atlasSolveCalMode").addEventListener("click", function (e) {
          var b = e.target.closest("[data-mode]"); if (!b) return;
          pane.querySelectorAll("#atlasSolveCalMode .btn").forEach(function (x) { x.classList.toggle("active", x === b); });
          cal(b.getAttribute("data-mode"));
        });
        cal("flags");
      });
    }

    function loginsTab(pane) {
      pane.innerHTML = '<div class="d-flex flex-wrap align-items-center mb-2" style="gap:.5rem;position:relative">' +
        '<strong id="atlasLoginWho">All users</strong>' +
        '<input class="form-control form-control-sm" id="atlasLoginUser" placeholder="Show one user: type a name or email" style="max-width:320px" autocomplete="off">' +
        '<button class="btn btn-sm btn-outline-secondary" id="atlasLoginAll" style="display:none">Back to all users</button>' +
        '<div class="list-group atlasSuggest" id="atlasLoginSuggest"></div></div><div id="atlasLoginFilters"></div><div id="atlasLoginBody"><p class="text-muted">Loading...</p></div>';
      var timer = null;
      var current = null, lqs = "";
      function load(uid) {
        current = uid;
        get(API + "stats/logins?" + (uid ? "user_id=" + uid + "&" : "") + lqs).then(function (d) {
          pane.querySelector("#atlasLoginWho").innerHTML = d.user ? userLink(d.user.id, d.user.name) : "All users";
          pane.querySelector("#atlasLoginAll").style.display = d.user ? "" : "none";
          var t = d.totals, days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
          var wmax = 1; d.week_hours.forEach(function (row) { row.forEach(function (v) { wmax = Math.max(wmax, v); }); });
          var grid = '<div class="atlasWeek"><div></div>' + [0, 3, 6, 9, 12, 15, 18, 21].map(function (h) { return '<small style="grid-column:span 3">' + (h < 10 ? "0" : "") + h + ":00</small>"; }).join("") +
            d.week_hours.map(function (row, i) {
              return "<small>" + days[i] + "</small>" + row.map(function (v, h) {
                return '<i title="' + days[i] + " " + (h < 10 ? "0" : "") + h + ":00 UTC: " + v + ' logins" style="background:rgba(236,103,44,' + (v ? 0.15 + 0.85 * v / wmax : 0.06) + ')"></i>';
              }).join("");
            }).join("") + "</div>";
          var rt = d.range_totals, rn = rt ? span(d.window) : "", fw = rt ? span(d.failed_window) : "30 days";
          pane.querySelector("#atlasLoginBody").innerHTML = (rt ? '<p class="small atlasRangeNote">Counts, the calendar, the week grid and failed logins cover <strong>' + esc(rn) + "</strong>.</p>" +
            kpis([["Logins", rt.login, rn], ["Visits", rt.visit, "still logged in from before"], ["Different users", rt.users, "logged in or visited"],
              ["Failed logins", rt.failed, ""], ["Registrations", rt.register, ""]]) :
            kpis([["Online today", t.online_24h, "users who logged in or came back"], ["Logins today", t.logins_24h, "last 24 hours"], ["Logins this week", t.logins_7d, t.users_7d + " different users"],
            ["Logins in 30 days", t.logins_30d, ""], ["Failed logins", t.failed_24h, t.failed_7d + " this week"], ["Registrations", t.registrations_30d, "last 30 days"], ["Visits this week", t.visits_7d, "still logged in from before"]])) +
            section("Logins and visits", '<div id="atlasLoginCal"></div>', (rn ? rn + "; " : "") + "a visit = first use of the site on a day while still logged in (sessions last 7 days); dotted = filled in from activity" + (d.since ? "; recorded since " + when(d.since) : "")) +
            '<div class="row"><div class="col-lg-7">' + section("When people log in", grid, "day of week and hour, UTC" + (rn ? ", " + rn : "")) +
            '</div><div class="col-lg-5">' + section("Failed logins by address", table(["IP address", "#Tries"], d.failed_ips.map(function (r) {
              return ["<code>" + esc(r.ip) + "</code> " + flag(r.country), "" + r.n]; }), "No failed logins."), fw) +
            section("Failed logins by name tried", table(["Name", "#Tries"], d.failed_names.map(function (r) { return [esc(r.name || "(blank)"), "" + r.n]; }), "No failed logins."), fw) + "</div></div>" +
            section("Latest logins" + (lqs ? " (filtered)" : ""), table(["When", "What", "User", "IP address", "Location", "Browser"], d.recent.map(function (r) {
              var k = r.kind === "failed" ? '<span class="badge badge-danger">failed</span>' : r.kind === "register" ? '<span class="badge badge-info">registered</span>' :
                r.kind === "visit" ? '<span class="badge badge-light">visit</span>' : '<span class="badge badge-success">login</span>';
              return [esc(when(r.date)), k, r.user_id ? lookupLink("uid", r.user_id, esc(r.name)) : esc(r.name || "-"), r.ip ? lookupLink("q", r.ip, "<code>" + esc(r.ip) + "</code>") : "-",
                r.country ? flag(r.country) + esc((r.city ? r.city + ", " : "") + (r.country_name || r.country)) : '<span class="text-muted">-</span>',
                '<small class="text-muted">' + esc(r.browser) + "</small>"];
            })));
          if (window.atlasHeatmap) window.atlasHeatmap(pane.querySelector("#atlasLoginCal"), d.calendar, { noun: "login or visit", nouns: "logins and visits", span: rn });
        });
      }
      filterBar(pane.querySelector("#atlasLoginFilters"), ["from", "to", "user", "ip", "kind"], function (q) { lqs = q; load(current); },
        { kinds: [["login", "Logins"], ["visit", "Visits"], ["register", "Registrations"], ["failed", "Failed logins"]] });
      var input = pane.querySelector("#atlasLoginUser"), box = pane.querySelector("#atlasLoginSuggest");
      input.addEventListener("input", function () {
        clearTimeout(timer);
        timer = setTimeout(function () {
          if (!input.value.trim()) { box.innerHTML = ""; return; }
          get(API + "stats/users?q=" + encodeURIComponent(input.value)).then(function (d) {
            box.innerHTML = (d.users || []).map(function (u) { return '<button type="button" class="list-group-item list-group-item-action py-1" data-uid="' + u.id + '">' + esc(u.name) + "</button>"; }).join("");
          });
        }, 250);
      });
      box.addEventListener("click", function (e) {
        var b = e.target.closest("[data-uid]"); if (!b) return; box.innerHTML = ""; input.value = ""; load(+b.getAttribute("data-uid"));
      });
      input.addEventListener("keydown", function (e) {
        if (e.key !== "Enter") return;
        e.preventDefault(); clearTimeout(timer);
        var q = input.value.trim(); if (!q) return;
        get(API + "stats/users?q=" + encodeURIComponent(q)).then(function (d) {
          var u = (d.users || [])[0];
          if (u) { box.innerHTML = ""; input.value = ""; load(u.id); } else box.innerHTML = '<div class="list-group-item py-1 text-muted">No user matches.</div>';
        });
      });
      pane.querySelector("#atlasLoginAll").addEventListener("click", function () { load(null); });
      var m = location.search.match(/[?&]user_id=(\d+)/);
      load(m ? +m[1] : null);
    }



    /* Compare top N: the best users side by side (radar of category strengths, score lines, a table, a card each). */
    var PALETTE = ["#ec672c", "#2f6fdf", "#2e9e5b", "#a347d1", "#e5484d", "#0aa5a5", "#c99a06", "#5b5bd6", "#d6409f", "#6b7a00",
      "#ff8a3d", "#1d4ed8", "#15803d", "#7e22ce", "#b91c1c", "#0e7490", "#a16207", "#4338ca", "#be185d", "#4d7c0f"];
    function radarSvg(axes, series, opts) {
      opts = opts || {};
      var size = opts.size || 360, cx = size / 2, cy = size / 2 + 6, R = size / 2 - (opts.small ? 34 : 70), n = axes.length;
      function pt(i, v) { var a = -Math.PI / 2 + 2 * Math.PI * i / n; return [cx + R * v * Math.cos(a), cy + R * v * Math.sin(a)]; }
      var h = '<svg viewBox="0 0 ' + size + " " + (size + 12) + '" width="100%" class="atlasRadar" role="img" aria-label="Category strengths">';
      [0.25, 0.5, 0.75, 1].forEach(function (f) {
        h += '<polygon points="' + axes.map(function (_, i) { return pt(i, f).join(","); }).join(" ") + '" fill="none" stroke="#d9dee7" stroke-width="1"/>';
      });
      axes.forEach(function (a, i) {
        var e = pt(i, 1), l = pt(i, opts.small ? 1.12 : 1.16);
        h += '<line x1="' + cx + '" y1="' + cy + '" x2="' + e[0] + '" y2="' + e[1] + '" stroke="#e3e7ee"/>';
        if (!opts.small || n <= 8) {
          var anchor = Math.abs(l[0] - cx) < 4 ? "middle" : l[0] > cx ? "start" : "end";
          h += '<text x="' + l[0] + '" y="' + (l[1] + 4) + '" text-anchor="' + anchor + '" font-size="' + (opts.small ? 9 : 11) + '" fill="#4a5568">' +
            esc(a.length > (opts.small ? 12 : 22) ? a.slice(0, opts.small ? 11 : 21) + "\u2026" : a) + "<title>" + esc(a) + "</title></text>";
        }
      });
      if (!opts.small) [25, 50, 75, 100].forEach(function (f) { var q = pt(0, f / 100); h += '<text x="' + (q[0] + 3) + '" y="' + (q[1] - 2) + '" font-size="8" fill="#9aa5b5">' + f + "%</text>"; });
      series.forEach(function (sr) {
        var pts = sr.values.map(function (v, i) { return pt(i, Math.max(0, Math.min(1, v / 100))).join(","); }).join(" ");
        h += '<g class="atlasRadarS" data-s="' + sr.key + '"><polygon points="' + pts + '" fill="' + sr.color + '" fill-opacity="' + (opts.small ? 0.25 : 0.1) +
          '" stroke="' + sr.color + '" stroke-width="2"><title>' + esc(sr.label) + "</title></polygon>" +
          sr.values.map(function (v, i) { var q = pt(i, Math.max(0, Math.min(1, v / 100))); return '<circle cx="' + q[0] + '" cy="' + q[1] + '" r="2.6" fill="' + sr.color + '"><title>' + esc(sr.label + " - " + axes[i] + ": " + v + "%") + "</title></circle>"; }).join("") + "</g>";
      });
      return h + "</svg>";
    }
    function linesSvg(series) {
      var all = []; series.forEach(function (s_) { s_.line.forEach(function (p) { all.push(p); }); });
      if (!all.length) return '<p class="text-muted">No points scored in this range.</p>';
      var t0 = Math.min.apply(null, all.map(function (p) { return Date.parse(p.date); })), t1 = Math.max.apply(null, all.map(function (p) { return Date.parse(p.date); }));
      if (t1 === t0) { t0 -= 3600e3; t1 += 3600e3; }
      var ymax = Math.max.apply(null, all.map(function (p) { return p.points; }).concat([1]));
      var W = 900, H = 300, L = 48, B = 26, T = 10, Rr = 12;
      function x(t) { return L + (W - L - Rr) * (t - t0) / (t1 - t0); }
      function y(v) { return T + (H - T - B) * (1 - v / ymax); }
      var h = '<svg viewBox="0 0 ' + W + " " + H + '" width="100%" class="atlasLines" role="img" aria-label="Points over time">';
      for (var g = 0; g <= 4; g++) { var v = Math.round(ymax * g / 4); h += '<line x1="' + L + '" x2="' + (W - Rr) + '" y1="' + y(v) + '" y2="' + y(v) + '" stroke="#eef0f4"/><text x="' + (L - 6) + '" y="' + (y(v) + 4) + '" font-size="10" text-anchor="end" fill="#7a8699">' + v + "</text>"; }
      for (var k = 0; k <= 4; k++) { var tt = t0 + (t1 - t0) * k / 4; h += '<text x="' + x(tt) + '" y="' + (H - 8) + '" font-size="10" text-anchor="' + (k === 0 ? "start" : k === 4 ? "end" : "middle") + '" fill="#7a8699">' + esc(fmtDay(new Date(tt).toISOString().slice(0, 10))) + "</text>"; }
      series.forEach(function (s_) {
        if (!s_.line.length) return;
        var d = "M" + x(Date.parse(s_.line[0].date)) + "," + y(0), prev = 0;
        s_.line.forEach(function (p) { var px = x(Date.parse(p.date)); d += " L" + px + "," + y(prev) + " L" + px + "," + y(p.points); prev = p.points; });
        d += " L" + (W - Rr) + "," + y(prev);
        h += '<g class="atlasRadarS" data-s="' + s_.key + '"><path d="' + d + '" fill="none" stroke="' + s_.color + '" stroke-width="2.2"/>' +
          s_.line.map(function (p) { return '<circle cx="' + x(Date.parse(p.date)) + '" cy="' + y(p.points) + '" r="3" fill="' + s_.color + '"><title>' +
            esc(s_.label + ": " + p.points + " points (+" + p.gain + " " + p.what + "), " + when(p.date)) + "</title></circle>"; }).join("") + "</g>";
      });
      return h + "</svg>";
    }
    function compareTab(pane) {
      pane.innerHTML = '<div class="d-flex flex-wrap align-items-end mb-2" style="gap:.6rem"><label class="mb-0 small"><span class="d-block font-weight-bold text-uppercase text-muted" style="font-size:.72rem">Compare</span>' +
        '<select class="form-control form-control-sm" id="atlasCmpN">' + [3, 5, 8, 10, 15, 20].map(function (n) { return '<option value="' + n + '"' + (n === 5 ? " selected" : "") + ">Top " + n + "</option>"; }).join("") + "</select></label>" +
        '<div id="atlasCmpFilters" class="flex-grow-1"></div></div><div id="atlasCmpBody"><p class="text-muted">Loading...</p></div>';
      var qs = "";
      function load() {
        var body = pane.querySelector("#atlasCmpBody"), n = +pane.querySelector("#atlasCmpN").value;
        body.innerHTML = '<p class="text-muted">Loading...</p>';
        get(API + "stats/compare?top=" + n + (qs ? "&" + qs : "")).then(function (d) {
          if (!d.success) { body.innerHTML = '<p class="text-danger">' + esc(d.error || "Could not load.") + "</p>"; return; }
          var us = d.users, cats = d.categories.map(function (c) { return c.name; });
          if (!us.length) { body.innerHTML = '<p class="text-muted">No users yet.</p>'; return; }
          var series = us.map(function (u, i) {
            return { key: u.id, label: "#" + u.rank + " " + u.name, color: PALETTE[i % PALETTE.length], values: cats.map(function (c) { return (u.categories[c] || {}).pct || 0; }), line: u.line };
          });
          var rn = d.window ? span(d.window) : "";
          var legend = '<div class="atlasCmpLegend">' + series.map(function (sr) {
            return '<button type="button" class="btn btn-sm atlasCmpKey" data-key="' + sr.key + '" title="Click to hide or show"><i style="background:' + sr.color + '"></i>' + esc(sr.label) + "</button>";
          }).join("") + '<small class="text-muted">Click a name to hide or show it; point at a shape for values.</small></div>';
          var radar = cats.length >= 3 ? radarSvg(cats, series) :
            '<p class="text-muted">A radar needs at least 3 categories; there ' + (cats.length === 1 ? "is 1" : "are " + cats.length) + ". The table below has the numbers.</p>";
          // metric rows: [label, value(u), better: 1 = higher wins, -1 = lower wins, 0 = no winner, fmt]
          var M = [["Rank", function (u) { return u.rank; }, -1], ["Points", function (u) { return u.points; }, 1],
            ["Challenges solved", function (u) { return u.solved; }, 1], ["Questions answered", function (u) { return u.questions; }, 1],
            ["Wrong flags", function (u) { return u.wrong; }, -1], ["Flag accuracy", function (u) { return u.accuracy; }, 1, function (v) { return v === null ? "N/A" : v + "%"; }],
            ["First bloods", function (u) { return u.first_bloods; }, 1], ["Hints unlocked", function (u) { return u.hints; }, -1],
            ["Points spent on hints", function (u) { return u.hint_cost; }, -1],
            ["Average time to solve", function (u) { return u.avg_seconds; }, -1, dur], ["Median time to solve", function (u) { return u.median_seconds; }, -1, dur],
            ["Fastest solve", function (u) { return u.fastest_seconds; }, -1, dur], ["Days active", function (u) { return u.active_days; }, 1],
            ["Strongest category", function (u) { return u.strongest || "-"; }, 0], ["Country", function (u) { return u.country ? flag(u.country) + (u.country_name || u.country) : "-"; }, 0],
            ["Institution", function (u) { return u.institution || "-"; }, 0],
            ["Last solve", function (u) { return u.last_solve; }, 0, function (v) { return v ? ago(v) : "-"; }]];
          cats.forEach(function (c) { M.push([c + " (% of points)", function (u) { return (u.categories[c] || {}).pct || 0; }, 1, function (v) { return v + "%"; }]); });
          var tableH = '<div class="table-responsive atlasTableWrap"><table class="table table-sm atlasTable atlasCmpTable"><thead><tr><th>Measure</th>' +
            series.map(function (sr, i) { return '<th class="text-right"><span class="atlasDot" style="background:' + sr.color + '"></span>' + lookupLink("uid", us[i].id, esc(us[i].name)) + "</th>"; }).join("") + "</tr></thead><tbody>" +
            M.map(function (m) {
              var vals = us.map(m[1]), best = null;
              if (m[2]) { var nums = vals.filter(function (v) { return typeof v === "number"; }); if (nums.length > 1 && Math.max.apply(null, nums) !== Math.min.apply(null, nums)) best = m[2] > 0 ? Math.max.apply(null, nums) : Math.min.apply(null, nums); }
              return "<tr><th>" + esc(m[0]) + "</th>" + vals.map(function (v) {
                var txt = m[3] ? m[3](v) : (v === null || v === undefined ? "-" : v);
                return '<td class="text-right' + (best !== null && v === best ? " atlasBest" : "") + '">' + (m[0] === "Country" ? txt : esc(txt)) + "</td>";
              }).join("") + "</tr>";
            }).join("") + "</tbody></table></div>";
          var cards = '<div class="atlasCmpCards">' + us.map(function (u, i) {
            var sr = series[i];
            return '<div class="card atlasCmpCard" style="border-top:4px solid ' + sr.color + '"><div class="card-body">' +
              '<div class="d-flex align-items-baseline" style="gap:.4rem"><strong class="atlasCmpRank">#' + u.rank + "</strong> " + lookupLink("uid", u.id, "<strong>" + esc(u.name) + "</strong>") +
              '<span class="ml-auto">' + (u.country ? flag(u.country) : "") + "</span></div>" +
              '<div class="small text-muted mb-1">' + esc(u.institution || "no institution") + "</div>" +
              (cats.length >= 3 ? radarSvg(cats, [sr], { size: 220, small: true }) : "") +
              '<div class="atlasCmpStats"><span><b>' + u.points + "</b> points</span><span><b>" + u.solved + "</b> solved</span><span><b>" + u.questions + "</b> questions</span>" +
              "<span><b>" + (u.accuracy === null ? "N/A" : u.accuracy + "%") + "</b> accuracy</span><span><b>" + u.first_bloods + "</b> first bloods</span>" +
              "<span><b>" + dur(u.median_seconds) + "</b> median solve</span></div>" +
              (u.strongest ? '<div class="small mt-1">Strongest: <strong>' + esc(u.strongest) + "</strong></div>" : "") + "</div></div>";
          }).join("") + "</div>";
          body.innerHTML = (rn ? '<p class="small atlasRangeNote">Everything below counts <strong>' + esc(rn) + "</strong> only: the ranking is by points earned in the range.</p>" : "") +
            legend + '<div class="row"><div class="col-xl-5">' +
            section("Strengths by category", radar, "share of each category's points the user earned") + '</div><div class="col-xl-7">' +
            section("Points over time", linesSvg(series), "final flags and question points" + (rn ? ", " + rn : "")) + "</div></div>" +
            section("Side by side", tableH, "green = best in the row (no colour when everyone ties)") + section("Each user", cards);
          var hiddenKeys = {};
          body.querySelector(".atlasCmpLegend").addEventListener("click", function (e) {
            var b = e.target.closest(".atlasCmpKey"); if (!b) return;
            var k = b.getAttribute("data-key"); hiddenKeys[k] = !hiddenKeys[k]; b.classList.toggle("off", hiddenKeys[k]);
            body.querySelectorAll('.atlasRadar .atlasRadarS[data-s="' + k + '"], .atlasLines .atlasRadarS[data-s="' + k + '"]').forEach(function (g) {
              if (g.closest(".atlasCmpCard")) return; g.style.display = hiddenKeys[k] ? "none" : "";
            });
          });
        });
      }
      filterBar(pane.querySelector("#atlasCmpFilters"), ["from", "to"], function (q) { qs = q; load(); }, { labels: { from: "Points from", to: "Points to" } });
      pane.querySelector("#atlasCmpN").addEventListener("change", load);
      load();
    }

    /* Reports: export now, or save a report that runs on a schedule and goes to Discord and/or email. */
    function reportsTab(pane) {
      var meta = null, editing = null;
      var DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
      function load() {
        get(API + "reports").then(function (d) { meta = d; render(); });
      }
      function post(url, body) {
        return fetch(url, { method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json", "CSRF-Token": window.init && init.csrfNonce },
          body: JSON.stringify(body || {}) }).then(function (r) { return r.json(); });
      }
      function when2(r) {
        if (r.schedule === "manual") return "only when you press Run";
        var h = (r.hour < 10 ? "0" : "") + r.hour + ":00 UTC";
        return r.schedule === "daily" ? "every day at " + h : r.schedule === "weekly" ? "every " + DAYS[r.weekday] + " at " + h : "on day " + r.monthday + " of each month at " + h;
      }
      function form(r) {
        r = r || { name: "", sections: ["summary", "rankings", "challenges"], period: "7d", formats: ["pdf"], schedule: "weekly", hour: 8, weekday: 0, monthday: 1, discord_channel: "", emails: "", enabled: true };
        var ch = meta.channels.filter(function (c) { return c.set; });
        return '<div class="card mb-3"><div class="card-header"><strong>' + (r.id ? "Edit report" : "New report") + '</strong></div><div class="card-body"><form id="atlasRepForm" onsubmit="return false">' +
          '<div class="form-row"><div class="form-group col-md-5"><label>Name</label><input class="form-control" name="name" value="' + esc(r.name) + '" placeholder="e.g. Weekly class report"><small class="text-danger" data-err="name"></small></div>' +
          '<div class="form-group col-md-3"><label>Period for dated results</label><select class="form-control" name="period">' +
          meta.periods.map(function (p) { return '<option value="' + p.key + '"' + (p.key === r.period ? " selected" : "") + ">" + esc(p.label) + "</option>"; }).join("") + "</select>" +
          '<small class="text-muted">applies to submissions, answers, logins, machines, events</small>' +
          '<div class="d-flex mt-1" style="gap:.3rem"><input type="date" class="form-control form-control-sm" name="from" title="From (Preview and Download now)">' +
          '<input type="date" class="form-control form-control-sm" name="to" title="To (Preview and Download now)"></div>' +
          '<small class="text-muted">optional dates for Preview and Download now; they replace the period</small></div>' +
          '<div class="form-group col-md-4"><label>Formats</label><div>' +
          ["pdf", "csv"].map(function (f) { return '<label class="mr-3"><input type="checkbox" name="formats" value="' + f + '"' + (r.formats.indexOf(f) >= 0 ? " checked" : "") + "> " + f.toUpperCase() + "</label>"; }).join("") +
          '</div><small class="text-muted">PDF: one document. CSV: one file per table (zipped if several).</small><small class="text-danger d-block" data-err="formats"></small></div></div>' +
          '<label>Results to include</label><div class="atlasRepSections">' + meta.sections.map(function (s) {
            return '<label><input type="checkbox" name="sections" value="' + s.key + '"' + (r.sections.indexOf(s.key) >= 0 ? " checked" : "") + "> " + esc(s.label) + "</label>"; }).join("") +
          '</div><small class="text-danger" data-err="sections"></small>' +
          '<div class="form-row mt-3"><div class="form-group col-md-3"><label>Schedule</label><select class="form-control" name="schedule">' +
          [["manual", "No schedule (run by hand)"], ["daily", "Daily"], ["weekly", "Weekly"], ["monthly", "Monthly"]].map(function (o) {
            return '<option value="' + o[0] + '"' + (o[0] === r.schedule ? " selected" : "") + ">" + o[1] + "</option>"; }).join("") + "</select></div>" +
          '<div class="form-group col-md-2"><label>Hour (UTC)</label><input class="form-control" type="number" min="0" max="23" name="hour" value="' + r.hour + '"></div>' +
          '<div class="form-group col-md-3"><label>Day of week (weekly)</label><select class="form-control" name="weekday">' +
          DAYS.map(function (dname, i) { return '<option value="' + i + '"' + (i === r.weekday ? " selected" : "") + ">" + dname + "</option>"; }).join("") + "</select></div>" +
          '<div class="form-group col-md-2"><label>Day of month</label><input class="form-control" type="number" min="1" max="28" name="monthday" value="' + r.monthday + '"></div>' +
          '<div class="form-group col-md-2"><label>&nbsp;</label><div><label><input type="checkbox" name="enabled"' + (r.enabled ? " checked" : "") + "> Schedule on</label></div></div></div>" +
          '<div class="form-row"><div class="form-group col-md-4"><label>Send to Discord</label><select class="form-control" name="discord_channel"><option value="">No</option>' +
          ch.map(function (c) { return '<option value="' + c.key + '"' + (c.key === r.discord_channel ? " selected" : "") + ">" + c.key + " channel</option>"; }).join("") + "</select>" +
          (ch.length ? "" : '<small class="text-muted">Set a Discord webhook in Admin &gt; ATLAS first.</small>') + "</div>" +
          '<div class="form-group col-md-8"><label>Email to (comma separated)</label><input class="form-control" name="emails" value="' + esc(r.emails) + '" placeholder="teacher@example.com, head@example.com">' +
          '<small class="text-muted">Uses the email server in Admin &gt; Config &gt; Email (SMTP).</small><small class="text-danger d-block" data-err="emails"></small></div></div>' +
          '<button class="btn btn-primary" id="atlasRepSave">' + (r.id ? "Save changes" : "Save report") + '</button> ' +
          '<button class="btn btn-outline-primary" id="atlasRepPreview" title="See the results on this page before downloading or saving">Preview</button> ' +
          '<button class="btn btn-outline-primary" id="atlasRepNow" title="Build these results now and download them, without saving">Download now</button> ' +
          (r.id ? '<button class="btn btn-outline-secondary" id="atlasRepCancel">Cancel</button>' : "") + '<span class="ml-2" id="atlasRepMsg"></span></form></div></div>';
      }
      function values() {
        var f = pane.querySelector("#atlasRepForm"), v = {};
        ["name", "period", "schedule", "hour", "weekday", "monthday", "discord_channel", "emails", "from", "to"].forEach(function (k) { v[k] = f.elements[k].value; });
        v.sections = [].filter.call(f.querySelectorAll('[name=sections]'), function (x) { return x.checked; }).map(function (x) { return x.value; });
        v.formats = [].filter.call(f.querySelectorAll('[name=formats]'), function (x) { return x.checked; }).map(function (x) { return x.value; });
        v.enabled = f.elements.enabled.checked;
        return v;
      }
      function qsFor(v, fmt) {
        return "sections=" + v.sections.join(",") + "&period=" + v.period + (v.from ? "&from=" + v.from : "") + (v.to ? "&to=" + v.to : "") +
          "&format=" + (fmt || v.formats.join(",") || "pdf") + "&name=" + encodeURIComponent(v.name || "Export");
      }
      var preview = null;     // {v, fromForm}
      function showPreview(v, fromForm, mode) {
        preview = { v: v, fromForm: fromForm };
        var box = pane.querySelector("#atlasRepPreviewBox");
        box.innerHTML = '<div class="card mb-3 atlasPreviewCard"><div class="card-header d-flex align-items-center flex-wrap" style="gap:.5rem">' +
          '<strong>Preview: ' + esc(v.name || "Export") + "</strong>" +
          '<div class="btn-group btn-group-sm ml-2"><button class="btn btn-outline-primary' + (mode !== "pdf" ? " active" : "") + '" data-pv="tables">Tables</button>' +
          '<button class="btn btn-outline-primary' + (mode === "pdf" ? " active" : "") + '" data-pv="pdf">PDF</button></div>' +
          '<div class="ml-auto d-flex" style="gap:.4rem"><a class="btn btn-sm btn-primary" href="' + API + "reports/download?" + qsFor(v, "pdf") + '">Download PDF</a>' +
          '<a class="btn btn-sm btn-outline-primary" href="' + API + "reports/download?" + qsFor(v, "csv") + '">Download CSV</a>' +
          (fromForm ? '<button class="btn btn-sm btn-outline-success" data-pv="save">Save report</button>' : "") +
          '<button class="btn btn-sm btn-outline-secondary" data-pv="close">Close</button></div></div>' +
          '<div class="card-body" id="atlasPvBody"><p class="text-muted">Building the preview...</p></div></div>';
        var body = box.querySelector("#atlasPvBody");
        if (mode === "pdf") {
          body.innerHTML = '<iframe class="atlasPdfFrame" title="Report preview" src="' + API + "reports/download?" + qsFor(v, "pdf") + '&inline=1"></iframe>' +
            '<small class="text-muted">This is the PDF exactly as it will be downloaded or sent.</small>';
        } else {
          get(API + "reports/preview?" + qsFor(v) + "&rows=10000").then(function (d) {
            if (!d.success) { body.innerHTML = '<p class="text-danger">' + esc(d.error || "Could not build the preview.") + "</p>"; return; }
            body.innerHTML = '<p class="small text-muted mb-2">' + d.tables.length + (d.tables.length === 1 ? " table, " : " tables, ") + d.total_rows + " rows in total. Period for dated results: " + esc(d.period) +
              ". Each table is split into pages: pick a page number, or the rows per page.</p>" +
              '<div class="atlasPvToc">' + d.tables.map(function (t, i) { return '<a href="#" data-pv-jump="' + i + '">' + esc(t.title) + " <small>(" + t.total + ")</small></a>"; }).join("") + "</div>" +
              d.tables.map(function (t, i) {
                var num = {}; (t.numeric || []).forEach(function (n) { num[n] = true; });
                return '<div class="atlasPvTable" id="atlasPv' + i + '"><h5>' + esc(t.title) + ' <small class="text-muted">' + t.total + (t.total === 1 ? " row" : " rows") + "</small></h5>" +
                  (t.note ? '<p class="small text-muted mb-1">' + esc(t.note) + "</p>" : "") +
                  (t.rows.length ? '<div data-pv-paged="' + i + '"></div>' + (t.total > t.rows.length ? '<small class="text-muted">The preview holds the first ' + t.rows.length + " rows; the file has all " + t.total + ".</small>" : "")
                    : '<p class="text-muted">No data for this period.</p>') + "</div>";
              }).join("");
            d.tables.forEach(function (t, i) {
              var holder = body.querySelector('[data-pv-paged="' + i + '"]'); if (!holder) return;
              var num = {}; (t.numeric || []).forEach(function (n) { num[n] = true; });
              pagedTable(holder, t.headers.map(function (h, k) {
                return { key: k, label: h, num: !!num[k], html: function (r) { return esc(r[k]); } };
              }), t.rows, { per: 25, csvName: t.title, search: function (r, q) { return r.join(" ").toLowerCase().indexOf(q) >= 0; } });
            });
          });
        }
        box.scrollIntoView({ behavior: "smooth", block: "start" });
      }
      function render() {
        var rows = meta.reports;
        pane.innerHTML = '<p class="small text-muted">Choose the results you want, then download them now or save a report that runs on a schedule and is sent to a Discord channel and/or by email. ' +
          "Every run is kept here for download (the last 10 per report). Single tables can also be downloaded with the CSV button on each table.</p>" +
          form(editing) + '<div id="atlasRepPreviewBox"></div>' +
          section("Saved reports", rows.length ? table(["Name", "Results", "Formats", "When", "Sends to", "Last run", "Next run", ""], rows.map(function (r) {
            return ["<strong>" + esc(r.name) + "</strong>" + (r.enabled || r.schedule === "manual" ? "" : ' <span class="badge badge-secondary">off</span>'),
              '<small>' + r.sections.map(function (k) { var s = meta.sections.filter(function (x) { return x.key === k; })[0]; return esc(s ? s.label.split(" (")[0].split(":")[0] : k); }).join(", ") + "</small>",
              r.formats.join(" + ").toUpperCase(), esc(when2(r)),
              [r.discord_channel ? "Discord (" + esc(r.discord_channel) + ")" : "", r.emails ? esc(r.emails) : ""].filter(Boolean).join("<br>") || '<span class="text-muted">download only</span>',
              r.last_run_at ? stamp(r.last_run_at) + '<br><small class="text-muted">' + esc(r.last_status || "") + "</small>" : "-",
              r.next_run_at && r.schedule !== "manual" ? esc(when(r.next_run_at)) : "-",
              '<button class="btn btn-sm btn-primary" data-run="' + r.id + '">Run</button> <button class="btn btn-sm btn-outline-primary" data-prev="' + r.id + '">Preview</button> ' +
              '<button class="btn btn-sm btn-outline-primary" data-edit="' + r.id + '">Edit</button> ' +
              '<button class="btn btn-sm btn-outline-danger" data-del="' + r.id + '">Delete</button>'];
          })) : '<p class="text-muted">No saved reports yet.</p>') +
          section("Generated files", meta.runs.length ? table(["When", "Report", "How", "File", "#Size", "Result"], meta.runs.map(function (x) {
            return [stamp(x.created_at), esc(x.name || "-"), esc(x.trigger), x.stored ? '<a href="' + API + "reports/runs/" + x.id + '/file">' + esc(x.filename) + "</a>" : esc(x.filename) + ' <small class="text-muted">(too large to keep)</small>',
              Math.max(1, Math.round((x.size || 0) / 1024)) + " KB", '<small>' + esc(x.status || "") + "</small>"];
          })) : '<p class="text-muted">Nothing generated yet.</p>');
        pane.querySelectorAll('.atlasCard[data-title="Saved reports"] table, .atlasCard[data-title="Generated files"] table').forEach(function (t) { tableTools(t.parentNode, true); });
        var f = pane.querySelector("#atlasRepForm");
        pane.querySelector("#atlasRepSave").onclick = function () {
          f.querySelectorAll("[data-err]").forEach(function (e) { e.textContent = ""; });
          post(API + "reports" + (editing ? "/" + editing.id : ""), values()).then(function (r) {
            if (!r.success) { Object.keys(r.errors || {}).forEach(function (k) { var e = f.querySelector('[data-err="' + k + '"]'); if (e) e.textContent = r.errors[k]; });
              pane.querySelector("#atlasRepMsg").innerHTML = '<span class="text-danger">' + esc(r.error || "Fix the highlighted fields.") + "</span>"; return; }
            editing = null; load();
          });
        };
        pane.querySelector("#atlasRepNow").onclick = function () {
          var v = values();
          if (!v.sections.length) { pane.querySelector("#atlasRepMsg").innerHTML = '<span class="text-danger">Choose at least one kind of result.</span>'; return; }
          location.href = API + "reports/download?" + qsFor(v);
        };
        pane.querySelector("#atlasRepPreview").onclick = function () {
          var v = values();
          if (!v.sections.length) { pane.querySelector("#atlasRepMsg").innerHTML = '<span class="text-danger">Choose at least one kind of result.</span>'; return; }
          pane.querySelector("#atlasRepMsg").innerHTML = "";
          showPreview(v, true, "tables");
        };
        var cancel = pane.querySelector("#atlasRepCancel"); if (cancel) cancel.onclick = function () { editing = null; render(); };
      }
      pane.addEventListener("click", function (e) {
        var pv = e.target.closest("[data-pv],[data-pv-jump]");
        if (pv) {
          e.preventDefault();
          if (pv.hasAttribute("data-pv-jump")) { var t = pane.querySelector("#atlasPv" + pv.getAttribute("data-pv-jump")); if (t) t.scrollIntoView({ behavior: "smooth" }); return; }
          var what = pv.getAttribute("data-pv");
          if (what === "close") { pane.querySelector("#atlasRepPreviewBox").innerHTML = ""; preview = null; return; }
          if (what === "save") { pane.querySelector("#atlasRepSave").click(); return; }
          showPreview(preview.v, preview.fromForm, what);
          return;
        }
        var pr = e.target.closest("[data-prev]");
        if (pr) {
          var rep = meta.reports.filter(function (x) { return x.id === +pr.getAttribute("data-prev"); })[0];
          showPreview({ name: rep.name, sections: rep.sections, period: rep.period, formats: rep.formats, from: "", to: "" }, false, "tables");
          return;
        }
        var b = e.target.closest("[data-run],[data-edit],[data-del]"); if (!b) return;
        var id = +(b.getAttribute("data-run") || b.getAttribute("data-edit") || b.getAttribute("data-del"));
        var r = meta.reports.filter(function (x) { return x.id === id; })[0];
        if (b.hasAttribute("data-edit")) { editing = r; render(); window.scrollTo(0, 0); return; }
        if (b.hasAttribute("data-del")) { if (confirm("Delete the report '" + r.name + "' and its kept files?")) post(API + "reports/" + id + "/delete").then(load); return; }
        b.disabled = true; b.textContent = "Running...";
        post(API + "reports/" + id + "/run").then(function (x) { if (!x.success) alert(x.error || "The report failed."); load(); });
      });
      load();
    }

    document.addEventListener("click", function (e) {
      var a = e.target.closest(".atlasLookup"); if (!a) return;
      e.preventDefault();
      var uid = a.getAttribute("data-uid"), q = a.getAttribute("data-q");
      var go = function () { if (uid) window.atlasLookup.show(+uid); else window.atlasLookup.search(q); window.scrollTo(0, 0); };
      window.atlasTabs.open("lookup");
      var wait = setInterval(function () { if (window.atlasLookup) { clearInterval(wait); go(); } }, 30);
    });
    makeTabs("Overview", [
      { id: "players", label: "Users", load: players },
      { id: "geo", label: "Geolocation", load: geography },
      { id: "ips", label: "IP addresses", load: ipTab },
      { id: "lookup", label: "User lookup", load: lookupTab },
      { id: "compare", label: "Compare top N", load: compareTab },
      { id: "solves", label: "Solves &amp; timing", load: solvesTab },
      { id: "logins", label: "Logins", load: loginsTab },
      { id: "reports", label: "Reports", load: reportsTab }], {
      firstLoad: overviewTab,
      exportFor: { overview: ["summary", "challenges", "rankings"], players: ["users", "institutions"], geo: ["geolocation"],
                   ips: ["ips"], solves: ["challenges", "answers", "submissions"], logins: ["logins"] }
    });
    if (location.hash === "#map") window.atlasTabs.open("geo");
  }

  function style() {
    var st = document.createElement("style");
    st.textContent =
      ".atlasTabsBar{margin:-1rem 0 1rem}.atlasTabs .nav-link{font-weight:600}" +
      ".atlasPane.container-fluid{padding-top:.25rem}" +
      ".atlasKpis{display:grid;grid-template-columns:repeat(auto-fill,minmax(11rem,1fr));gap:.6rem;margin-bottom:1rem}" +
      ".atlasKpi{display:flex;flex-direction:column;padding:.7rem .9rem;border-radius:.7rem;background:#fff;border:1px solid #f0dcd0}" +
      ".atlasKpi span{font-size:.72rem;font-weight:700;text-transform:uppercase;letter-spacing:.04em;opacity:.65}" +
      ".atlasKpi strong{font-size:1.5rem;color:#001253;line-height:1.2}.atlasKpi small{opacity:.65}" +
      ".atlasBars{display:flex;flex-direction:column;gap:.3rem}.atlasBar{display:grid;grid-template-columns:minmax(8rem,14rem) 1fr 3rem;gap:.5rem;align-items:center;font-size:.88rem}" +
      ".atlasBarLabel{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.atlasBarTrack{height:.6rem;border-radius:1rem;background:rgba(0,18,83,.08);overflow:hidden}" +
      ".atlasBarTrack span{display:block;height:100%;background:linear-gradient(90deg,#ec672c,#fd841f);border-radius:1rem}.atlasBarValue{text-align:right;font-variant-numeric:tabular-nums}" +
      ".atlasCols{display:flex;align-items:flex-end;gap:2px;height:140px;padding-bottom:1.1rem}" +
      ".atlasCol{flex:1;height:100%;display:flex;flex-direction:column;justify-content:flex-end;position:relative;min-width:3px}" +
      ".atlasCol span{display:block;background:#ec672c;border-radius:2px 2px 0 0;min-height:1px}.atlasCol:hover span{background:#001253}" +
      ".atlasCol small{position:absolute;bottom:-1.1rem;left:50%;transform:translateX(-50%);font-size:.65rem;opacity:.6}" +
      ".atlasTableWrap{max-height:560px;overflow:auto}.atlasTable th{position:sticky;top:0;background:#fff5ef;z-index:1}" +
      ".atlasMap{background:#eef3f8;border-radius:.6rem;padding:.4rem}.atlasMap path:hover{stroke:#001253;stroke-width:.4}" +
      ".atlasMapLegend{display:flex;gap:3px;align-items:center;justify-content:flex-end;font-size:.75rem;margin-top:.3rem}.atlasMapLegend i{width:18px;height:10px;display:inline-block}" +
      ".atlasMapLegend span{margin:0 .3rem}" +
      ".atlasWeek{display:grid;grid-template-columns:2.4rem repeat(24,1fr);gap:2px;align-items:center}.atlasWeek i{display:block;height:14px;border-radius:2px}" +
      ".atlasWeek small{font-size:.68rem;opacity:.7}" +
      ".atlasSortable th[data-key]{cursor:pointer;user-select:none;white-space:nowrap}.atlasSortable th[data-key]:hover{color:#ec672c}" +
      ".atlasExportBar{position:absolute;right:15px;top:.35rem;display:flex;gap:.3rem;align-items:center}.atlasTabsBar{position:relative}" +
      ".atlasHBars{display:flex;flex-direction:column;gap:.45rem;max-height:430px;overflow:auto;padding-right:.3rem}" +
      ".atlasHBar{display:grid;grid-template-columns:minmax(9rem,38%) 1fr 4.2rem;gap:.6rem;align-items:center;font-size:.9rem}" +
      ".atlasHBarLabel{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.atlasHBarTrack{height:.8rem;border-radius:1rem;background:rgba(0,18,83,.07);overflow:hidden;display:flex}" +
      ".atlasHBarTrack span{display:block;height:100%;background:linear-gradient(90deg,#ec672c,#fd841f)}.atlasHBarValue{text-align:right;font-variant-numeric:tabular-nums;font-weight:600}" +
      ".atlasHBarSub{font-size:.75rem;opacity:.6;margin:-.35rem 0 .1rem}" +
      ".atlasHist{display:flex;align-items:flex-end;gap:6px;height:220px;padding:1.2rem .2rem 1.4rem}.atlasHistCol{flex:1;height:100%;display:flex;flex-direction:column;justify-content:flex-end;align-items:center;position:relative}" +
      ".atlasHistCol span{width:100%;background:#5470c6;border-radius:4px 4px 0 0;min-height:2px}.atlasHistCol b{font-size:.75rem;margin-bottom:.15rem}" +
      ".atlasHistCol small{position:absolute;bottom:-1.3rem;font-size:.72rem;opacity:.7}" +
      ".atlasMini{display:inline-block;width:70px;height:.45rem;background:rgba(0,18,83,.08);border-radius:1rem;overflow:hidden;vertical-align:middle}.atlasMini span{display:block;height:100%;background:#ec672c}" +
      ".atlasOriginal{margin:1.5rem 0}.atlasOriginal>summary{cursor:pointer;color:#6c757d;font-weight:600;margin-bottom:1rem}" +
      ".atlasRepSections{display:grid;grid-template-columns:repeat(auto-fill,minmax(19rem,1fr));gap:.2rem 1rem}" +
      ".atlasCard .atlasCsv{padding:0 .3rem;font-size:.8rem}.atlasCard:not(:has(table)) .atlasCsv{display:none}" +
      "@media print{.navbar,.atlasTabsBar,.atlasCsv,.atlasOriginal,footer,.jumbotron{display:none!important}.atlasTableWrap,.atlasHBars{max-height:none!important;overflow:visible!important}.card{break-inside:avoid}}" +
      ".atlasFilters{display:flex;flex-wrap:wrap;gap:.5rem;align-items:flex-end;margin:.2rem 0 .7rem;padding:.5rem .6rem;background:#fff8f4;border:1px solid #f0dcd0;border-radius:.5rem}" +
      ".atlasRadar{max-width:520px;display:block;margin:0 auto}.atlasCmpCard .atlasRadar{max-width:240px}" +
      ".atlasCmpLegend{display:flex;flex-wrap:wrap;gap:.35rem;align-items:center;margin:.2rem 0 .7rem}.atlasCmpKey{border:1px solid #d9dee7;background:#fff}" +
      ".atlasCmpKey i,.atlasDot{display:inline-block;width:.7rem;height:.7rem;border-radius:50%;margin-right:.35rem;vertical-align:-1px}.atlasCmpKey.off{opacity:.4;text-decoration:line-through}" +
      ".atlasCmpTable td.atlasBest{background:#e3f6ea;color:#14703d;font-weight:700}.atlasCmpTable tbody th{font-weight:600;white-space:nowrap}" +
      ".atlasCmpCards{display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:.8rem}.atlasCmpRank{font-size:1.25rem}" +
      ".atlasCmpStats{display:grid;grid-template-columns:1fr 1fr;gap:.15rem .6rem;font-size:.85rem}" +
      ".atlasPgBar{display:flex;flex-wrap:wrap;gap:.5rem;align-items:center;margin-bottom:.5rem}.atlasPgNav{display:flex;flex-wrap:wrap;gap:.6rem;align-items:center;margin-top:.4rem}" +
      ".atlasPager .page-link{min-width:2rem;text-align:center}.atlasPgJump{color:#6c757d}" +
      ".atlasFilters .atlasGo{white-space:nowrap}.atlasFHint{align-self:center;flex-basis:100%;margin-top:-.2rem}" +
      ".atlasRangeNote{background:#eef4ff;border:1px solid #d3e0fb;border-radius:.4rem;padding:.35rem .6rem;color:#1d3b74}" +
      ".atlasFilters label{display:flex;flex-direction:column;margin:0;font-size:.72rem;font-weight:700;text-transform:uppercase;letter-spacing:.03em;color:#6c757d}" +
      ".atlasFilters label input,.atlasFilters label select{min-width:9.5rem;font-weight:400;text-transform:none;letter-spacing:0}" +
      ".atlasPdfFrame{width:100%;height:78vh;border:1px solid #f0dcd0;border-radius:.4rem;background:#525659}" +
      ".atlasPvToc{display:flex;flex-wrap:wrap;gap:.3rem .8rem;margin-bottom:.8rem;font-size:.85rem}.atlasPvTable{margin-bottom:1.2rem}.atlasPvTable h5{color:#001253;margin-bottom:.3rem}" +
      ".atlasPreviewCard{border-color:#ec672c}.atlasSuggest{position:absolute;top:100%;left:7rem;z-index:20;min-width:260px;box-shadow:0 6px 18px rgba(0,0,0,.12)}";
    document.head.appendChild(st);
  }

  function usersPage() {
    if (path !== "/admin/users") return;
    var tableEl = document.querySelector("table"); if (!tableEl) return;
    var block = tableEl.closest(".row") || tableEl.closest(".table-responsive") || tableEl;
    var searchForm = document.querySelector("form.form-inline, form[method=GET]");
    var pager = document.querySelector(".pagination");
    get(API + "user-list?page=1").then(function (meta) {
      serverFiltered({ mount: (searchForm && searchForm.closest(".row")) || block, title: "Search all users",
        note: "registration dates, last seen, country, institution, status, across every page",
        endpoint: "user-list", fields: ["from", "to", "seen_from", "user", "country", "institution", "status", "kind"],
        extra: { labels: { from: "Registered from", to: "Registered to", kind: "Account type" },
          options: { country: (meta.countries || []).map(function (c) { return [c, c]; }),
            status: [["active", "Active (not banned or hidden)"], ["verified", "Email verified"], ["unverified", "Email not verified"], ["banned", "Banned"], ["hidden", "Hidden"]],
            kind: [["user", "Users"], ["admin", "Admins"]] } },
        hide: [block, pager && pager.closest("nav, .row") || pager, searchForm && searchForm.closest(".row")],
        headers: ["#ID", "Name", "Email", "Team", "Country", "Institution", "Registered", "Last seen", "Status"],
        row: function (u) {
          return ["" + u.id, '<a href="/admin/users/' + u.id + '">' + esc(u.name) + "</a>" + (u.type === "admin" ? ' <span class="badge badge-info">admin</span>' : ""),
            esc(u.email || ""), esc(u.team || "-"), u.country ? flag(u.country) + esc(u.country_name || u.country) : "-", esc(u.institution || "-"),
            esc(when(u.created)), esc(when(u.last_seen)),
            (u.verified ? '<span class="badge badge-success">verified</span> ' : "") + (u.banned ? '<span class="badge badge-danger">banned</span> ' : "") +
            (u.hidden ? '<span class="badge badge-secondary">hidden</span>' : "")];
        } });
    });
  }

  function start() {
    if (!/^\/admin\//.test(path) && !/^\/plugins\/atlas\/admin/.test(path)) return;
    style();
    submissionsPage();
    statisticsPage();
    usersPage();
    // every other table: after the platform's scripts have drawn their tables
    setTimeout(function () { tableTools(document); listTools(document.getElementById("notifications-list"), ".card"); }, 600);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
})();
