/* Ask page (ask.html and the answer partials): the question field, the answer card (entrance and re-solve with
   GSAP Flip), the explanation and progress cards, Edit club rules (the panel, the budget sliders and the rule
   switches), the player summary dialog and the charts. It plugs into js/shell.js through window.TDA and TDA.on
   (see the header there). Every word and figure comes from the server; this only moves, opens and reads them. */
(function () {
  var TDA = window.TDA; if (!TDA) return; /* js/shell.js did not load */
  var $ = TDA.$, $$ = TDA.$$, T = TDA.T, RM = TDA.RM, G = TDA.G, F = TDA.F, to = TDA.to, fromTo = TDA.fromTo, set = TDA.set;
  var placeThumb = TDA.placeThumb, countFig = TDA.countFig, syncWork = TDA.syncWork, hideFlash = TDA.hideFlash;

  /* ------------------------------------------------------------ question field */
  function fitQ(q) { if (!q) return; q.style.height = "52px"; q.style.height = Math.max(52, q.scrollHeight + 2) + "px"; }

  /* ------------------------------------------------------------ shirts: hang, swing, re-hang */
  function swing(shirts, delay) {
    if (!G || !shirts.length) return;
    G.fromTo(shirts, { rotation: function (i) { return RM.matches ? 0 : [-8, 6, -5, 7, -6][i % 5]; }, transformOrigin: "50% 0" },
      { rotation: 0, duration: T(1.8), ease: "elastic.out(1,0.3)", stagger: T(0.08), delay: T(delay || 0.15) });
  }
  function whyIn() {
    if (!G) return;
    var why = $("#why"); if (!why) return;
    var tok = $$(".tokg", why), dots = $$(".dots i.on", why), used = $$(".budget .used", why);
    if (tok.length) G.from(tok, { scale: 0, transformOrigin: "50% 50%", duration: T(0.7), ease: "back.out(2)", delay: T(0.2) });
    if (dots.length) G.from(dots, { scale: 0, duration: T(0.4), stagger: { each: T(0.004) }, ease: "power2.out", delay: T(0.2) });
    if (used.length) G.from(used, { scaleX: 0, transformOrigin: "0 50%", duration: T(0.9), ease: "expo.out", delay: T(0.2) });
  }
  /* The pick card's one authored moment: the value band opens from the left, then the two marks drop onto it. */
  function rangeIn() {
    var res = $("#result"); if (!res || !G || !T(1)) return;
    var band = $(".hanger.pick .rg-band", res), marks = $$(".hanger.pick .rg-mark", res);
    if (band) G.from(band, { scaleX: 0, transformOrigin: "0 50%", duration: T(0.9), ease: "expo.out", delay: T(0.15) });
    if (marks.length) G.from(marks, { autoAlpha: 0, y: T(-6), duration: T(0.4), ease: "power2.out", stagger: T(0.12), delay: T(0.6) });
  }
  function rulesThumbs() { $$("#rulesPanel .rules .mini-seg").forEach(function (s) { if (s.getClientRects().length) placeThumb(s, false); }); }
  /* First paint of a result: the shirts swing on their pegs and the pick's figure counts up. */
  function hangIntro() {
    var res = $("#result"); if (!res) return;
    swing($$(".hanger .shirt", res), 0.15);
    countFig($(".hanger.pick .fig", res));
    rangeIn();
    rulesThumbs();
    whyIn();
  }
  /* A changed result (Solve, re-solve with a cap, a date change): players that stay move to their new
     pegs (Flip, matched by data-flip-id), new ones drop in, and every shirt swings. */
  var flipState = null;
  function rehang() {
    var res = $("#result"); if (!res) return;
    var hs = $$(".hanger", res);
    if (G && hs.length) {
      if (F && flipState) {
        F.from(flipState, { targets: hs, duration: T(0.8), ease: "expo.inOut", absolute: false, scale: false,
          onEnter: function (els) { return G.fromTo(els, { autoAlpha: 0, y: T(-14) }, { autoAlpha: 1, y: 0, duration: T(0.6), ease: "expo.out", stagger: T(0.07) }); } });
      } else {
        G.fromTo(hs, { autoAlpha: 0, y: T(-14) }, { autoAlpha: 1, y: 0, duration: T(0.6), ease: "expo.out", stagger: T(0.07) });
      }
      var shirts = $$(".hanger .shirt", res); /* the pick card has no shirt; GSAP warns on an empty target list */
      if (shirts.length) G.fromTo(shirts, { rotation: function () { return RM.matches ? 0 : G.utils.random(-9, 9); }, transformOrigin: "50% 0" },
        { rotation: 0, duration: T(1.5), ease: "elastic.out(1,0.3)", stagger: T(0.05), delay: T(0.25) });
      countFig($(".hanger.pick .fig", res));
    }
    var v = $("#verdict", res);
    if (v) fromTo(v, { autoAlpha: 0, y: T(6) }, { autoAlpha: 1, y: 0, duration: T(0.5), ease: "power2.out", delay: T(0.5) });
    var w = $("#why", res);
    if (w) fromTo(w, { autoAlpha: 0.2 }, { autoAlpha: 1, duration: T(0.4), ease: "power2.out", delay: T(0.2) });
    rangeIn();
    rulesThumbs();
    whyIn();
    flipState = null;
    syncWork(res);
    chartsIn();
  }

  /* The pending explanation card carries its failed card in a <template>; swap it in with the reason so the
     spinner never stays up. */
  function explainFailed(sec, msg) {
    var tpl = $("template.explain-fallback", sec);
    if (!tpl) return false;
    var node = tpl.content.firstElementChild.cloneNode(true);
    var iss = $(".explain-issue", node); if (iss) iss.textContent = msg;
    sec.replaceWith(node);
    if (window.htmx) window.htmx.process(node);
    fromTo(node, { autoAlpha: 0 }, { autoAlpha: 1, duration: T(0.35) });
    return true;
  }
  /* ---------- Progress (partials/progress.html) ----------
     The progress view is #result and polls GET /ask/job/{job} every 500 ms. Each poll that is still running is
     applied in place (the step rows that changed, the heading) instead of swapped, so the spinner and the
     elapsed time run on. Solve stays off while it is on screen. A failed poll (404 after a server restart, a
     500, no answer) replaces it with an error card, which ends the polling. */
  var progTick = null;
  function setBusy(on) {
    var sb = $("#solveBtn"); if (!sb) return;
    sb.disabled = !!on; sb.classList.toggle("busy", !!on);
    if (on) sb.setAttribute("aria-busy", "true"); else sb.removeAttribute("aria-busy");
  }
  function progressIn(el) {
    setBusy(true);
    el._t0 = el._t0 || Date.now();
    var elx = $(".el", el);
    if (progTick) window.clearInterval(progTick);
    progTick = window.setInterval(function () {
      if (!el.isConnected) { window.clearInterval(progTick); progTick = null; return; }
      if (elx) elx.textContent = ((Date.now() - el._t0) / 1000).toFixed(1) + " s";
    }, 100);
    fromTo($(".work", el), { autoAlpha: 0, y: T(8) }, { autoAlpha: 1, y: 0, duration: T(0.35), ease: "expo.out" });
  }
  function progressMorph(el, html) {
    var tpl = document.createElement("template"); tpl.innerHTML = html;
    var nu = tpl.content.querySelector("#result"); if (!nu) return;
    var h = $("#work-h", el), nh = $("#work-h", nu);
    if (h && nh && h.textContent !== nh.textContent) h.textContent = nh.textContent;
    var ol = $(".steps", el), nol = $(".steps", nu); if (!ol || !nol) return;
    var olds = $$(".step", ol), news = $$(".step", nol);
    if (olds.length !== news.length) { ol.replaceWith(nol); return; }
    news.forEach(function (n, i) {
      var o = olds[i];
      if (o.getAttribute("data-key") !== n.getAttribute("data-key")) { o.replaceWith(n); return; }
      if (o.className === n.className && o.innerHTML === n.innerHTML) return;
      var ticked = !o.classList.contains("done") && n.classList.contains("done");
      o.replaceWith(n);
      if (ticked) fromTo($(".mk", n), { scale: 0.6 }, { scale: 1, duration: T(0.35), ease: "back.out(2.5)" });
    });
  }
  function progressFail(el, msg) {
    if (progTick) { window.clearInterval(progTick); progTick = null; }
    var box = document.createElement("div");
    box.id = "result"; box.className = "result"; box.setAttribute("data-run", "");
    box.innerHTML = '<section class="panel card bad" role="alert" aria-labelledby="err-h"><div class="card-icon">' +
      '<svg class="ico" aria-hidden="true"><use href="#i-warn"/></svg><div><h2 id="err-h"></h2><p class="err-msg"></p>' +
      '<p class="muted small"></p></div></div></section>';
    $("#err-h", box).textContent = "The progress of this question was lost";
    $(".err-msg", box).textContent = msg;
    $(".muted", box).textContent = "The page stopped checking. Nothing else changed.";
    el.replaceWith(box);
    setBusy(false);
  }
  function toggleSteps(btn) {
    var box = $("#" + btn.getAttribute("aria-controls")); if (!box) return;
    var open = btn.getAttribute("aria-expanded") !== "true";
    btn.setAttribute("aria-expanded", String(open));
    btn.textContent = btn.getAttribute(open ? "data-hide" : "data-show");
    if (G) G.killTweensOf(box);
    if (open) {
      box.hidden = false;
      fromTo(box, { height: 0, autoAlpha: 0 }, { height: "auto", autoAlpha: 1, duration: T(0.45), ease: "expo.out", clearProps: "height" });
    } else if (G && T(1)) {
      G.to(box, { height: 0, autoAlpha: 0, duration: T(0.35), ease: "power2.in", onComplete: function () { box.hidden = true; G.set(box, { clearProps: "height,opacity,visibility" }); } });
    } else {
      box.hidden = true;
    }
  }

  function restoreHangers() { var hs = $$("#result .hanger"); if (hs.length) to(hs, { y: 0, autoAlpha: 1, duration: T(0.3) }); to("#why", { autoAlpha: 1, duration: T(0.3) }); }
  function revertSeg(seg) {
    if (!seg) return;
    var prev = seg.getAttribute("data-prev");
    if (prev == null) return;
    $$("button", seg).forEach(function (b, i) { b.setAttribute("aria-pressed", String(String(i) === prev)); });
    placeThumb(seg, true);
  }

  /* ------------------------------------------------------------ Edit club rules */
  function toggleRules(btn) {
    var panel = $("#" + btn.getAttribute("aria-controls")); if (!panel) return;
    var open = btn.getAttribute("aria-expanded") !== "true";
    btn.setAttribute("aria-expanded", String(open));
    if (G) G.killTweensOf(panel);
    if (open) {
      panel.hidden = false;
      rulesThumbs();
      fromTo(panel, { autoAlpha: 0, y: T(-6) }, { autoAlpha: 1, y: 0, duration: T(0.3), ease: "power2.out", clearProps: "opacity,visibility,transform" });
    } else {
      panel.hidden = true;
    }
  }
  /* The budget sliders (Edit club rules and "Try a budget"): while dragging, say what the value means; on release
     the form's hx-trigger="change" posts budget_eur and the answer is re-solved. The money format and the step
     reading mirror the server's (backend/api/context.py money, the money curve's steps). */
  function money(n) {
    var a = Math.abs(n), s = n < 0 ? "minus " : "";
    if (a >= 1e6) return s + "EUR " + (a / 1e6).toFixed(2) + "M";
    if (a >= 1e3) return s + "EUR " + Math.round(a / 1e3) + "k";
    return s + "EUR " + Math.round(a);
  }
  function stepsOf(form) {
    var sc = $("script.tb-steps", form); if (!sc) return [];
    if (!sc._steps) { try { sc._steps = JSON.parse(sc.textContent); } catch (err) { sc._steps = []; } }
    return sc._steps;
  }
  function budgetInput(inp) {
    var v = +inp.value, txt = money(v);
    inp.setAttribute("aria-valuetext", txt);
    if (inp.id === "budgetIn") { var bo = $("#budgetOut"); if (bo) bo.textContent = txt; return; }
    if (inp.id !== "tbIn") return;
    var form = inp.form, out = $("#tbOut"), steps = stepsOf(form), at = null;
    steps.forEach(function (st) { if (st.eur <= v + 0.5 && (!at || st.eur > at.eur)) at = st; });
    if (!out) return;
    out.textContent = "";
    if (!at) { out.textContent = "At " + txt + " nobody fits every rule. Let go to re-solve at this budget."; return; }
    var exact = Math.abs(at.eur - v) < 0.5;
    out.appendChild(document.createTextNode(exact ? "With " + at.budget + " the best answer is " : "With " + txt + " the answer is at least "));
    var b = document.createElement("b"); b.textContent = at.full; out.appendChild(b);
    out.appendChild(document.createTextNode(exact ? ", best score " + at.score + (at.asked ? " (your budget)." : ".") : ", the best at " + at.budget + " (score " + at.score + "). Let go to re-solve at " + txt + "."));
    var mv = $$("#money svg").filter(function (sv) { return sv.getClientRects().length; })[0];
    if (mv) { var q = pts(mv).filter(function (pp) { return pp.i === at.i; })[0]; if (q) { var hov = $(".hov", mv), xh = $(".xh", mv); if (hov) { hov.setAttribute("cx", q.x); hov.setAttribute("cy", q.y); } if (xh) { xh.setAttribute("x1", q.x); xh.setAttribute("x2", q.x); } } }
  }

  /* ------------------------------------------------------------ the player summary (template.pm-data) */
  var pmDlg = null, pmFrom = null;
  function pmDialog() {
    /* A clock change or a Back swaps the whole body and drops the dialog with it: make a new one then. */
    if (pmDlg && pmDlg.isConnected) return pmDlg;
    pmDlg = document.createElement("dialog");
    pmDlg.className = "pm"; pmDlg.setAttribute("aria-labelledby", "pmName");
    pmDlg.innerHTML = '<div class="pm-body"><button type="button" class="pm-x" aria-label="Close the player summary"><svg class="ico" aria-hidden="true"><use href="#i-x"/></svg></button><div class="pm-in"></div></div>';
    document.body.appendChild(pmDlg);
    pmDlg.addEventListener("click", function (e) {
      if (e.target === pmDlg || (e.target.closest && e.target.closest(".pm-x"))) pmDlg.close();
    });
    pmDlg.addEventListener("close", function () {
      $(".pm-in", pmDlg).textContent = "";
      if (pmFrom && pmFrom.isConnected) pmFrom.focus();
      pmFrom = null;
    });
    return pmDlg;
  }
  function pmOpen(btn) {
    var pid = btn.getAttribute("data-pm");
    var tpl = $$("#result template.pm-data").filter(function (t) { return t.getAttribute("data-pid") === pid; })[0];
    if (!tpl) return false;
    var d = pmDialog(), box = $(".pm-in", d);
    box.textContent = "";
    box.appendChild(tpl.content.cloneNode(true));
    pmFrom = btn;
    if (d.showModal) d.showModal(); else d.setAttribute("open", "");
    /* no GSAP on the dialog itself: measuring it moves it out of the document for a moment, which drops the
       modal state; the entrance is a CSS animation (ask.css, dialog.pm[open]). */
    var x = $(".pm-x", d); if (x) x.focus();
    return true;
  }
  function runQ() { var r = $("#result"), id = r && r.getAttribute("data-run"); return id ? "?run_id=" + encodeURIComponent(id) : ""; }
  function goPlayer(pid) { if (pid) window.location.assign("/players/" + encodeURIComponent(pid) + runQ()); }

  /* ------------------------------------------------------------ charts on the face (Best deals, Our squad,
     What more money buys). The server drew every position and wrote every tooltip string (the JSON beside each
     chart, script.ctips); this only finds the nearest point, shows its strings with textContent, steps through
     points with the arrow keys, drags along the money curve, and rings one player everywhere (data-pid). */
  var ctip = null, pinned = null, selPid = null, chartIdx = new WeakMap();
  function tipsFor(svg) {
    var host = svg.closest("[data-chart]"), s = host && $("script.ctips", host);
    if (!s) return [];
    if (!s._tips) { try { s._tips = JSON.parse(s.textContent); } catch (err) { s._tips = []; } }
    return s._tips;
  }
  function tipEl() {
    if (ctip) return ctip;
    ctip = document.createElement("div");
    ctip.className = "ctip"; ctip.id = "ctip"; ctip.setAttribute("role", "status");
    document.body.appendChild(ctip);
    return ctip;
  }
  function add(p, tag, cls, text) { var e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; p.appendChild(e); return e; }
  function showTip(d, cx, cy) {
    if (!d) return;
    var el = tipEl();
    el.textContent = "";
    add(el, "div", "tv", d.head);
    if (d.name && d.sub && d.sub.indexOf(d.name) < 0) add(el, "div", "tl", d.name);
    if (d.sub) add(el, "div", "ts", d.sub);
    if (d.rows && d.rows.length) { var dl = add(el, "dl"); d.rows.forEach(function (r) { add(dl, "dt", "", r[0]); add(dl, "dd", "", r[1]); }); }
    if (d.note) add(el, "div", "tn", d.note);
    if (d.src) add(el, "div", "tsrc", "Source: " + d.src);
    var w = el.offsetWidth, h = el.offsetHeight, vw = window.innerWidth, vh = window.innerHeight;
    var x = cx + 14, y = cy - h - 12;
    if (x + w > vw - 8) x = Math.max(8, cx - w - 14);
    if (y < 8) y = Math.min(vh - h - 8, cy + 16);
    el.style.transform = "translate(" + Math.round(x) + "px," + Math.round(y) + "px)";
    el.style.visibility = "visible"; el.style.opacity = "1";
  }
  function hideTip() {
    pinned = null;
    if (ctip) { ctip.style.visibility = "hidden"; ctip.style.opacity = "0"; ctip.classList.remove("pinned"); }
    $$("#charts .hov").forEach(function (h) { h.setAttribute("cx", -20); h.setAttribute("cy", -20); });
    $$("#charts .xh").forEach(function (h) { h.setAttribute("x1", -10); h.setAttribute("x2", -10); });
  }
  function setSel(pid) {
    pid = pid == null ? null : String(pid);
    if (pid && pid === selPid) pid = null;
    selPid = pid;
    $$("#result .is-sel").forEach(function (e) { e.classList.remove("is-sel"); });
    document.documentElement.classList.toggle("ch-has-sel", !!pid);
    if (!pid) return;
    $$('#result [data-pid="' + (window.CSS && CSS.escape ? CSS.escape(pid) : pid) + '"]').forEach(function (e) { e.classList.add("is-sel"); });
  }
  /* Viewbox to screen for one SVG point, and the points of a drawing in reading order (left to right). */
  function scr(svg, x, y) { var m = svg.getScreenCTM(); return m ? { x: m.a * x + m.c * y + m.e, y: m.b * x + m.d * y + m.f, k: m.a } : { x: 0, y: 0, k: 1 }; }
  function pts(svg) {
    var c = chartIdx.get(svg);
    if (c) return c;
    c = $$(".dots circle", svg).map(function (e) { return { el: e, i: +e.getAttribute("data-i"), pid: e.getAttribute("data-pid"), x: +e.getAttribute("cx"), y: +e.getAttribute("cy") }; });
    c.sort(function (a, b) { return a.x - b.x || a.y - b.y; });
    chartIdx.set(svg, c);
    return c;
  }
  function nearest(svg, ev, xOnly) {
    var m = svg.getScreenCTM(); if (!m) return null;
    var inv = m.inverse(), px = inv.a * ev.clientX + inv.c * ev.clientY + inv.e, py = inv.b * ev.clientX + inv.d * ev.clientY + inv.f;
    var best = null, bd = Infinity;
    pts(svg).forEach(function (p) { var d = xOnly ? Math.abs(p.x - px) : (p.x - px) * (p.x - px) + (p.y - py) * (p.y - py); if (d < bd) { bd = d; best = p; } });
    if (!best || xOnly) return best;
    var lim = 22 / (m.a || 1);
    return bd <= lim * lim ? best : null;
  }
  function point(svg, p, ex, ey) {
    if (!p) return;
    svg._cur = p;
    var hov = $(".hov", svg); if (hov) { hov.setAttribute("cx", p.x); hov.setAttribute("cy", p.y); }
    var xh = $(".xh", svg); if (xh) { xh.setAttribute("x1", p.x); xh.setAttribute("x2", p.x); }
    var s = scr(svg, p.x, p.y);
    showTip(tipsFor(svg)[p.i], ex == null ? s.x : ex, ey == null ? s.y : ey);
  }
  function chartSvg(t) { return t && t.closest ? t.closest("#charts .plot svg") : null; }
  var dragging = null;
  document.addEventListener("pointermove", function (e) {
    var svg = chartSvg(e.target);
    if (dragging) { point(dragging, nearest(dragging, e, true), e.clientX, e.clientY - 30); return; }
    if (!svg || e.pointerType !== "mouse" || pinned) return;
    var curve = svg.classList.contains("csvg"), p = nearest(svg, e, curve);
    if (p) { point(svg, p, e.clientX, e.clientY); svg.style.cursor = "pointer"; }
    else { hideTip(); svg.style.cursor = ""; }
  });
  document.addEventListener("pointerout", function (e) {
    var svg = chartSvg(e.target);
    if (svg && e.pointerType === "mouse" && !dragging && !pinned && !svg.contains(e.relatedTarget)) hideTip();
  });
  document.addEventListener("pointerdown", function (e) {
    var svg = chartSvg(e.target);
    if (!svg || !svg.classList.contains("csvg")) return;
    dragging = svg;
    try { svg.setPointerCapture(e.pointerId); } catch (err) { /* old browser */ }
    point(svg, nearest(svg, e, true), e.clientX, e.clientY - 30);
  });
  document.addEventListener("pointerup", function (e) {
    if (!dragging) return;
    var svg = dragging; dragging = null;
    var p = nearest(svg, e, true);
    if (e.pointerType === "mouse") { if (p) setSel(p.pid); }
    else { pinned = svg; if (ctip) ctip.classList.add("pinned"); } /* touch: the reading stays until the next tap */
  });
  /* Click: a mouse rings the player; a tap pins his tooltip (tap him again, or anywhere else, to close). */
  function chartClick(e) {
    var svg = chartSvg(e.target);
    if (svg && !svg.classList.contains("csvg")) {
      var p = nearest(svg, e, false);
      if (!p) { hideTip(); return true; }
      if (e.pointerType === "touch" || e.pointerType === "pen") {
        if (pinned === p.el) { hideTip(); goPlayer(p.pid); return true; } /* second tap on the same dot opens his report */
        point(svg, p); pinned = p.el; tipEl().classList.add("pinned"); return true;
      }
      goPlayer(p.pid); return true;
    }
    if (svg) return true;
    var row = e.target.closest && e.target.closest("#charts [data-pid]:not(circle), #result .hanger[data-pid]");
    if (row && !e.target.closest("a, button, input, .cite, .q, summary")) {
      setSel(row.getAttribute("data-pid"));
      if (row.matches(".steps-l li")) {
        var mv = $$("#money svg").filter(function (s) { return s.getClientRects().length; })[0], i = +row.getAttribute("data-i");
        if (mv) point(mv, pts(mv).filter(function (q) { return q.i === i; })[0]);
      }
      return true;
    }
    if (pinned && !(e.target.closest && e.target.closest("#ctip"))) hideTip();
    return false;
  }
  function chartKey(e) {
    var svg = e.target && e.target.matches && e.target.matches("#charts .plot svg") ? e.target : null;
    if (svg) {
      var list = pts(svg), cur = list.indexOf(svg._cur);
      if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
        e.preventDefault();
        cur = Math.max(0, Math.min(list.length - 1, (cur < 0 ? 0 : cur + (e.key === "ArrowRight" ? 1 : -1))));
        point(svg, list[cur]); return true;
      }
      if ((e.key === "Enter" || e.key === " ") && svg._cur) {
        e.preventDefault();
        if (svg.classList.contains("csvg")) setSel(svg._cur.pid); else goPlayer(svg._cur.pid); /* a pool dot opens his report */
        return true;
      }
      return false;
    }
    var row = e.target && e.target.closest && e.target.closest("#charts [data-pid][tabindex]");
    if (row && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); setSel(row.getAttribute("data-pid")); return true; }
    return false;
  }
  document.addEventListener("focusin", function (e) {
    var svg = e.target && e.target.matches && e.target.matches("#charts .plot svg") ? e.target : null;
    if (!svg) return;
    var list = pts(svg);
    point(svg, svg._cur || list.filter(function (p) { return p.el.classList.contains("pk"); })[0] || list[0]);
  });
  document.addEventListener("focusout", function (e) {
    if (e.target && e.target.matches && e.target.matches("#charts .plot svg") && !pinned) hideTip();
  });
  /* The segments (All / Within budget / Worth more than they cost): CSS swaps the two drawings (All shows the
     over-budget layout) and dims everyone not worth more than his fee; each dot glides from where it was. */
  var dlPrev = new WeakMap();
  /* The budget sliders post through a "commit" event, once per choice: on release after a drag; with the keyboard
     when the keys stop for 700 ms, on Enter or on leaving the slider, since a range input fires "change" on every
     key press. Focus comes back to the new slider after the card is swapped. */
  var slideKbd = false, slideT = null, slideFocus = null;
  function isSlider(t) { return !!t && (t.id === "budgetIn" || t.id === "tbIn"); }
  function slideCommit(inp) {
    clearTimeout(slideT); slideT = null;
    if (!inp.isConnected || !inp.form || inp.disabled) return;
    slideFocus = slideKbd ? inp.id : null;
    if (window.htmx) window.htmx.trigger(inp.form, "commit");
  }
  document.addEventListener("pointerdown", function (e) { if (isSlider(e.target)) slideKbd = false; }, true);
  document.addEventListener("keydown", function (e) {
    if (!isSlider(e.target)) return;
    slideKbd = true;
    if (e.key === "Enter") { e.preventDefault(); slideCommit(e.target); }
  }, true);
  document.addEventListener("change", function (e) {
    if (!isSlider(e.target)) return;
    if (!slideKbd) { slideCommit(e.target); return; }
    var t = e.target; clearTimeout(slideT);
    slideT = setTimeout(function () { slideCommit(t); }, 700);
  });
  document.addEventListener("focusout", function (e) { if (isSlider(e.target) && slideT) slideCommit(e.target); });
  document.addEventListener("change", function (e) {
    if (!e.target.closest || !e.target.closest(".dl-seg")) return;
    hideTip();
    var sec = e.target.closest(".deals"); if (!sec) return;
    var was = dlPrev.get(sec) || "in", now = e.target.classList.contains("ovr") ? "all" : "in";
    dlPrev.set(sec, now);
    if (!G || !T(1) || was === now) return;
    var on = now === "all", from = on ? "lay-in" : "lay-all", into = on ? "lay-all" : "lay-in";
    $$(".deal-panel", sec).forEach(function (pn) {
      var b = $$("svg." + into, pn).filter(function (s) { return s.getBoundingClientRect().width > 0; })[0]; if (!b) return;
      var sz = (b.getAttribute("class").match(/sz-[wmn]/) || [""])[0], a = $("svg." + from + "." + sz, pn); if (!a) return;
      var old = {};
      $$(".dots circle", a).forEach(function (c) { old[c.getAttribute("data-i")] = [c.getAttribute("cx"), c.getAttribute("cy")]; });
      $$(".dots circle", b).forEach(function (c) {
        var o = old[c.getAttribute("data-i")];
        if (o) G.fromTo(c, { attr: { cx: o[0], cy: o[1] } }, { attr: { cx: c.getAttribute("cx"), cy: c.getAttribute("cy") }, duration: T(0.6), ease: "expo.inOut" });
      });
      var labs = $$(".lab, .lead, .beyond, .strip", b), axes = $$(".axt, .gr, .tk", b);
      if (labs.length) G.fromTo(labs, { autoAlpha: 0 }, { autoAlpha: 1, duration: T(0.4), delay: T(0.35) });
      if (axes.length) G.fromTo(axes, { autoAlpha: 0.2 }, { autoAlpha: 1, duration: T(0.45), ease: "power2.out" });
    });
  });
  /* Entrance: each chart draws in the first time it scrolls into view. Reduced motion shows the final state. */
  var chartIO = null;
  function chartsIn() {
    selPid = null; document.documentElement.classList.remove("ch-has-sel"); hideTip();
    var cs = $$("#charts .chart");
    if (!cs.length || !G || !T(1)) return;
    var play = function (sec) {
      $$(".plot svg", sec).forEach(function (svg) {
        if (svg.classList.contains("csvg")) {
          var path = $(".stepl", svg), len = path && path.getTotalLength ? path.getTotalLength() : 0;
          if (len) G.fromTo(path, { strokeDasharray: len, strokeDashoffset: len }, { strokeDashoffset: 0, duration: T(0.9), ease: "expo.out", clearProps: "strokeDasharray,strokeDashoffset" });
        }
        var dots = $$(".dots circle", svg);
        if (dots.length) G.from(dots, { attr: { r: 0 }, duration: T(0.35), ease: "expo.out", stagger: { amount: T(0.4), from: "start" }, delay: T(0.15) });
      });
      var bars = $$(".sq-lb .mb i, .places li", sec);
      if (bars.length) G.from(bars, { autoAlpha: 0, x: T(-6), duration: T(0.4), ease: "expo.out", stagger: T(0.015) });
    };
    if (!("IntersectionObserver" in window)) { cs.forEach(play); return; }
    if (chartIO) chartIO.disconnect();
    chartIO = new IntersectionObserver(function (es) {
      es.forEach(function (en) { if (en.isIntersecting) { chartIO.unobserve(en.target); play(en.target); } });
    }, { rootMargin: "0px 0px -15% 0px" });
    cs.forEach(function (c) { chartIO.observe(c); });
  }

  /* Scatter tooltip: the name and the two figures, as the server wrote them on the dot. */
  document.addEventListener("pointerover", function (e) {
    var c = e.target.closest && e.target.closest("#scatter circle[data-n]");
    if (!c) return;
    var tip = $("#tip"); if (!tip) return;
    tip.innerHTML = "";
    var b = document.createElement("b"); b.textContent = c.getAttribute("data-n"); tip.appendChild(b);
    tip.appendChild(document.createElement("br"));
    tip.appendChild(document.createTextNode("Price " + c.getAttribute("data-p") + ", in 2 years " + c.getAttribute("data-e")));
    var r = c.getBoundingClientRect();
    tip.style.left = Math.min(r.left + r.width / 2 + 12, window.innerWidth - tip.offsetWidth - 12) + "px";
    tip.style.top = (r.top - 10) + "px";
    to(tip, { autoAlpha: 1, duration: T(0.15) });
  });
  document.addEventListener("pointerout", function (e) {
    if (e.target.closest && e.target.closest("#scatter circle[data-n]")) to("#tip", { autoAlpha: 0, duration: T(0.15) });
  });

  /* HTMX: lift the shirts while a question solves; a club rule switch moves its thumb at once. */
  document.addEventListener("htmx:beforeRequest", function (e) {
    var elt = e.detail.elt;
    /* Club rule switches (non-EU cap, age, foot, over 29, squad places): move the thumb at once; the re-solve
       answer re-hangs the shirts, and a failed one puts the thumb back (the "fail" hook, revertSeg). This runs here,
       not on click: htmx handles the click first and hx-disabled-elt has disabled every switch by then. */
    if (elt && elt.matches && elt.matches(".rules .mini-seg button") && elt.getAttribute("aria-pressed") !== "true") {
      var rs = elt.parentNode, rb = $$("button", rs);
      rs.setAttribute("data-prev", String(rb.findIndex(function (b) { return b.getAttribute("aria-pressed") === "true"; })));
      rb.forEach(function (b) { b.setAttribute("aria-pressed", String(b === elt)); });
      placeThumb(rs, true);
    }
    if (elt && elt.id === "askForm") {
      hideFlash();
      var hs = $$("#result .hanger");
      if (hs.length) to(hs, { y: T(-10), autoAlpha: 0.25, duration: T(0.35), ease: "power2.in", stagger: T(0.05) });
      if ($("#why")) to("#why", { autoAlpha: 0.2, duration: T(0.3) });
    }
  });
  document.addEventListener("htmx:afterRequest", function (e) {
    var el = e.detail && e.detail.elt;
    /* hx-disabled-elt turns Solve back on when the (now instant) POST returns: keep it off while progress shows. */
    if (el && (el.id === "askForm" || el.id === "result") && $("#result.progress")) window.setTimeout(function () { if ($("#result.progress")) setBusy(true); }, 0);
    /* An x in the "Remembered" list removed its line: the chip counts what is left, and goes when nothing is. */
    var mem = el && el.closest && el.closest("details.mem");
    if (mem && e.detail.successful) window.setTimeout(function () {
      var n = mem.querySelectorAll(".mem-pop li").length, s = mem.querySelector("summary");
      if (!n) { mem.remove(); return; }
      s.firstChild.nodeValue = "Remembered: " + n;
    }, 0);
  });
  /* Reveal re-renders the whole answer and its outcome card sits at the foot of it, far below the button: bring the
     card into view (and focus its heading) so the click visibly does something. */
  document.addEventListener("htmx:afterSettle", function (e) {
    var d = e.detail || {}, pi = d.pathInfo || {}, rc = d.requestConfig || {};
    var path = pi.requestPath || rc.path || "";
    if (path.indexOf("/reveal/") !== 0) return;
    var card = $("#result section.reveal");
    if (!card) return;
    var still = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    card.scrollIntoView({ behavior: still ? "auto" : "smooth", block: "start" });
    var h = card.querySelector("[id^='reveal-h-']");
    if (h) { h.setAttribute("tabindex", "-1"); h.focus({ preventScroll: true }); }
  });

  /* ------------------------------------------------------------ the shell's hook points (js/shell.js) */
  TDA.on("boot", function () { fitQ($("#qInput")); hangIntro(); chartsIn(); });
  TDA.on("click:chart", function (e) { return !!chartClick(e); });
  TDA.on("click", function (e) {
    var t = e.target;
    /* The "Remembered" list closes on a click anywhere else (it does not consume the click). */
    $$("details.mem[open]").forEach(function (d) { if (!d.contains(t)) d.open = false; });
    /* An example asks through #askForm: the question box shows what was asked, Solve spins, and
       hx-disabled-elt turns every example off until the answer lands (an ask takes 7 to 14 s). */
    var ex = t.closest(".examples [data-ask]"), af = $("#askForm"), qi = $("#qInput");
    if (ex && af && qi && window.htmx) {
      e.preventDefault();
      var sb = $("#solveBtn");
      if (ex.disabled || (sb && sb.disabled)) return true;
      qi.value = ex.getAttribute("data-ask") || ""; fitQ(qi);
      if (af.requestSubmit) af.requestSubmit(); else window.htmx.trigger(af, "submit");
      return true;
    }
    var stt = t.closest("#stepsT");
    if (stt) { toggleSteps(stt); return true; }
    var rlt = t.closest("#rulesT");
    if (rlt) { toggleRules(rlt); return true; }
    var pmb = t.closest(".pm-open");
    if (pmb && pmOpen(pmb)) { e.preventDefault(); return true; }
    return false;
  });
  TDA.on("escape", function () {
    var mem = $("details.mem[open]");
    if (mem) { mem.open = false; mem.querySelector("summary").focus(); return true; }
    if (ctip && ctip.style.visibility === "visible") { hideTip(); return true; }
    if (selPid) { setSel(null); return true; }
    return false;
  });
  TDA.on("keydown:early", function (e) { return !!chartKey(e); });
  TDA.on("keydown", function (e) {
    if (e.target && e.target.id === "qInput" && e.key === "Enter" && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      var f = $("#askForm"), sb0 = $("#solveBtn");
      if (f && !(sb0 && sb0.disabled)) { if (f.requestSubmit) f.requestSubmit(); else f.submit(); } /* no second ask while one runs */
    }
  });
  TDA.on("input", function (e) {
    if (e.target.id === "qInput") fitQ(e.target);
    if (e.target.id === "budgetIn" || e.target.id === "tbIn") budgetInput(e.target);
  });
  TDA.on("resize", function () { fitQ($("#qInput")); });
  TDA.on("beforeSwap", function (e) {
    var tg = e.detail.target;
    if (tg.id === "result" && tg.classList.contains("progress") && /^\s*<div id="result" class="result progress"/.test(e.detail.serverResponse || "")) {
      e.detail.shouldSwap = false; progressMorph(tg, e.detail.serverResponse); return true;
    }
    if (tg.id === "result" && F) flipState = F.getState("#result .hanger");
    return false;
  });
  TDA.on("load", function (el) {
    if (el.id === "result") {
      if (el.classList.contains("progress")) { progressIn(el); return true; }
      setBusy(false); rehang();
      if (slideFocus) { var sl = document.getElementById(slideFocus); slideFocus = null; if (sl && !sl.disabled) sl.focus(); }
      return true;
    }
    if (el.id === "explain") { fromTo(el, { autoAlpha: 0, y: T(8) }, { autoAlpha: 1, y: 0, duration: T(0.4), ease: "expo.out" }); return true; }
    return false;
  });
  TDA.on("historyRestore:early", function () {
    if ($("#result.progress")) { window.location.reload(); return true; } /* a snapshot taken mid-ask would poll again */
    return false;
  });
  TDA.on("historyRestore", function () {
    var lifted = $$("#result .hanger, #why");
    if (!lifted.length) return;
    if (G) { G.killTweensOf(lifted); G.set(lifted, { clearProps: "transform,opacity,visibility" }); }
    else lifted.forEach(function (el) { el.style.transform = ""; el.style.opacity = ""; el.style.visibility = ""; });
  });
  TDA.on("fail", function (e, msg) {
    var elt = e.detail && e.detail.elt;
    if (elt && elt.id === "result" && elt.classList.contains("progress")) { progressFail(elt, msg); return true; }
    var sec = elt && elt.closest ? elt.closest(".explain-pending") : null;
    if (sec && explainFailed(sec, msg)) return true;
    if (elt && elt.closest && elt.closest("#askForm")) restoreHangers();
    var rseg = elt && elt.closest ? elt.closest(".rules .mini-seg") : null;
    if (rseg) revertSeg(rseg);
    return false;
  });
})();
