// Fills the template dropdown from the hypervisor and mirrors the choice into hidden inputs.
CTFd.plugin.run(function () {
  var sel = document.getElementById("lab-template");
  if (!sel) return;
  var msg = document.getElementById("lab-template-msg");
  var saved = { vmid: sel.dataset.vmid, type: sel.dataset.type, node: sel.dataset.node, name: sel.dataset.name };
  // Fill "Operating system" from the template name when the admin has not typed one.
  function guessOs(name) {
    var box = document.getElementById("lab-os-label");
    if (!box || box.value.trim() || !name) return;
    var n = name.toLowerCase(), m = [["kali", "Kali Linux"], ["ubuntu", "Ubuntu Linux"], ["debian", "Debian Linux"],
      ["rocky", "Rocky Linux"], ["centos", "CentOS Linux"], ["alpine", "Alpine Linux"], ["win2022", "Windows Server 2022"],
      ["2022", "Windows Server 2022"], ["win2019", "Windows Server 2019"], ["2019", "Windows Server 2019"],
      ["win11", "Windows 11"], ["win10", "Windows 10"], ["windows", "Windows"], ["win", "Windows"], ["freebsd", "FreeBSD"]];
    for (var i = 0; i < m.length; i++) if (n.indexOf(m[i][0]) >= 0) { box.value = m[i][1]; return; }
    box.value = "Linux";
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
