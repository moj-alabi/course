// Fills the template dropdown from the hypervisor and mirrors the choice into hidden inputs.
CTFd.plugin.run(function () {
  var sel = document.getElementById("lab-template");
  if (!sel) return;
  var msg = document.getElementById("lab-template-msg");
  var saved = { vmid: sel.dataset.vmid, type: sel.dataset.type, node: sel.dataset.node, name: sel.dataset.name };
  // Set "Operating system" (Linux or Windows) from the template name.
  function guessOs(name) {
    var box = document.getElementById("lab-os-label");
    if (!box || !name) return;
    box.value = /win/i.test(name) ? "Windows" : "Linux";
  }
  function set(t) {
    document.getElementById("lab-guest-type").value = t ? t.type : "";
    document.getElementById("lab-template-node").value = t ? t.node : "";
    document.getElementById("lab-template-vmid").value = t ? t.vmid : "";
    document.getElementById("lab-template-name").value = t ? t.name : "";
  }
  function label(t) { return (t.type === "lxc" ? "LXC" : "VM") + " | " + t.name + " (id " + t.vmid + ", " + t.node + ")"; }
  fetch("/plugins/atlas/admin/templates", { credentials: "same-origin" })
    .then(function (r) { return r.json(); })
    .then(function (data) {
      var list = data.templates || [];
      sel.innerHTML = "";
      var ph = document.createElement("option");
      ph.value = ""; ph.textContent = list.length ? "Select a template..." : "No templates found";
      sel.appendChild(ph);
      var matched = false;
      list.forEach(function (t, i) {
        var o = document.createElement("option");
        o.value = String(i); o.textContent = label(t);
        if (saved.vmid && String(t.vmid) === String(saved.vmid) && t.type === saved.type) { o.selected = true; matched = true; set(t); }
        sel.appendChild(o);
      });
      if (saved.vmid && !matched) {
        // Keep the saved choice even if the hypervisor is unreachable right now.
        var o = document.createElement("option");
        o.value = "saved"; o.selected = true;
        o.textContent = "(saved) " + (saved.name || "template") + " (id " + saved.vmid + ")";
        sel.appendChild(o);
      }
      if (!data.success) { msg.className = "form-text text-danger"; msg.textContent = data.error || "Could not list templates."; }
      sel.addEventListener("change", function () {
        if (sel.value === "saved" || sel.value === "") { if (sel.value === "") set(null); return; }
        var t = list[parseInt(sel.value, 10)];
        set(t);
        guessOs(t && t.name);
      });
    })
    .catch(function () {
      sel.innerHTML = "<option value=''>Could not load templates</option>";
      msg.className = "form-text text-danger"; msg.textContent = "Could not reach the server.";
    });
});

