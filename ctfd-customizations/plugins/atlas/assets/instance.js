// Player widget for the hypervisor challenges. Works with any CTF theme that uses Alpine.
(function () {
  var base = (window.init && window.init.urlRoot || "") + "/plugins/atlas/api/";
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
      cid: challengeId, state: "loading", inst: {}, limits: {}, busy: false, message: "", clock: "",
      copied: false, left: 0, wait: 0, waitClock: "", boot: 0, bootClock: "", sinceCheck: 0,
      _poll: null, _tick: null,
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
          } else if (self.state === "provisioning") {
            self.boot += 1; self.bootClock = fmt(self.boot);
          } else if (self.state === "cooldown") {
            self.wait = Math.max(0, self.wait - 1); self.waitClock = fmt(self.wait);
            if (self.wait === 0) self.refresh();
          }
        }, 1000);
      },
      stopTimers: function () { clearInterval(this._tick); clearTimeout(this._poll); },
      apply: function (inst, cooldown) {
        this.inst = inst || {};
        this.state = inst ? inst.status : "none";
        if (this.state === "stopped" || this.state === "expired") this.state = "none";
        if (this.state === "none" && cooldown > 0) {
          this.state = "cooldown"; this.wait = cooldown; this.waitClock = fmt(cooldown);
        }
        if (this.state === "running") { this.left = inst.seconds_left; this.clock = fmt(this.left); }
        if (this.state === "provisioning") { this.boot = inst.boot_seconds || 0; this.bootClock = fmt(this.boot); }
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
          self.message = ""; self.limits = r.limits || {}; self.apply(r.instance, r.cooldown_seconds || 0);
        });
      },
      act: function (path) {
        var self = this; this.busy = true; this.message = "";
        if (path === "start") { this.state = "provisioning"; this.boot = 0; this.bootClock = fmt(0); }
        return api("POST", path, { challenge_id: this.cid }).then(function (r) {
          self.busy = false;
          if (!r.success) {
            self.message = r.cooldown_seconds ? "" : (r.error || "Something went wrong.");
            return self.refresh();
          }
          self.apply(r.instance, 0);
          if (self.$root && self.$root.scrollIntoView) self.$root.scrollIntoView({ block: "nearest", behavior: "smooth" });
        }).catch(function () { self.busy = false; self.message = "Could not reach the server."; return self.refresh(); });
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
  // Party popper: confetti from the question card plus a "+N points" badge.
  var COLORS = ["#f94144", "#f8961e", "#f9c74f", "#90be6d", "#43aa8b", "#577590", "#9b5de5", "#f15bb5"];
  function celebrate(card, points) {
    if (!card) return;
    var calm = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    var badge = document.createElement("div");
    badge.className = "lf-burst";
    badge.setAttribute("role", "status");
    badge.innerHTML = '<span class="lf-popper" aria-hidden="true">\uD83C\uDF89</span><span></span>';
    badge.lastChild.textContent = "+" + points + " points";
    card.appendChild(badge);
    card.classList.add("lf-pop");
    if (badge.animate && !calm) {
      badge.animate([
        { transform: "translateY(-50%) scale(.4)", opacity: 0 },
        { transform: "translateY(-50%) scale(1.15)", opacity: 1, offset: .25 },
        { transform: "translateY(-50%) scale(1)", opacity: 1, offset: .4 },
        { transform: "translateY(-130%) scale(1)", opacity: 0 }
      ], { duration: 2200, easing: "ease-out", fill: "forwards" });
    }
    setTimeout(function () { badge.remove(); card.classList.remove("lf-pop"); }, 2300);
    if (calm || !document.body.animate) return;
    var r = card.getBoundingClientRect(), x0 = r.right - 70, y0 = r.top + r.height / 2;
    for (var i = 0; i < 70; i++) {
      var p = document.createElement("div");
      p.className = "lf-confetti";
      p.style.left = x0 + "px"; p.style.top = y0 + "px";
      p.style.background = COLORS[i % COLORS.length];
      document.body.appendChild(p);
      var angle = Math.random() * Math.PI * 2, speed = 120 + Math.random() * 260;
      var dx = Math.cos(angle) * speed, dy = Math.sin(angle) * speed - 160;
      var spin = (Math.random() * 2 - 1) * 720;
      var anim = p.animate([
        { transform: "translate(0,0) rotate(0deg)", opacity: 1 },
        { transform: "translate(" + dx + "px," + dy + "px) rotate(" + spin / 2 + "deg)", opacity: 1, offset: .45 },
        { transform: "translate(" + dx * 1.3 + "px," + (dy + 420) + "px) rotate(" + spin + "deg)", opacity: 0 }
      ], { duration: 1300 + Math.random() * 700, easing: "cubic-bezier(.2,.7,.4,1)", fill: "forwards" });
      anim.onfinish = (function (el) { return function () { el.remove(); }; })(p);
    }
  }

  // Tell the progress bar, the tracker and the challenge list that progress changed.
  function progressChanged(cid) { window.dispatchEvent(new CustomEvent("atlas-progress", { detail: { cid: cid } })); }

  // Keep the list entry's progress bar in step without reloading the list.
  function patchList(cid, me, total) {
    var wrap = document.getElementById("challengesWrapper");
    if (!wrap || !window.Alpine || !Alpine.$data) return;
    var board;
    try { board = Alpine.$data(wrap); } catch (e) { return; }
    var p = { earned: me.earned, total: total, answered: me.answered, questions: me.questions, flag: me.flag,
              percent: total ? Math.round(100 * me.earned / total) : 0 };
    [board.challenges, board.filteredChallenges].forEach(function (list) {
      (list || []).forEach(function (ch) { if (ch.id === cid && ch.atlas_progress) ch.atlas_progress = p; });
    });
  }

  // "Your progress" bar in the sticky header: points earned out of flag + questions.
  function progressComponent(challengeId, total) {
    return {
      cid: challengeId, total: total, questions: 0, pct: 0,
      me: { earned: 0, answered: 0, questions: 0, flag: false },
      init: function () {
        var self = this;
        this.load();
        var on = function (e) {
          if (!self.$root || !self.$root.isConnected) { window.removeEventListener("atlas-progress", on); return; }
          if (e.detail && e.detail.cid === self.cid) self.load();
        };
        window.addEventListener("atlas-progress", on);
      },
      load: function () {
        var self = this;
        return api("GET", "progress/" + this.cid).then(function (r) {
          if (!r.success) return;
          self.questions = r.questions; self.total = r.total || self.total;
          self.me = r.me || { earned: 0, answered: 0, questions: r.questions, flag: false };
          self.pct = self.total ? Math.round(100 * self.me.earned / self.total) : 0;
          patchList(self.cid, self.me, self.total);
        });
      }
    };
  }

  // "N players answering" button and list, next to "N solves".
  function trackerComponent(challengeId) {
    return {
      cid: challengeId, rows: [], players: 0, questions: 0,
      init: function () {
        var self = this;
        this.load();
        var on = function (e) {
          if (!self.$root || !self.$root.isConnected) { window.removeEventListener("atlas-progress", on); return; }
          if (e.detail && e.detail.cid === self.cid) self.load();
        };
        window.addEventListener("atlas-progress", on);
      },
      load: function () {
        var self = this;
        return api("GET", "progress/" + this.cid).then(function (r) {
          if (!r.success) return;
          self.questions = r.questions;
          self.rows = (r.rows || []).filter(function (x) { return x.answered > 0; });
          self.players = self.rows.length;
        });
      },
      open: function () { var self = this; this.load().then(function () { self.$refs.trackerModal.showModal(); }); }
    };
  }

  // Questions inside the challenge: each has its own submit; answers are checked on the server.
  function questionsComponent(challengeId) {
    return {
      cid: challengeId, questions: [], earned: 0, available: 0,
      init: function () { this.load(); },
      load: function () {
        var self = this;
        return api("GET", "questions/" + this.cid).then(function (r) {
          if (!r.success) return;
          self.questions = r.questions.map(function (q) {
            q.pick = null; q.picks = []; q.text = ""; q.busy = false; q.message = ""; q.result = "";
            return q;
          });
          self.earned = r.earned; self.available = r.available;
        });
      },
      // After a hint is opened or unlocked, refresh only the hint buttons (answers being typed stay).
      refreshHints: function () {
        var self = this;
        [1200, 4000].forEach(function (ms) {
          setTimeout(function () {
            api("GET", "questions/" + self.cid).then(function (r) {
              if (!r.success) return;
              var byId = {};
              r.questions.forEach(function (x) { byId[x.id] = x.hints || []; });
              self.questions.forEach(function (q) { if (byId[q.id]) q.hints = byId[q.id]; });
            });
          }, ms);
        });
      },
      submit: function (q, el) {
        var card = el && el.closest ? el.closest(".lf-q") : null;
        var self = this, answer;
        if (q.kind === "choice") answer = q.pick;
        else if (q.kind === "multi") answer = q.picks.slice();
        else answer = q.text;
        q.busy = true; q.message = "";
        return api("POST", "questions/" + q.id + "/answer", { answer: answer }).then(function (r) {
          q.busy = false;
          if (!r.success) { q.result = "wrong"; q.message = r.error || "Could not check the answer."; return; }
          if (r.correct) {
            q.solved = true; q.result = "right";
            q.message = r.already ? "Already solved." : ("Correct! +" + r.points + " points");
            if (!r.already) { self.earned += r.points; celebrate(card, r.points); progressChanged(self.cid); }
          } else {
            q.result = "wrong"; q.message = "Not quite. Try again.";
          }
        });
      }
    };
  }

  /* ---------------- challenge page tabs: reviews, writeups, activity; favorite heart ---------------- */
  function when(iso) {
    if (!iso) return "";
    var d = new Date(iso), s = (Date.now() - d.getTime()) / 1000;
    if (s < 90) return "just now";
    if (s < 5400) return Math.round(s / 60) + " min ago";
    if (s < 86400) return Math.round(s / 3600) + " h ago";
    if (s < 86400 * 14) return Math.round(s / 86400) + " days ago";
    return d.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
  }

  function reviewsComponent(cid) {
    return {
      data: null, loading: false, loaded: false, value: 0, review: "", busy: false, message: "", when: when,
      load: function () {
        if (this.loaded) return; this.loaded = true;
        var self = this; self.loading = true;
        api("GET", "challenge/" + cid + "/reviews").then(function (r) {
          self.loading = false;
          if (!r.success) { self.loaded = false; return; }
          self.data = r;
          if (r.mine) { self.value = r.mine.value; self.review = r.mine.review; }
        });
      },
      save: function () {
        var self = this; self.busy = true; self.message = "";
        fetch("/api/v1/challenges/" + cid + "/ratings", { method: "PUT", credentials: "same-origin",
          headers: { "Content-Type": "application/json", "CSRF-Token": csrf() }, body: JSON.stringify({ value: self.value, review: self.review }) })
          .then(function (r) { return r.json(); })
          .then(function (r) {
            self.busy = false;
            if (!r.success) { self.message = (r.errors && Object.values(r.errors)[0]) || "Could not save."; return; }
            self.message = "Thanks! Saved."; self.loaded = false; self.load();
          });
      }
    };
  }

  function writeupsComponent(cid) {
    return {
      data: null, loading: false, loaded: false, editing: false, busy: false, error: "", when: when,
      form: { id: null, title: "", body: "", link: "", official: false },
      load: function (force) {
        if (this.loaded && !force) return; this.loaded = true;
        var self = this; self.loading = true;
        api("GET", "challenge/" + cid + "/writeups").then(function (r) {
          self.loading = false;
          if (!r.success) { self.loaded = false; return; }
          (r.writeups || []).forEach(function (w, i) { w.open = w.official || i === 0 || w.mine; });
          self.data = r;
        });
      },
      start: function () { this.form = { id: null, title: "", body: "", link: "", official: !!(this.data && this.data.admin) }; this.error = ""; this.editing = true; },
      edit: function (w) { this.form = { id: w.id, title: w.title, body: w.body || "", link: w.link || "", official: w.official }; this.error = ""; this.editing = true; },
      save: function () {
        var self = this; self.busy = true; self.error = "";
        api("POST", "challenge/" + cid + "/writeups" + (self.form.id ? "/" + self.form.id : ""), self.form).then(function (r) {
          self.busy = false;
          if (!r.success) { self.error = r.error || "Could not save."; return; }
          self.editing = false; self.load(true);
        });
      },
      remove: function (w) {
        if (!confirm("Delete the writeup \"" + w.title + "\"?")) return;
        var self = this;
        api("POST", "writeups/" + w.id + "/delete", {}).then(function () { self.load(true); });
      },
      status: function (w, st) {
        var self = this, note = st === "rejected" ? (prompt("Why is it not accepted? (shown to the author)") || "") : "";
        fetch("/plugins/atlas/admin/writeups/" + w.id + "/status", { method: "POST", credentials: "same-origin",
          headers: { "Content-Type": "application/json", "CSRF-Token": csrf() }, body: JSON.stringify({ status: st, note: note }) })
          .then(function () { self.load(true); });
      }
    };
  }

  function activityComponent(cid) {
    return {
      data: null, loading: false, loaded: false, view: "mine", when: when,
      load: function () {
        if (this.loaded) return; this.loaded = true;
        var self = this; self.loading = true;
        api("GET", "challenge/" + cid + "/activity").then(function (r) { self.loading = false; if (r.success) self.data = r; else self.loaded = false; });
      }
    };
  }

  var favCache = null;
  function favorites() {
    if (!favCache) favCache = api("GET", "favorites").then(function (r) { return r.success ? r.favorites.map(function (f) { return f.id; }) : []; });
    return favCache;
  }
  function favoriteComponent(cid) {
    return {
      on: false, busy: false,
      init: function () { var self = this; favorites().then(function (ids) { self.on = ids.indexOf(cid) >= 0; }); },
      toggle: function () {
        var self = this; self.busy = true;
        api("POST", "favorites/" + cid, {}).then(function (r) {
          self.busy = false;
          if (r.success) { self.on = r.favorite; favCache = null; }
        });
      }
    };
  }

  function favoritesListComponent() {
    return {
      rows: null,
      init: function () { var self = this; api("GET", "favorites").then(function (r) { self.rows = r.success ? r.favorites : []; }); },
      unfav: function (f) { var self = this; api("POST", "favorites/" + f.id, {}).then(function () { self.rows = self.rows.filter(function (x) { return x.id !== f.id; }); favCache = null; }); },
      link: function (f) { return "/challenges#" + encodeURIComponent(f.name + "-" + f.id); }
    };
  }

  function register() {
    Alpine.data("labMachine", component);
    Alpine.data("atlasQuestions", questionsComponent);
    Alpine.data("atlasProgress", progressComponent);
    Alpine.data("atlasTracker", trackerComponent);
    Alpine.data("atlasReviews", reviewsComponent);
    Alpine.data("atlasWriteups", writeupsComponent);
    Alpine.data("atlasActivity", activityComponent);
    Alpine.data("atlasFavorite", favoriteComponent);
    Alpine.data("atlasFavoritesList", favoritesListComponent);
  }
  if (window.Alpine) register(); else document.addEventListener("alpine:init", register);
})();
