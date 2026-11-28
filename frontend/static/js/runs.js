/* Activity pages (runs.html, run_detail.html, the trace): the row clicks, the loading row and the trace motion. Moved
   out of the former js/app.js unchanged; it plugs into js/shell.js through window.TDA and TDA.on. */
(function () {
  var TDA = window.TDA; if (!TDA) return; /* js/shell.js did not load */
  var $ = TDA.$, $$ = TDA.$$, T = TDA.T, RM = TDA.RM, G = TDA.G, F = TDA.F, to = TDA.to, fromTo = TDA.fromTo, set = TDA.set;

  function runsIntro() {
    var tb = $$(".gantt .tb");
    if (G && tb.length) G.from(tb, { scaleX: 0, transformOrigin: "0 50%", duration: T(0.7), ease: "expo.out", stagger: T(0.05) });
  }

  /* Runs: the clicked row shows as chosen and loading at once, before the trace arrives. */
  document.addEventListener("htmx:beforeRequest", function (e) {
    var elt = e.detail.elt;
    if (elt && elt.closest && elt.closest(".runs-list") && elt.matches("a[hx-get]")) {
      var tr0 = elt.closest("tr");
      $$(".runs-list tbody tr").forEach(function (r) {
        var me = r === tr0;
        r.classList.toggle("is-loading", me);
        r.setAttribute("aria-selected", String(me));
        var a = r.querySelector("a[hx-get]");
        if (a) { if (me) a.setAttribute("aria-current", "true"); else a.removeAttribute("aria-current"); }
      });
      var rd0 = $("#runDetail"); if (rd0) rd0.setAttribute("aria-busy", "true");
    }
  });
  /* A failed or replaced run request: clear only its own row's spinner (a newer click may be loading), and once
     nothing is loading, mark the row whose trace is actually shown again (a 404 keeps the previous run). */
  document.addEventListener("htmx:afterRequest", function (e) {
    var el = e.detail && e.detail.elt;
    if (!el || !el.closest || !el.closest(".runs-list") || e.detail.successful) return;
    var tr1 = el.closest("tr"); if (tr1) tr1.classList.remove("is-loading");
    if (!$(".runs-list tr.is-loading")) runsSync();
  });
  /* Runs: a click on the run already loading, or already shown, sends nothing (no second request, no second
     history entry); the shown one just scrolls into view. */
  document.addEventListener("htmx:confirm", function (e) {
    var el = e.detail && e.detail.elt;
    if (!el || !el.closest || !el.closest(".runs-list")) return;
    var tr2 = el.closest("tr"), rd2 = $("#runDetail");
    if (tr2 && tr2.classList.contains("is-loading")) { e.preventDefault(); return; }
    if (rd2 && !$(".runs-list tr.is-loading") && "/runs?run_id=" + rd2.getAttribute("data-run") === el.getAttribute("href")) {
      e.preventDefault();
      rd2.scrollIntoView({ behavior: RM.matches ? "auto" : "smooth", block: "start" });
    }
  });
  /* Cmd, Ctrl or Shift on a run link opens it in a new tab or window, as any link would, instead of swapping
     in place: stop the click before htmx's own listener on the link sees it, and leave the default alone. */
  document.addEventListener("click", function (e) {
    var a = e.target.closest && e.target.closest(".runs-list a[hx-get]");
    if (a && (e.metaKey || e.ctrlKey || e.shiftKey || e.button === 1)) e.stopPropagation();
  }, true);
  /* Runs: no row loading, and the selected row (and its link's aria-current) is the run whose trace shows. */
  function runsSync() {
    var rd = $("#runDetail"); if (!rd) return;
    $$(".runs-list tr.is-loading").forEach(function (r) { r.classList.remove("is-loading"); });
    rd.setAttribute("aria-busy", "false");
    var want = "/runs?run_id=" + rd.getAttribute("data-run");
    $$(".runs-list tbody tr").forEach(function (r) {
      var a = r.querySelector("a[hx-get]"), me = !!a && a.getAttribute("href") === want;
      r.setAttribute("aria-selected", String(me));
      if (a) { if (me) a.setAttribute("aria-current", "true"); else a.removeAttribute("aria-current"); }
    });
  }

  /* ------------------------------------------------------------ the shell's hook points (js/shell.js) */
  TDA.on("boot", runsIntro);
  TDA.on("click:late", function (e) {
    var t = e.target;
    var row = t.closest("tr[data-href]");
    if (row && !t.closest("a, button")) {
      /* A row with an answer opens it on Ask; a row without one shows its steps here (the R-number link). */
      var href = row.getAttribute("data-href"), ra = row.querySelector("a[hx-get]");
      if (e.metaKey || e.ctrlKey || e.shiftKey) window.open(href, "_blank");
      else if (href.indexOf("/runs") === 0 && ra && window.htmx) ra.click(); else window.location.href = href;
    }
  });
  TDA.on("afterSettle", function (e) {
    /* Runs: an outerHTML swap settles on the new #runDetail itself, not on the row link that asked for it. */
    var el = e.detail && e.detail.elt;
    if (el && el.id === "runDetail") {
      runsSync(); runsIntro();
      el.scrollIntoView({ behavior: RM.matches ? "auto" : "smooth", block: "start" });
      var h = $("#tr-h"); if (h) h.focus({ preventScroll: true });
    }
  });
  TDA.on("historyRestore", runsSync);
})();
