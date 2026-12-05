// Player widget for Proxmox challenges. Works with any CTFd theme that uses Alpine.
(function () {
  var base = (window.init && window.init.urlRoot || "") + "/plugins/proxmox_instances/api/";
  function csrf() { return (window.init && window.init.csrfNonce) || (window.CTFd && CTFd.config && CTFd.config.csrfNonce) || ""; }

  function api(method, path, body) {
    var opts = { method: method, credentials: "same-origin", headers: { "Content-Type": "application/json", "CSRF-Token": csrf() } };
    if (body) opts.body = JSON.stringify(body);
    return fetch(base + path, opts).then(function (r) {
      return r.json().catch(function () { return { success: false, error: "Unexpected response." }; })
        .then(function (j) { j._status = r.status; return j; });
    });
  }
  function fmt(s) {
    var h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
    var mm = String(m).padStart(2, "0"), ss = String(sec).padStart(2, "0");
    return h > 0 ? h + ":" + mm + ":" + ss : mm + ":" + ss;
  }

  function component(challengeId) {
    return {
      cid: challengeId, state: "loading", inst: {}, busy: false, message: "", clock: "",
      copied: false, left: 0, sinceCheck: 0, _poll: null, _tick: null,
      init: function () {
        var self = this;
        this.refresh();
        this._tick = setInterval(function () {
          if (!self.$root || !self.$root.isConnected) { self.stopTimers(); return; }
          if (self.state === "running") {
            self.left = Math.max(0, self.left - 1);
            self.clock = fmt(self.left);
            self.sinceCheck = (self.sinceCheck || 0) + 1;
            // re-check every 15 s: picks up an organiser stopping it or a teammate extending it
            if (self.left === 0 || self.sinceCheck >= 15) { self.sinceCheck = 0; self.refresh(); }
          }
        }, 1000);
      },
      stopTimers: function () { clearInterval(this._tick); clearTimeout(this._poll); },
      apply: function (inst) {
        this.inst = inst || {};
        this.state = inst ? inst.status : "none";
        if (this.state === "stopped" || this.state === "expired") this.state = "none";
        if (this.state === "running") { this.left = inst.seconds_left; this.clock = fmt(this.left); }
        clearTimeout(this._poll);
        var self = this;
        if (this.state === "provisioning" || this.state === "stopping") {
          this._poll = setTimeout(function () { self.refresh(); }, 3000);
        }
      },
      refresh: function () {
        var self = this;
        return api("GET", "status/" + this.cid).then(function (r) {
          if (!r.success) { self.state = "none"; self.message = r.error || ""; return; }
          self.message = ""; self.apply(r.instance);
        });
      },
      act: function (path) {
        var self = this; this.busy = true; this.message = "";
        return api("POST", path, { challenge_id: this.cid }).then(function (r) {
          self.busy = false;
          if (!r.success) { self.message = r.error || "Something went wrong."; return self.refresh(); }
          self.apply(r.instance);
        });
      },
      start: function () { return this.act("start"); },
      stop: function () { return this.act("stop"); },
      renew: function () { return this.act("renew"); },
      copy: function () {
        var self = this, text = this.inst.url || (this.inst.ip + ":" + this.inst.port);
        (navigator.clipboard ? navigator.clipboard.writeText(text) : Promise.reject()).then(function () {
          self.copied = true; setTimeout(function () { self.copied = false; }, 1500);
        }).catch(function () {});
      }
    };
  }

  function register() { Alpine.data("proxmoxInstance", component); }
  if (window.Alpine) register(); else document.addEventListener("alpine:init", register);
})();