// ---------------------------------------------------------------- questions editor
CTFd.plugin.run(function () {
  var root = document.getElementById("lf-questions");
  if (!root) return;
  var cid = root.dataset.challengeId, BASE = "/plugins/atlas/admin/questions/";
  var nonce = (window.init && window.init.csrfNonce) || (CTFd.config && CTFd.config.csrfNonce);
  var list = document.getElementById("lf-list"), form = document.getElementById("lf-form");
  var QS = [], editing = null;
  // keep the editor's fields out of the challenge form (its Save button and Enter key)
  root.querySelectorAll("input, select, textarea, button").forEach(function (el) { el.setAttribute("form", "lf-noform"); });
  var LABEL = { choice: "Multiple choice", multi: "Tick all that apply", text: "Answer / flag" };
  function esc(s) { var d = document.createElement("div"); d.textContent = s == null ? "" : String(s); return d.innerHTML; }
  function call(method, url, body) {
    return fetch(url, { method: method, credentials: "same-origin", headers: { "Content-Type": "application/json", "CSRF-Token": nonce },
      body: body ? JSON.stringify(body) : undefined }).then(function (r) { return r.json(); });
  }
  function load() {
    call("GET", BASE + cid).then(function (d) { QS = d.questions || []; HINTS = d.hints || []; render(); });
  }
  function render() {
    if (!QS.length) { list.innerHTML = '<p class="text-muted mb-0">No questions yet. Students only see the flag box.</p>'; return; }
    list.innerHTML = QS.map(function (q, i) {
      var detail = q.kind === "text" ? "Accepts: " + q.accepted.map(esc).join(", ") + (q.case_sensitive ? " (case-sensitive)" : "")
        : q.options.map(function (o, j) { return (q.correct.indexOf(j) >= 0 ? "<strong>&#10003; " : "") + esc(o) + (q.correct.indexOf(j) >= 0 ? "</strong>" : ""); }).join(" &middot; ");
      return '<div class="border rounded p-2 mb-2"><div class="d-flex align-items-center">' +
        '<strong class="mr-2">Q' + (i + 1) + '</strong><span class="badge badge-light mr-2">' + LABEL[q.kind] + '</span>' +
        '<span class="mr-2">' + q.points + ' pts</span><small class="text-muted">solved by ' + q.solved_by + '</small>' +
        '<span class="ml-auto">' +
        '<button type="button" class="btn btn-sm btn-outline-secondary" data-up="' + i + '"' + (i === 0 ? " disabled" : "") + ' title="Move up">&uarr;</button> ' +
        '<button type="button" class="btn btn-sm btn-outline-secondary" data-down="' + i + '"' + (i === QS.length - 1 ? " disabled" : "") + ' title="Move down">&darr;</button> ' +
        '<button type="button" class="btn btn-sm btn-outline-primary" data-edit="' + i + '">Edit</button> ' +
        '<button type="button" class="btn btn-sm btn-outline-danger" data-del="' + i + '">Delete</button></span></div>' +
        '<div class="mt-1" style="white-space:pre-wrap">' + esc(q.prompt) + '</div><small class="text-muted">' + detail + '</small>' +
        ((q.hint_ids || []).length ? '<div><small class="text-muted">Hints: ' + HINTS.filter(function (h) { return q.hint_ids.indexOf(h.id) >= 0; }).map(function (h) { return "Hint " + h.number + (h.cost ? " (-" + h.cost + ")" : ""); }).join(", ") + '</small></div>' : '') + '</div>';
    }).join("");
  }
  function optRow(text, checked) {
    var kind = document.getElementById("lf-kind").value;
    var div = document.createElement("div"); div.className = "input-group input-group-sm mb-1 lf-opt-row";
    div.innerHTML = '<div class="input-group-prepend"><div class="input-group-text"><input type="' + (kind === "multi" ? "checkbox" : "radio") +
      '" name="lf-right" title="Right answer"></div></div><input type="text" class="form-control" maxlength="300" placeholder="Option text">' +
      '<div class="input-group-append"><button type="button" class="btn btn-outline-secondary" title="Remove">&times;</button></div>';
    div.querySelectorAll("input, button").forEach(function (el) { el.setAttribute("form", "lf-noform"); });
    div.querySelector('input[type="text"]').value = text || "";
    div.querySelector('input[name="lf-right"]').checked = !!checked;
    div.querySelector("button").onclick = function () { div.remove(); };
    return div;
  }
  function showKind() {
    var kind = document.getElementById("lf-kind").value, opts = document.getElementById("lf-opts");
    document.getElementById("lf-opts-wrap").style.display = kind === "text" ? "none" : "";
    document.getElementById("lf-text-wrap").style.display = kind === "text" ? "" : "none";
    document.getElementById("lf-opts-help").textContent = kind === "multi" ? "Tick every right answer." : "Mark the one right answer.";
    // switch radio <-> checkbox, keeping the texts and marks
    var rows = Array.prototype.map.call(opts.querySelectorAll(".lf-opt-row"), function (r) {
      return [r.querySelector('input[type="text"]').value, r.querySelector('input[name="lf-right"]').checked]; });
    opts.innerHTML = "";
    if (!rows.length) rows = [["", false], ["", false], ["", false], ["", false]];
    rows.forEach(function (r) { opts.appendChild(optRow(r[0], r[1])); });
  }
  var HINTS = [];
  function renderHintPicker(q) {
    var box = document.getElementById("lf-hints");
    if (!HINTS.length) { box.innerHTML = '<small class="text-muted">This challenge has no hints yet.</small>'; return; }
    var owner = {};
    QS.forEach(function (x, i) { (x.hint_ids || []).forEach(function (h) { owner[h] = { id: x.id, n: i + 1 }; }); });
    box.innerHTML = HINTS.map(function (h) {
      var o = owner[h.id], mine = q && o && o.id === q.id;
      return '<div class="form-check"><input class="form-check-input lf-hint-pick" type="checkbox" form="lf-noform" id="lf-h' + h.id + '" value="' + h.id + '"' + (mine ? " checked" : "") + '>' +
        '<label class="form-check-label" for="lf-h' + h.id + '">Hint ' + h.number + (h.cost ? ' (costs ' + h.cost + ')' : ' (free)') +
        (h.preview ? ' <small class="text-muted">' + esc(h.preview) + '</small>' : '') +
        (o && !mine ? ' <span class="badge badge-warning">now in Q' + o.n + '; ticking moves it here</span>' : '') + '</label></div>';
    }).join("");
  }
  function open(q) {
    editing = q || null;
    document.getElementById("lf-err").textContent = "";
    document.getElementById("lf-kind").value = q ? q.kind : "choice";
    document.getElementById("lf-points").value = q ? q.points : 10;
    document.getElementById("lf-prompt").value = q ? q.prompt : "";
    document.getElementById("lf-accepted").value = q && q.accepted ? q.accepted.join("\n") : "";
    document.getElementById("lf-case").checked = !!(q && q.case_sensitive);
    var opts = document.getElementById("lf-opts"); opts.innerHTML = "";
    (q && q.options && q.options.length ? q.options : []).forEach(function (o, j) { opts.appendChild(optRow(o, q.correct.indexOf(j) >= 0)); });
    renderHintPicker(q);
    showKind();
    form.style.display = ""; document.getElementById("lf-prompt").focus();
  }
  document.getElementById("lf-kind").onchange = showKind;
  document.getElementById("lf-opt-add").onclick = function () {
    var opts = document.getElementById("lf-opts");
    if (opts.querySelectorAll(".lf-opt-row").length < 10) opts.appendChild(optRow("", false));
  };
  document.getElementById("lf-add").onclick = function () { open(null); };
  document.getElementById("lf-cancel").onclick = function () { form.style.display = "none"; editing = null; };
  document.getElementById("lf-save").onclick = function () {
    var kind = document.getElementById("lf-kind").value, body = { kind: kind,
      prompt: document.getElementById("lf-prompt").value, points: document.getElementById("lf-points").value };
    if (kind === "text") {
      body.accepted = document.getElementById("lf-accepted").value.split("\n");
      body.case_sensitive = document.getElementById("lf-case").checked;
    } else {
      var rows = Array.prototype.filter.call(document.querySelectorAll("#lf-opts .lf-opt-row"), function (r) { return r.querySelector('input[type="text"]').value.trim(); });
      body.options = rows.map(function (r) { return r.querySelector('input[type="text"]').value; });
      body.correct = rows.map(function (r, j) { return r.querySelector('input[name="lf-right"]').checked ? j : -1; }).filter(function (j) { return j >= 0; });
    }
    body.hint_ids = Array.prototype.map.call(document.querySelectorAll("#lf-hints .lf-hint-pick:checked"), function (c) { return +c.value; });
    var url = editing ? "/plugins/atlas/admin/questions/q/" + editing.id : BASE + cid;
    call("POST", url, body).then(function (r) {
      if (!r.success) { document.getElementById("lf-err").textContent = r.error || "Could not save."; return; }
      form.style.display = "none"; editing = null; load();
    });
  };
  list.addEventListener("click", function (e) {
    var t = e.target, i;
    if ((i = t.getAttribute("data-edit")) !== null) { open(QS[+i]); return; }
    if ((i = t.getAttribute("data-del")) !== null) {
      var q = QS[+i];
      if (!confirm("Delete Q" + (+i + 1) + "?" + (q.solved_by ? "\n\nThe points " + q.solved_by + " student(s) earned for it are removed too." : ""))) return;
      call("POST", "/plugins/atlas/admin/questions/q/" + q.id + "/delete").then(load); return;
    }
    var up = t.getAttribute("data-up"), down = t.getAttribute("data-down");
    if (up !== null || down !== null) {
      var a = +(up !== null ? up : down), b = up !== null ? a - 1 : a + 1, ids = QS.map(function (q) { return q.id; });
      var tmp = ids[a]; ids[a] = ids[b]; ids[b] = tmp;
      call("POST", BASE + cid + "/order", { ids: ids }).then(load);
    }
  });
  load();
});

