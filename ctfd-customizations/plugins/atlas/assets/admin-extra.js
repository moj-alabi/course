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
    return d.toLocaleString(undefined, { year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
  }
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
    return '<div class="card mb-3"><div class="card-header"><strong>' + esc(title) + "</strong>" +
      (note ? ' <small class="text-muted ml-2">' + esc(note) + "</small>" : "") + '</div><div class="card-body">' + body + "</div></div>";
  }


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
  function lookupLink(kind, value, label) {
    return '<a href="#lookup" class="atlasLookup" data-' + kind + '="' + esc(value) + '" title="Open in Player lookup">' + (label || esc(value)) + "</a>";
  }
  function loc(r) {
    if (r.private) return '<span class="text-muted">private network</span>';
    return r.country ? flag(r.country) + esc((r.city ? r.city + ", " : "") + (r.country_name || r.country)) : '<span class="text-muted">unknown</span>';
  }

  /* Turn the current page content into tab 1 and add more tabs. tabs: [{id, label, load(pane)}] */
  function makeTabs(firstLabel, tabs) {
    var jumbo = document.querySelector(".jumbotron");
    if (!jumbo) return;
    var parent = jumbo.parentNode, rest = [], n = jumbo.nextSibling;
    while (n) { rest.push(n); n = n.nextSibling; }
    var bar = document.createElement("div");
    bar.className = "container-fluid atlasTabsBar";
    var ul = '<ul class="nav nav-tabs atlasTabs" role="tablist"><li class="nav-item"><a class="nav-link active" href="#overview" data-tab="overview">' + esc(firstLabel) + "</a></li>" +
      tabs.map(function (t) { return '<li class="nav-item"><a class="nav-link" href="#' + t.id + '" data-tab="' + t.id + '">' + t.label + "</a></li>"; }).join("") + "</ul>";
    bar.innerHTML = ul;
    var first = document.createElement("div"); first.className = "atlasPane"; first.setAttribute("data-pane", "overview");
    rest.forEach(function (node) {
      if (node.nodeType === 1 && (node.tagName === "SCRIPT" || node.tagName === "STYLE")) return;
      first.appendChild(node);
    });
    parent.insertBefore(bar, jumbo.nextSibling);
    parent.insertBefore(first, bar.nextSibling);
    var panes = { overview: first }, loaded = {};
    var after = first;
    tabs.forEach(function (t) {
      var p = document.createElement("div"); p.className = "atlasPane container-fluid"; p.setAttribute("data-pane", t.id);
      p.style.display = "none"; p.innerHTML = '<p class="text-muted p-3">Loading...</p>';
      parent.insertBefore(p, after.nextSibling); after = p; panes[t.id] = p;
    });
    function open(id) {
      if (!panes[id]) id = "overview";
      Object.keys(panes).forEach(function (k) { panes[k].style.display = k === id ? "" : "none"; });
      bar.querySelectorAll(".nav-link").forEach(function (a) { a.classList.toggle("active", a.getAttribute("data-tab") === id); });
      var t = tabs.filter(function (x) { return x.id === id; })[0];
      if (t && !loaded[id]) { loaded[id] = true; t.load(panes[id]); }
      if (id === "overview") window.dispatchEvent(new Event("resize"));   // CTF's own charts
    }
    bar.addEventListener("click", function (e) {
      var a = e.target.closest("[data-tab]"); if (!a) return;
      e.preventDefault(); var id = a.getAttribute("data-tab");
      if (history.replaceState) history.replaceState(null, "", id === "overview" ? location.pathname + location.search : "#" + id);
      open(id);
    });
    open((location.hash || "").slice(1).split("?")[0] || "overview");
    var ctl = { open: open, reload: function (id) { loaded[id] = false; }, pane: function (id) { return panes[id]; } };
    window.atlasTabs = ctl;
    return ctl;
  }

  /* ------------------------------------------------------------------ Submissions */
  function submissionsPage() {
    var m = path.match(/^\/admin\/submissions(?:\/(correct|incorrect))?$/);
    if (!m) return;
    var type = m[1] || "";
    makeTabs("Final flags", [{ id: "questions", label: 'Question answers <span class="badge badge-pill badge-secondary" id="atlasQCount"></span>', load: function (pane) {
      var state = { type: type, q: "", page: 1 };
      pane.innerHTML =
        '<div class="row mb-2"><div class="col-md-12 d-flex flex-wrap align-items-center" style="gap:.5rem">' +
        '<div class="btn-group" role="group" id="atlasQType">' +
        ['', 'correct', 'incorrect'].map(function (t) { return '<button type="button" class="btn btn-sm btn-outline-primary" data-type="' + t + '">' + (t ? t.charAt(0).toUpperCase() + t.slice(1) : "All") + ' <span class="badge badge-light" data-count="' + (t || "all") + '"></span></button>'; }).join("") +
        '</div><input class="form-control form-control-sm" id="atlasQSearch" placeholder="Search user, challenge, question, answer or IP" style="max-width:380px">' +
        '<a class="btn btn-sm btn-outline-secondary ml-auto" id="atlasQCsv" href="#">Download CSV</a></div></div>' +
        '<p class="small text-muted">Answers to questions inside ATLAS challenges. Final flags are in the first tab. Points are shown for the answer that earned them.</p>' +
        '<div id="atlasQTable"></div><nav id="atlasQPages" class="mt-2"></nav>';
      var timer = null;
      pane.querySelector("#atlasQSearch").addEventListener("input", function (e) {
        clearTimeout(timer); timer = setTimeout(function () { state.q = e.target.value; state.page = 1; load(); }, 300);
      });
      pane.querySelector("#atlasQType").addEventListener("click", function (e) {
        var b = e.target.closest("[data-type]"); if (!b) return; state.type = b.getAttribute("data-type"); state.page = 1; load();
      });
      pane.querySelector("#atlasQPages").addEventListener("click", function (e) {
        var b = e.target.closest("[data-page]"); if (!b) return; e.preventDefault(); state.page = +b.getAttribute("data-page"); load();
      });
      function load() {
        var qs = "type=" + encodeURIComponent(state.type) + "&q=" + encodeURIComponent(state.q);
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
    get(API + "question-submissions?type=" + type + "&page=1").then(function (d) {
      var el = document.getElementById("atlasQCount"); if (el && d.success) el.textContent = d.total;
    });
  }

  /* ------------------------------------------------------------------ Statistics */
  function statisticsPage() {
    if (path !== "/admin/statistics") return;
    var geoCache = null;
    function geoData() { return geoCache || (geoCache = get(API + "stats/geo")); }

    function players(pane) {
      get(API + "stats/players").then(function (d) {
        var t = d.totals;
        pane.innerHTML = kpis([
          ["Players", t.players, t.teams !== null ? t.teams + " teams" : ""], ["Active today", t.active_24h, "last 24 hours"],
          ["Active this week", t.active_7d, t.active_30d + " in 30 days"], ["Solved a challenge", t.with_solves, t.with_answers + " answered questions"],
          ["Never played", t.never_played, "no flag or answer"], ["Verified email", t.verified, ""],
          ["Banned / hidden", t.banned + " / " + t.hidden, t.admins + " admins (not counted)"]]) +
          section("Registrations per day", columns(d.registrations.map(function (r) { return r.n; }), d.registrations.map(function (r) { return r.day; }), "Registrations"), "last 60 days, UTC") +
          '<div class="row"><div class="col-lg-6">' +
          section("Players by country (profile)", bars(d.countries.slice(0, 20), function (r) { return flag(r.code) + esc(r.name); }, function (r) { return r.n; }), "from the Country field") +
          '</div><div class="col-lg-6">' +
          section("Players by institution", bars(d.institutions.slice(0, 20), function (r) { return esc(r.name); }, function (r) { return r.n; }), "from the Affiliation field") +
          "</div></div>" +
          section("Newest players", table(["Player", "Country", "Institution", "Registered", "Last seen", "Status"], d.recent.map(function (u) {
            return [userLink(u.id, u.name), flag(u.country) + esc(u.country || "-"), esc(u.institution || "-"),
              esc(when(u.created)), esc(ago(u.last_seen)),
              (u.banned ? '<span class="badge badge-danger">banned</span> ' : "") + (u.hidden ? '<span class="badge badge-secondary">hidden</span> ' : "") +
              (u.verified ? '<span class="badge badge-success">verified</span>' : "")];
          })));
      });
    }

    function geography(pane) {
      geoData().then(function (d) {
        pane.innerHTML =
          '<p class="small text-muted">Where players connect from, worked out from their IP addresses (city database bundled with CTF), next to the country on their profile. ' +
          "Addresses on private networks (VPN, LAN) cannot be located" + (d.unknown_ips ? ": " + d.unknown_ips + " address(es) here" : "") + ".</p>" +
          '<div class="row"><div class="col-lg-7">' +
          section("Countries", table(["Country", "#Players (by IP)", "#Players (profile)", "#IP addresses", "#Logins", "#Failed logins"], d.countries.map(function (c) {
            return [flag(c.code) + esc(c.name || c.code), "" + c.ip_players, "" + c.profile_players, "" + c.ips, "" + c.logins, c.failed ? '<span class="text-danger">' + c.failed + "</span>" : "0"];
          }))) + '</div><div class="col-lg-5">' +
          section("Cities", table(["City", "#Players", "#IPs"], d.cities.slice(0, 60).map(function (c) {
            return [flag(c.country) + esc(c.city) + ' <small class="text-muted">' + esc(c.country_name || "") + "</small>", "" + c.players, "" + c.ips];
          }))) + "</div></div>" +
          section("Profile country differs from where they connect", table(["Player", "Profile says", "Seen from"], d.mismatch.map(function (m) {
            return [userLink(m.id, m.name), flag(m.profile) + esc(m.profile_name || m.profile), m.seen.map(function (c) { return flag(c) + esc(c); }).join(", ")];
          }), "Every located player connects from the country on their profile."), "can mean travel, a VPN, or a wrong profile");
      });
    }

    function map(pane) {
      Promise.all([geoData(), fetch("/plugins/atlas/assets/world.json").then(function (r) { return r.json(); })]).then(function (res) {
        var d = res[0], world = res[1], mode = "ip_players";
        pane.innerHTML = '<div class="d-flex flex-wrap align-items-center mb-2" style="gap:.75rem">' +
          '<div class="btn-group btn-group-sm" id="atlasMapMode"><button class="btn btn-outline-primary active" data-mode="ip_players">Players by IP location</button>' +
          '<button class="btn btn-outline-primary" data-mode="profile_players">Players by profile country</button>' +
          '<button class="btn btn-outline-primary" data-mode="logins">Logins</button></div>' +
          '<label class="mb-0 small"><input type="checkbox" id="atlasMapCities" checked> Show cities</label>' +
          '<span class="small text-muted ml-auto" id="atlasMapHover">Point at a country or city.</span></div>' +
          '<div class="atlasMap" id="atlasMapBox"></div><div class="atlasMapLegend" id="atlasMapLegend"></div>';
        var byCode = {}; d.countries.forEach(function (c) { byCode[c.code] = c; });
        function draw() {
          var max = 0; d.countries.forEach(function (c) { max = Math.max(max, c[mode] || 0); });
          var ramp = ["#f1ece9", "#ffd2bd", "#fda57c", "#ec672c", "#b8460f", "#001253"];
          function color(v) { if (!v) return ramp[0]; var r = v / (max || 1); return ramp[r > .8 ? 5 : r > .6 ? 4 : r > .4 ? 3 : r > .2 ? 2 : 1]; }
          var svg = '<svg viewBox="' + world.viewBox + '" width="100%" role="img" aria-label="World map">';
          Object.keys(world.countries).forEach(function (code) {
            var c = byCode[code], v = c ? (c[mode] || 0) : 0, w = world.countries[code];
            svg += '<path d="' + w.d + '" fill="' + color(v) + '" stroke="#fff" stroke-width=".15" data-code="' + code + '"><title>' +
              esc(w.n) + ": " + v + " " + (mode === "logins" ? "logins" : "players") + "</title></path>";
          });
          if (pane.querySelector("#atlasMapCities").checked) {
            var cmax = d.cities.reduce(function (m, c) { return Math.max(m, c.players || c.ips); }, 1);
            d.cities.forEach(function (c) {
              if (c.lat === null || c.lon === null) return;
              var r = 0.6 + 2.2 * Math.sqrt((c.players || c.ips) / cmax);
              svg += '<circle cx="' + (c.lon + 180) + '" cy="' + (84 - c.lat) + '" r="' + r.toFixed(2) + '" fill="#001253" fill-opacity=".75" stroke="#fff" stroke-width=".2"><title>' +
                esc(c.city + ", " + (c.country_name || c.country)) + ": " + c.players + " players, " + c.ips + " IPs</title></circle>";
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

    function ipTab(pane) {
      pane.innerHTML = '<div class="d-flex flex-wrap align-items-center mb-2" style="gap:.6rem">' +
        '<div class="btn-group btn-group-sm" id="atlasIpView"><button class="btn btn-outline-primary active" data-view="players">By player</button>' +
        '<button class="btn btn-outline-primary" data-view="ips">By address</button></div>' +
        '<input class="form-control form-control-sm" id="atlasIpQ" placeholder="Filter: player, IP, city or country" style="max-width:300px">' +
        '<select class="form-control form-control-sm" id="atlasIpCountry" style="max-width:220px"><option value="">All countries</option></select>' +
        '<label class="mb-0 small"><input type="checkbox" id="atlasIpShared"> Shared addresses only</label>' +
        '<label class="mb-0 small"><input type="checkbox" id="atlasIpPrivate"> Hide private addresses</label>' +
        '<small class="text-muted ml-auto">Click a column to sort. Click a player or address to see everything they did.</small></div>' +
        '<div id="atlasIpKpis"></div><div id="atlasIpBody"><p class="text-muted">Loading...</p></div>';
      var data = null, view = "players";
      function draw() {
        if (!data) return;
        var q = pane.querySelector("#atlasIpQ").value.trim().toLowerCase(), ctry = pane.querySelector("#atlasIpCountry").value;
        var shared = pane.querySelector("#atlasIpShared").checked, hidePriv = pane.querySelector("#atlasIpPrivate").checked;
        var body = pane.querySelector("#atlasIpBody");
        if (view === "ips") {
          var rows = data.rows.filter(function (r) {
            if (shared && (r.accounts.length < 2 || r.private)) return false;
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
            if (ctry && p.countries.indexOf(ctry) < 0) return false;
            if (q && (p.name + " " + p.ips.join(" ") + " " + p.shared_with.map(function (a) { return a.name; }).join(" ")).toLowerCase().indexOf(q) < 0) return false;
            return true;
          }).map(function (p) {
            p.shown_ips = p.ips.filter(function (ip) { return !(hidePriv && byIp[ip] && byIp[ip].private); });
            p.n_shared = p.shared_with.length; return p;
          });
          sortable(body, [
            { key: "name", label: "Player", html: function (p) { return lookupLink("uid", p.id, "<strong>" + esc(p.name) + "</strong>"); } },
            { key: "ip_count", label: "Addresses", num: true },
            { key: "ips", label: "IP addresses (where)", sort: function (p) { return p.shown_ips[0] || ""; }, html: function (p) {
              return p.shown_ips.slice(0, 6).map(function (ip) { var r = byIp[ip] || {}; return lookupLink("q", ip, "<code>" + esc(ip) + "</code>") + " " + (r.country ? flag(r.country) : ""); }).join("<br>") +
                (p.shown_ips.length > 6 ? '<br><small class="text-muted">+' + (p.shown_ips.length - 6) + " more</small>" : ""); } },
            { key: "countries", label: "Countries", sort: function (p) { return p.countries.join(","); }, html: function (p) { return p.countries.map(function (c) { return flag(c) + esc(c); }).join(" "); } },
            { key: "n_shared", label: "Shares an address with", num: true, html: function (p) {
              return p.shared_with.length ? '<span class="badge badge-warning">' + p.shared_with.length + "</span> " + p.shared_with.map(function (a) { return lookupLink("uid", a.id, esc(a.name)); }).join(", ") : "-"; } },
            { key: "last", label: "Last seen", html: function (p) { return '<span title="' + esc(when(p.last)) + '">' + esc(ago(p.last)) + "</span>"; } }
          ], players, { key: "last", dir: -1, footer: function (n) { return n + " players"; } });
        }
      }
      get(API + "stats/ips").then(function (d) {
        data = d;
        pane.querySelector("#atlasIpKpis").innerHTML = kpis([["IP addresses", d.total, ""], ["Players with addresses", d.players.length, ""],
          ["Shared by 2+ accounts", d.shared, "public addresses only; VPN and LAN addresses are left out"]]);
        var cs = {}; d.rows.forEach(function (r) { if (r.country) cs[r.country] = r.country_name || r.country; });
        pane.querySelector("#atlasIpCountry").innerHTML = '<option value="">All countries</option>' +
          Object.keys(cs).sort(function (a, b) { return cs[a].localeCompare(cs[b]); }).map(function (c) { return '<option value="' + c + '">' + flag(c) + esc(cs[c]) + "</option>"; }).join("");
        draw();
      });
      var timer = null;
      pane.querySelector("#atlasIpQ").addEventListener("input", function () { clearTimeout(timer); timer = setTimeout(draw, 200); });
      ["#atlasIpCountry", "#atlasIpShared", "#atlasIpPrivate"].forEach(function (sel) { pane.querySelector(sel).addEventListener("change", draw); });
      pane.querySelector("#atlasIpView").addEventListener("click", function (e) {
        var b = e.target.closest("[data-view]"); if (!b) return; view = b.getAttribute("data-view");
        pane.querySelectorAll("#atlasIpView .btn").forEach(function (x) { x.classList.toggle("active", x === b); }); draw();
      });
    }

    /* Player lookup: search a name, email or IP; see the account, its addresses and everything it did. */
    function lookupTab(pane) {
      pane.innerHTML = '<div class="d-flex flex-wrap align-items-center mb-2" style="gap:.6rem">' +
        '<input class="form-control" id="atlasLkQ" placeholder="Player name, email, institution or IP address (or its start, e.g. 102.89.)" style="max-width:520px" autocomplete="off">' +
        '<button class="btn btn-primary btn-sm" id="atlasLkGo">Search</button></div>' +
        '<div id="atlasLkResults"></div><div id="atlasLkDetail"></div>';
      var input = pane.querySelector("#atlasLkQ");
      function search(q) {
        input.value = q;
        pane.querySelector("#atlasLkDetail").innerHTML = "";
        get(API + "stats/lookup?q=" + encodeURIComponent(q)).then(function (d) {
          var res = pane.querySelector("#atlasLkResults");
          if (!d.users.length) { res.innerHTML = '<p class="text-muted">No player matches "' + esc(q) + '".</p>'; return; }
          if (d.users.length === 1 && !d.by_ip) { res.innerHTML = ""; show(d.users[0].id); return; }
          res.innerHTML = section(d.by_ip ? "Accounts that used " + q : "Players matching " + q,
            '<div class="list-group">' + d.users.map(function (u) {
              return '<button type="button" class="list-group-item list-group-item-action py-2" data-uid="' + u.id + '"><strong>' + esc(u.name) + "</strong> " +
                '<small class="text-muted">' + esc(u.email || "") + (u.institution ? " &middot; " + esc(u.institution) : "") + "</small> " + flag(u.country) +
                (u.admin ? ' <span class="badge badge-info">admin</span>' : "") + (u.banned ? ' <span class="badge badge-danger">banned</span>' : "") +
                (u.hidden ? ' <span class="badge badge-secondary">hidden</span>' : "") + "</button>";
            }).join("") + "</div>", d.users.length + " found");
        });
      }
      function show(uid) {
        var box = pane.querySelector("#atlasLkDetail");
        box.innerHTML = '<p class="text-muted">Loading...</p>';
        get(API + "stats/player/" + uid).then(function (d) {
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
            kpis([["Score", u.score, "points"], ["IP addresses", d.addresses.length, d.countries.length + (d.countries.length === 1 ? " country" : " countries")],
              ["Logins", (c.login || 0) + (c.registered || 0), (c.visit || 0) + " visits"], ["Failed logins", c["failed login"] || 0, ""],
              ["Final flags", c["final flag"] || 0, (c["wrong flag"] || 0) + " wrong"], ["Answers", c.answer || 0, (c["wrong answer"] || 0) + " wrong"],
              ["Shares addresses with", d.shared_with.length, d.shared_with.slice(0, 3).join(", ")]]) +
            '<div class="row"><div class="col-xl-6">' + section("Logins and visits", '<div id="atlasLkCal"></div>', "dotted = filled in from activity") +
            '</div><div class="col-xl-6">' + section("Days active", '<div id="atlasLkAct"></div>', "flags, answers, hints") + "</div></div>" +
            section("IP addresses", '<div id="atlasLkIps"></div>', "click a column to sort") +
            section("Activity", '<div class="d-flex flex-wrap mb-2" style="gap:.4rem" id="atlasLkKinds">' +
              '<button class="btn btn-sm btn-outline-primary active" data-kind="">All (' + d.feed_total + ")</button>" +
              kinds.map(function (k) { return '<button class="btn btn-sm btn-outline-primary" data-kind="' + esc(k) + '">' + esc(k) + " (" + c[k] + ")</button>"; }).join("") +
              '<input class="form-control form-control-sm" id="atlasLkFeedQ" placeholder="Filter by challenge, IP or text" style="max-width:260px"></div><div id="atlasLkFeed"></div>',
              d.feed_total > d.feed.length ? "latest " + d.feed.length + " of " + d.feed_total : "newest first");
          window.atlasHeatmap(box.querySelector("#atlasLkCal"), d.calendar, { noun: "login or visit", nouns: "logins and visits" });
          window.atlasHeatmap(box.querySelector("#atlasLkAct"), d.activity, { noun: "action", nouns: "actions", colors: ["#ebedf0", "#c6e9d2", "#7fd19c", "#2e9e5b", "#1b6b3c"] });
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
            var fq = box.querySelector("#atlasLkFeedQ").value.trim().toLowerCase();
            var rows = d.feed.filter(function (f) {
              return (!kind || f.kind === kind) && (!fq || (f.text + " " + (f.ip || "") + " " + (f.where || "") + " " + (f.extra || "")).toLowerCase().indexOf(fq) >= 0);
            });
            sortable(box.querySelector("#atlasLkFeed"), [
              { key: "date", label: "When", html: function (f) { return '<span title="' + esc(f.date) + ' UTC">' + esc(when(f.date)) + "</span>"; } },
              { key: "kind", label: "What", html: function (f) { return '<span class="badge badge-' + (badge[f.kind] || "secondary") + '">' + esc(f.kind) + "</span>"; } },
              { key: "text", label: "Details", html: function (f) { return esc(f.text) + (f.extra ? ' <small class="text-muted"><code>' + esc(f.extra) + "</code></small>" : ""); } },
              { key: "ip", label: "IP address", html: function (f) { return f.ip ? lookupLink("q", f.ip, "<code>" + esc(f.ip) + "</code>") : "-"; } },
              { key: "where", label: "Location", html: function (f) { return esc(f.where || "-"); } }
            ], rows, { key: "date", dir: -1, empty: "No activity matches.", footer: function (n) { return n + " events"; } });
          }
          box.querySelector("#atlasLkKinds").addEventListener("click", function (e) {
            var b = e.target.closest("[data-kind]"); if (!b) return; kind = b.getAttribute("data-kind");
            box.querySelectorAll("#atlasLkKinds [data-kind]").forEach(function (x) { x.classList.toggle("active", x === b); }); feed();
          });
          var t2 = null;
          box.querySelector("#atlasLkFeedQ").addEventListener("input", function () { clearTimeout(t2); t2 = setTimeout(feed, 200); });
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

    function solvesTab(pane) {
      get(API + "stats/solves").then(function (d) {
        var hours = []; for (var h = 0; h < 24; h++) hours.push((h < 10 ? "0" : "") + h);
        pane.innerHTML = kpis([["Solves", d.total, "final flags, players only"], ["Challenges", d.challenges.length, d.challenges.filter(function (c) { return c.solves; }).length + " solved at least once"]]) +
          section("Solves calendar", '<div class="btn-group btn-group-sm mb-2" id="atlasSolveCalMode">' +
            '<button class="btn btn-outline-primary active" data-mode="flags">Final flags</button>' +
            '<button class="btn btn-outline-primary" data-mode="answers">Questions answered</button>' +
            '<button class="btn btn-outline-primary" data-mode="both">Both</button></div><div id="atlasSolveCal"></div>', "players only, UTC days") +
          '<div class="row"><div class="col-lg-6">' + section("Solves per day", columns(d.by_day.map(function (r) { return r.n; }), d.by_day.map(function (r) { return r.day; }), "Solves per day"), "last 30 days, UTC") +
          '</div><div class="col-lg-6">' + section("Solves by hour of day", columns(d.by_hour, hours, "Solves by hour"), "UTC") + "</div></div>" +
          section("Per challenge", table(["Challenge", "Category", "#Solves", "#Opened", "#Solve rate", "First blood", "#Average", "#Median", "#Fastest", "#Wrong flags", "#Answers right / wrong"],
            d.challenges.map(function (c) {
              return ['<a href="/admin/challenges/' + c.id + '">' + esc(c.name) + "</a>" + (c.state !== "visible" ? ' <span class="badge badge-secondary">' + esc(c.state) + "</span>" : ""),
                esc(c.category), "" + c.solves, "" + c.opened, c.solve_rate === null ? "N/A" : c.solve_rate + "%",
                c.first_blood ? userLink(c.first_blood.user_id, c.first_blood.user) + ' <small class="text-muted">' + esc(when(c.first_blood.date)) + "</small>" : "-",
                dur(c.avg_seconds), dur(c.median_seconds), dur(c.fastest_seconds), "" + c.wrong_flags,
                c.questions ? c.answers_right + " / " + c.answers_wrong : "N/A"];
            })), "time = from first opening the challenge to the final flag") +
          section("Latest solves", table(["When", "Player", "Challenge", "#Time taken"], d.recent.map(function (r) {
            return [esc(when(r.date)), lookupLink("uid", r.user_id, esc(r.user)), esc(r.challenge), dur(r.seconds)];
          })));
        function cal(mode) {
          var days = mode === "flags" ? d.calendar_flags : mode === "answers" ? d.calendar_answers :
            d.calendar_flags.map(function (x, i) { return { day: x.day, n: x.n + d.calendar_answers[i].n }; });
          var nouns = mode === "flags" ? ["final flag", "final flags"] : mode === "answers" ? ["question answered", "questions answered"] : ["flag or answer", "flags and answers"];
          window.atlasHeatmap(pane.querySelector("#atlasSolveCal"), days, { noun: nouns[0], nouns: nouns[1],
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
        '<strong id="atlasLoginWho">All players</strong>' +
        '<input class="form-control form-control-sm" id="atlasLoginUser" placeholder="Show one player: type a name or email" style="max-width:320px" autocomplete="off">' +
        '<button class="btn btn-sm btn-outline-secondary" id="atlasLoginAll" style="display:none">Back to all players</button>' +
        '<div class="list-group atlasSuggest" id="atlasLoginSuggest"></div></div><div id="atlasLoginBody"><p class="text-muted">Loading...</p></div>';
      var timer = null;
      function load(uid) {
        get(API + "stats/logins" + (uid ? "?user_id=" + uid : "")).then(function (d) {
          pane.querySelector("#atlasLoginWho").innerHTML = d.user ? userLink(d.user.id, d.user.name) : "All players";
          pane.querySelector("#atlasLoginAll").style.display = d.user ? "" : "none";
          var t = d.totals, days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
          var wmax = 1; d.week_hours.forEach(function (row) { row.forEach(function (v) { wmax = Math.max(wmax, v); }); });
          var grid = '<div class="atlasWeek"><div></div>' + [0, 3, 6, 9, 12, 15, 18, 21].map(function (h) { return '<small style="grid-column:span 3">' + (h < 10 ? "0" : "") + h + ":00</small>"; }).join("") +
            d.week_hours.map(function (row, i) {
              return "<small>" + days[i] + "</small>" + row.map(function (v, h) {
                return '<i title="' + days[i] + " " + (h < 10 ? "0" : "") + h + ":00 UTC: " + v + ' logins" style="background:rgba(236,103,44,' + (v ? 0.15 + 0.85 * v / wmax : 0.06) + ')"></i>';
              }).join("");
            }).join("") + "</div>";
          pane.querySelector("#atlasLoginBody").innerHTML = kpis([["Online today", t.online_24h, "players who logged in or came back"], ["Logins today", t.logins_24h, "last 24 hours"], ["Logins this week", t.logins_7d, t.users_7d + " different players"],
            ["Logins in 30 days", t.logins_30d, ""], ["Failed logins", t.failed_24h, t.failed_7d + " this week"], ["Registrations", t.registrations_30d, "last 30 days"], ["Visits this week", t.visits_7d, "still logged in from before"]]) +
            section("Logins and visits", '<div id="atlasLoginCal"></div>', "a visit = first use of the site on a day while still logged in (sessions last 7 days); dotted = filled in from activity" + (d.since ? "; recorded since " + when(d.since) : "")) +
            '<div class="row"><div class="col-lg-7">' + section("When people log in", grid, "day of week and hour, UTC") +
            '</div><div class="col-lg-5">' + section("Failed logins by address (30 days)", table(["IP address", "#Tries"], d.failed_ips.map(function (r) {
              return ["<code>" + esc(r.ip) + "</code> " + flag(r.country), "" + r.n]; }), "No failed logins.")) +
            section("Failed logins by name tried (30 days)", table(["Name", "#Tries"], d.failed_names.map(function (r) { return [esc(r.name || "(blank)"), "" + r.n]; }), "No failed logins.")) + "</div></div>" +
            section("Latest logins", table(["When", "What", "Player", "IP address", "Location", "Browser"], d.recent.map(function (r) {
              var k = r.kind === "failed" ? '<span class="badge badge-danger">failed</span>' : r.kind === "register" ? '<span class="badge badge-info">registered</span>' :
                r.kind === "visit" ? '<span class="badge badge-light">visit</span>' : '<span class="badge badge-success">login</span>';
              return [esc(when(r.date)), k, r.user_id ? lookupLink("uid", r.user_id, esc(r.name)) : esc(r.name || "-"), r.ip ? lookupLink("q", r.ip, "<code>" + esc(r.ip) + "</code>") : "-",
                r.country ? flag(r.country) + esc((r.city ? r.city + ", " : "") + (r.country_name || r.country)) : '<span class="text-muted">-</span>',
                '<small class="text-muted">' + esc(r.browser) + "</small>"];
            })));
          if (window.atlasHeatmap) window.atlasHeatmap(pane.querySelector("#atlasLoginCal"), d.calendar, { noun: "login or visit", nouns: "logins and visits" });
        });
      }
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
      pane.querySelector("#atlasLoginAll").addEventListener("click", function () { load(null); });
      var m = location.search.match(/[?&]user_id=(\d+)/);
      load(m ? +m[1] : null);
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
      { id: "players", label: "Players", load: players },
      { id: "geo", label: "Geolocation", load: geography },
      { id: "map", label: "Map", load: map },
      { id: "ips", label: "IP addresses", load: ipTab },
      { id: "lookup", label: "Player lookup", load: lookupTab },
      { id: "solves", label: "Solves &amp; timing", load: solvesTab },
      { id: "logins", label: "Logins", load: loginsTab }]);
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
      ".atlasSuggest{position:absolute;top:100%;left:7rem;z-index:20;min-width:260px;box-shadow:0 6px 18px rgba(0,0,0,.12)}";
    document.head.appendChild(st);
  }

  function start() {
    if (!/^\/admin\/(submissions|statistics)/.test(path)) return;
    style();
    submissionsPage();
    statisticsPage();
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
})();
