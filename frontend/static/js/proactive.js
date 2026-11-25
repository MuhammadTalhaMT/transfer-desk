/* The agent's proactive moment, on every page: after "+30 d" files proposals, a toast says so and the Queue
   badge pulses once; on the Queue, the row the watch just filed plays its swap (old shirt greys, the arrow
   draws, the new shirt drops onto the rail). Driven only by the /clock response: POST /clock sends
   HX-Trigger {"tda:noticed": {count, proposal_ids, from, to}} (backend/api/routes.py) together with
   HX-Refresh. htmx fires the event before it reloads, so it is kept in sessionStorage for the next page load
   and shown once. No timer invents anything. The words come from the server; this file only shows them,
   moves them, and builds the toast's text from the event's numbers. Reduced motion: every duration is 0 and
   the final state lands at once. */
(function () {
  "use strict";

  var KEY = "tda-noticed";
  var MAX_AGE_MS = 120000; /* a stale note (a reload much later) is dropped, never shown */
  var RM = window.matchMedia("(prefers-reduced-motion: reduce)");
  var T = function (s) { return RM.matches ? 0 : s; };
  var $ = function (s, r) { return (r || document).querySelector(s); };
  var $$ = function (s, r) { return Array.prototype.slice.call((r || document).querySelectorAll(s)); };

  var session = {
    get: function () { try { return window.sessionStorage.getItem(KEY); } catch (e) { return null; } },
    set: function (v) { try { window.sessionStorage.setItem(KEY, v); return true; } catch (e) { return false; } },
    del: function () { try { window.sessionStorage.removeItem(KEY); } catch (e) { /* storage off */ } }
  };

  function valid(n) {
    return n && typeof n.count === "number" && n.count > 0 && Array.isArray(n.proposal_ids);
  }

  /* The /clock answer: keep it for the page the reload brings. */
  document.addEventListener("tda:noticed", function (e) {
    var d = e.detail || {};
    var n = { count: d.count, proposal_ids: d.proposal_ids, from: d.from, to: d.to, at: Date.now(), shown: false };
    if (!valid(n)) return;
    if (!session.set(JSON.stringify(n))) { window.__tdaNoticed = n; show(n); } /* storage off: show it now */
  });

  function take() {
    var raw = session.get(); if (!raw) return null;
    session.del();
    try {
      var n = JSON.parse(raw);
      return valid(n) && Date.now() - (n.at || 0) < MAX_AGE_MS ? n : null;
    } catch (e) { return null; }
  }

  /* ------------------------------------------------------------ toast */
  var toastEl = null, hideTimer = null;
  function svgUse(id, cls) {
    var ns = "http://www.w3.org/2000/svg", s = document.createElementNS(ns, "svg"), u = document.createElementNS(ns, "use");
    s.setAttribute("aria-hidden", "true"); if (cls) s.setAttribute("class", cls);
    if (id === "shirt") s.setAttribute("viewBox", "0 0 200 216");
    u.setAttribute("href", "#" + id); s.appendChild(u); return s;
  }
  function toast(n) {
    if (!toastEl) {
      toastEl = document.createElement("div");
      toastEl.className = "nt-toast"; toastEl.id = "ntToast";
      toastEl.setAttribute("role", "status"); toastEl.setAttribute("aria-live", "polite");
      document.body.appendChild(toastEl);
    }
    toastEl.textContent = "";
    toastEl.appendChild(svgUse("shirt", "nt-tshirt"));
    var msg = document.createElement("span"); msg.className = "nt-tmsg";
    var b = document.createElement("b"); b.textContent = "The agent noticed something:";
    msg.appendChild(b);
    /* The count's source is inline: the proposal ids POST /clock returned, numbered as the Queue numbers them. */
    var ids = n.proposal_ids.map(function (i) { var s = String(i); while (s.length < 4) s = "0" + s; return "P-" + s; }).join(", ");
    msg.appendChild(document.createTextNode(" " + n.count + " new " + (n.count === 1 ? "proposal" : "proposals") +
      " (" + ids + ")" + (n.from && n.to ? " after replaying " : ".")));
    if (n.from && n.to) {
      [n.from, " to ", n.to, "."].forEach(function (t, i) {
        if (i % 2) { msg.appendChild(document.createTextNode(t)); return; }
        var d = document.createElement("span"); d.className = "nt-nw"; d.textContent = t; msg.appendChild(d);
      });
    }
    toastEl.appendChild(msg);
    var onQueue = document.body.getAttribute("data-page") === "queue";
    var a = document.createElement("a");
    a.href = "/queue#prop-" + n.proposal_ids[0];
    a.textContent = onQueue ? "Show it" : "Open the Queue";
    if (onQueue) a.addEventListener("click", function (ev) {
      var row = $("#prop-" + n.proposal_ids[0]); if (!row) return;
      ev.preventDefault(); row.scrollIntoView({ behavior: RM.matches ? "auto" : "smooth", block: "start" }); focusRow(row);
    });
    toastEl.appendChild(a);
    var x = document.createElement("button"); x.type = "button"; x.setAttribute("aria-label", "Dismiss");
    x.appendChild(svgUse("i-x")); x.addEventListener("click", hideToast);
    toastEl.appendChild(x);
    toastEl.hidden = false;
    var G = window.gsap;
    if (G) G.fromTo(toastEl, { autoAlpha: 0, y: T(16) }, { autoAlpha: 1, y: 0, duration: T(0.4), ease: "expo.out" });
    /* It carries a link, so it stays long enough to use, and never hides while hovered or focused. */
    armHide(9000);
    toastEl.addEventListener("mouseenter", function () { window.clearTimeout(hideTimer); });
    toastEl.addEventListener("focusin", function () { window.clearTimeout(hideTimer); });
    toastEl.addEventListener("mouseleave", function () { armHide(4000); });
  }
  function armHide(ms) { window.clearTimeout(hideTimer); hideTimer = window.setTimeout(hideToast, ms); }
  function hideToast() {
    if (!toastEl || toastEl.hidden) return;
    window.clearTimeout(hideTimer);
    var G = window.gsap;
    if (!G || !T(1)) { toastEl.hidden = true; return; }
    G.to(toastEl, { autoAlpha: 0, y: T(8), duration: T(0.25), ease: "power2.in", onComplete: function () { toastEl.hidden = true; G.set(toastEl, { clearProps: "all" }); } });
  }
  function focusRow(row) {
    var h = $("h3", row); if (!h) return;
    h.setAttribute("tabindex", "-1"); h.focus({ preventScroll: true });
  }

  /* ------------------------------------------------------------ badge */
  function pulse() {
    var b = $("#qbadge"); if (!b || b.hidden) return;
    b.classList.remove("nt-pulse"); void b.offsetWidth; b.classList.add("nt-pulse");
    b.addEventListener("animationend", function () { b.classList.remove("nt-pulse"); }, { once: true });
  }

  /* ------------------------------------------------------------ the swap on the Queue row */
  function swap(row, delay) {
    var G = window.gsap;
    var was = $$(".nt-was .nt-old", row), arrow = $$(".nt-arrow path", row), now = $(".nt-now .nt-shirts", row);
    var lbl = $(".nt-now .nt-lbl", row), evs = $$(".nt-ev", row), did = $(".nt-did", row);
    if (!G || !T(1) || !now) return; /* no motion: the server's final state already shows */
    var tl = G.timeline({ delay: delay });
    was.forEach(function (el) { el.classList.add("nt-fresh"); }); /* in kit colour until it greys (CSS transition) */
    G.set(arrow, { strokeDasharray: 1, strokeDashoffset: 1 });
    G.set([now, lbl], { autoAlpha: 0 });
    G.set(now, { y: -22 });
    if (evs.length) G.set(evs, { autoAlpha: 0, y: 6 });
    if (did) G.set(did, { autoAlpha: 0 });
    tl.call(function () { was.forEach(function (el) { el.classList.remove("nt-fresh"); }); }, null, 0.25)
      .to(arrow, { strokeDashoffset: 0, duration: 0.5, ease: "expo.out", stagger: 0.12 }, 0.7)
      .to(now, { autoAlpha: 1, y: 0, duration: 0.7, ease: "expo.out" }, 1.0)
      .fromTo($$(".mshirt", now), { rotation: function (i) { return i % 2 ? 9 : -9; }, transformOrigin: "50% 0" },
        { rotation: 0, duration: 1.4, ease: "elastic.out(1,0.3)", stagger: 0.05, overwrite: "auto" }, 1.0)
      .to(lbl, { autoAlpha: 1, duration: 0.3, ease: "power2.out" }, 1.25);
    if (evs.length) tl.to(evs, { autoAlpha: 1, y: 0, duration: 0.45, ease: "expo.out", stagger: 0.06 }, 1.3);
    if (did) tl.to(did, { autoAlpha: 1, duration: 0.45, ease: "power2.out" }, 1.6);
    tl.eventCallback("onComplete", function () { G.set(arrow.concat([now, lbl], evs, did ? [did] : []), { clearProps: "all" }); });
  }

  function show(n) {
    if (!n.shown) { toast(n); pulse(); }
    if (document.body.getAttribute("data-page") !== "queue") {
      /* Keep it for the Queue, so the row still plays its swap when the toast's link is followed (no second toast). */
      n.shown = true; session.set(JSON.stringify(n));
      return;
    }
    var rows = n.proposal_ids.map(function (id) { return $('[data-noticed="' + id + '"]'); }).filter(Boolean);
    if (!rows.length) return;
    /* app.js's Queue intro swings every .mshirt on load; wait for it to start, then take the new shirts over. */
    window.requestAnimationFrame(function () { rows.forEach(function (r, i) { swap(r, T(0.1 + i * 0.25)); }); });
    var top = rows[0].getBoundingClientRect().top;
    if (top > window.innerHeight * 0.6) rows[0].scrollIntoView({ behavior: RM.matches ? "auto" : "smooth", block: "start" });
  }

  function boot() {
    var n = take();
    if (n) show(n);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot);
  else boot();
})();