// ---- Tabs for the challenge edit form (see update.html)
CTFd.plugin.run(function () {
  var tabs = document.querySelectorAll("[data-lab-tab]");
  if (!tabs.length) return;
  var KEY = "lab.editTab";
  function show(name) {
    tabs.forEach(function (t) { t.classList.toggle("active", t.getAttribute("data-lab-tab") === name); });
    document.querySelectorAll("[data-lab-pane]").forEach(function (p) {
      p.classList.toggle("lab-active", p.getAttribute("data-lab-pane") === name);
    });
    try { localStorage.setItem(KEY, name); } catch (e) {}
    // the description editor measures itself when it becomes visible
    if (name === "description") document.querySelectorAll(".CodeMirror").forEach(function (cm) { if (cm.CodeMirror) cm.CodeMirror.refresh(); });
  }
  tabs.forEach(function (t) { t.addEventListener("click", function (e) { e.preventDefault(); show(t.getAttribute("data-lab-tab")); }); });
  var saved = null;
  try { saved = localStorage.getItem(KEY); } catch (e) {}
  show(saved && document.querySelector('[data-lab-tab="' + saved + '"]') ? saved : "basics");
  // A required field in a hidden tab would block Update without a visible message: open its tab.
  var form = tabs[0].closest("form");
  if (form) form.addEventListener("invalid", function (e) {
    var pane = e.target.closest("[data-lab-pane]");
    if (pane) show(pane.getAttribute("data-lab-pane"));
  }, true);
  // question count on the tab
  var qc = document.getElementById("lab-q-count"), cid = (document.getElementById("lab-art-editor") || {}).dataset;
  if (qc && cid && cid.challengeId) fetch("/plugins/atlas/admin/questions/" + cid.challengeId, { credentials: "same-origin" })
    .then(function (r) { return r.json(); }).then(function (d) { qc.textContent = (d.questions || []).length || ""; }).catch(function () {});
});

// ---- Challenge art upload
CTFd.plugin.run(function () {
  var box = document.getElementById("lab-art-editor");
  if (!box) return;
  var cid = box.dataset.challengeId, msg = document.getElementById("lab-art-msg"), prev = document.getElementById("lab-art-preview");
  var del = document.getElementById("lab-art-delete");
  var nonce = (window.init && init.csrfNonce) || (CTFd.config && CTFd.config.csrfNonce) || "";
  function say(t, bad) { msg.textContent = t; msg.className = "form-text " + (bad ? "text-danger" : "text-success"); }
  document.getElementById("lab-art-upload").onclick = function () {
    var f = document.getElementById("lab-art-file").files[0];
    if (!f) { say("Choose an image first.", true); return; }
    var fd = new FormData(); fd.append("file", f); fd.append("nonce", nonce);
    fetch("/plugins/atlas/admin/art/" + cid, { method: "POST", credentials: "same-origin", body: fd })
      .then(function (r) { return r.json(); }).then(function (r) {
        if (!r.success) { say(r.error || "Upload failed.", true); return; }
        prev.innerHTML = '<img src="/plugins/atlas/api/art/' + cid + "?v=" + r.version + '" alt="Challenge art">';
        del.style.display = ""; say("Saved. Students see it now.");
      }).catch(function () { say("Could not reach the server.", true); });
  };
  del.onclick = function () {
    if (!confirm("Remove the art for this challenge?")) return;
    fetch("/plugins/atlas/admin/art/" + cid + "/delete", { method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json", "CSRF-Token": nonce }, body: "{}" })
      .then(function () { prev.innerHTML = "<span>No art yet</span>"; del.style.display = "none"; say("Removed."); });
  };
});
