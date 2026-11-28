/* Transfer Decision Agent control panel, the shell: motion and small interactions on every page.
   Every word and number on screen is rendered by the server (Jinja). This file positions, animates and
   toggles: help popovers (with their Simple / Expert tabs), cite marks, the sidebar (collapse to an icon rail, the
   club drawer) and its menu (clock, theme), the "Show the working" panels, the date picker that posts the clock
   form, the toast's host and the error flash. All durations, staggers, delays and offsets go through T(), which
   returns 0 under reduced motion.
   Page scripts (js/ask.js, js/queue.js, js/runs.js, js/backtest.js, linked by each page's {% block page_js %})
   load after this one and use window.TDA: the shared helpers, and TDA.on(point, fn) to run at a fixed point
   of the shell's own handlers, so the order of one click, key or swap stays one ordered list. A handler that
   returns true at a stopping point ends that event's handling there, as the inline code it came from did.
   Points: boot, click:chart, click, click:late, escape, keydown:early, keydown, input, resize, beforeSwap, load,
   afterSettle, historyRestore:early, historyRestore, fail. */
(function () {
  "use strict";

  var RM = window.matchMedia("(prefers-reduced-motion: reduce)");
  var T = function (s) { return RM.matches ? 0 : s; };
  var $ = function (s, r) { return (r || document).querySelector(s); };
  var $$ = function (s, r) { return Array.prototype.slice.call((r || document).querySelectorAll(s)); };
  var G = window.gsap;
  var F = window.Flip;
  if (G && F) G.registerPlugin(F);

  /* Page hooks (see the header): run(point, ...args) calls each handler in the order the page scripts added them,
     and stops at the first that returns true. */
  var hooks = {};
  function on(point, fn) { (hooks[point] = hooks[point] || []).push(fn); }
  function run(point) {
    var fns = hooks[point]; if (!fns) return false;
    var args = Array.prototype.slice.call(arguments, 1);
    for (var i = 0; i < fns.length; i++) if (fns[i].apply(null, args) === true) return true;
    return false;
  }

  /* gsap is vendored; if it ever fails to load, every motion becomes an instant set. */
  var to = function (t, v) { if (G) return G.to(t, v); };
  var fromTo = function (t, a, b) { if (G) return G.fromTo(t, a, b); };
  var set = function (t, v) { if (G) G.set(t, v); };

  var store = {
    get: function (k) { try { return window.localStorage.getItem(k); } catch (e) { return null; } },
    set: function (k, v) { try { window.localStorage.setItem(k, v); } catch (e) { /* storage off */ } },
    del: function (k) { try { window.localStorage.removeItem(k); } catch (e) { /* storage off */ } }
  };
  /* Each "?" leaf has its own Simple/Expert tabs, so a page-wide "tda-mode" key left in a browser is removed. */
  store.del("tda-mode");

  /* Ease a text change: fade the old words out, swap, fade the new ones in. */
  function easeText(el, text) {
    if (!el || el.textContent === text) return;
    if (!G || !T(1)) { el.textContent = text; return; }
    G.to(el, { autoAlpha: 0, y: T(-4), duration: T(0.14), ease: "power2.in", onComplete: function () {
      el.textContent = text;
      G.fromTo(el, { autoAlpha: 0, y: T(5) }, { autoAlpha: 1, y: 0, duration: T(0.32), ease: "expo.out" });
    } });
  }

  /* ------------------------------------------------------------ help popover (.q) */
  /* One leaf (#pop) for every "?". The button carries the words: data-h (title), data-b (Simple), data-s
     (source) and, when the term has one, data-x (Expert lines as JSON: a string is a sentence, {f} a formula).
     With Expert text the leaf opens on the Simple tab and focus moves to that tab, so the tabs are reachable
     from the keyboard; arrows, Home and End switch tabs, Tab stays inside the leaf, and Esc or a close hands
     focus back to the "?". Without it the leaf is the plain one: no tabs, focus stays on the button. */
  var popFor = null;
  function expertLines(btn) {
    var raw = btn.getAttribute("data-x");
    if (!raw) return null;
    try { var v = JSON.parse(raw); return Array.isArray(v) && v.length ? v : null; } catch (e) { return null; }
  }
  function fillExpert(box, lines) {
    box.textContent = "";
    lines.forEach(function (ln) {
      var f = ln && typeof ln === "object" && typeof ln.f === "string";
      var el = document.createElement(f ? "code" : "p");
      el.textContent = f ? ln.f : String(ln);
      box.appendChild(el);
    });
  }
  /* Below the button, or above it when there is no room; always 16px inside the viewport. */
  function popPlace(btn, pop) {
    var r = btn.getBoundingClientRect();
    var pw = pop.offsetWidth, ph = pop.offsetHeight;
    var x = Math.min(Math.max(16, r.left + r.width / 2 - pw / 2), window.innerWidth - pw - 16);
    var y = r.bottom + 10, below = true;
    if (y + ph > window.innerHeight - 12) { y = Math.max(12, r.top - ph - 10); below = false; }
    return { x: x, y: y, below: below, ox: r.left + r.width / 2 - x };
  }
  function popTabs() { return $$("#popTabs [role=tab]"); }
  function popFocusables() {
    if (!$("#popTabs") || $("#popTabs").hidden) return [];
    var on = popTabs().filter(function (b) { return b.getAttribute("aria-selected") === "true"; })[0];
    var pn = $$("#pop .pop-pn").filter(function (p) { return !p.hidden; })[0];
    return [on, pn].filter(Boolean);
  }
  function selectPopTab(tab, animate) {
    var pop = $("#pop"), tabs = $("#popTabs");
    if (!pop || !tab || tab.getAttribute("aria-selected") === "true") return;
    var h0 = pop.offsetHeight;
    popTabs().forEach(function (b) {
      var on = b === tab;
      b.setAttribute("aria-selected", String(on));
      b.tabIndex = on ? 0 : -1;
      var pn = document.getElementById(b.getAttribute("aria-controls"));
      if (pn) pn.hidden = !on;
    });
    placeThumb(tabs, animate);
    var pn = document.getElementById(tab.getAttribute("aria-controls"));
    if (!popFor) return;
    /* The panels differ in height: ease the leaf to the new height and keep it beside its button. */
    pop.style.height = "";
    var p = popPlace(popFor, pop), h1 = pop.offsetHeight;
    if (!animate || !G) { pop.style.left = p.x + "px"; pop.style.top = p.y + "px"; return; }
    G.fromTo(pop, { height: h0 }, { height: h1, top: p.y, left: p.x, duration: T(0.4), ease: "expo.out", clearProps: "height" });
    if (pn) G.fromTo(pn, { autoAlpha: 0, y: T(4) }, { autoAlpha: 1, y: 0, duration: T(0.3), ease: "expo.out", delay: T(0.05), clearProps: "opacity,visibility,transform" });
  }
  function openPop(btn) {
    var pop = $("#pop");
    if (!pop) return;
    if (popFor === btn) { closePop(); return; }
    closePop(true);
    $("#popH").textContent = btn.getAttribute("data-h") || "";
    var pb = $("#popB"), px = $("#popX"), tabs = $("#popTabs");
    pb.textContent = btn.getAttribute("data-b") || "";
    var s = btn.getAttribute("data-s");
    $("#popS").textContent = s ? "Source: " + s : "";
    var lines = expertLines(btn);
    pop.classList.toggle("tabbed", !!lines);
    if (tabs) tabs.hidden = !lines;
    /* Simple first on every open. Without Expert text the body is a plain block, not a tab panel. */
    popTabs().forEach(function (b, i) { b.setAttribute("aria-selected", String(i === 0)); b.tabIndex = i === 0 ? 0 : -1; });
    if (lines) { fillExpert(px, lines); pb.setAttribute("role", "tabpanel"); pb.tabIndex = 0; }
    else { px.textContent = ""; pb.removeAttribute("role"); pb.removeAttribute("tabindex"); }
    px.hidden = true; pb.hidden = false;
    pop.style.height = "";
    pop.style.visibility = "hidden"; pop.style.display = "block";
    if (lines) placeThumb(tabs, false);
    var p = popPlace(btn, pop);
    pop.style.left = p.x + "px"; pop.style.top = p.y + "px";
    btn.setAttribute("aria-expanded", "true"); popFor = btn;
    /* Visible from the first frame (opacity carries the fade) so the tab can take focus now: a
       visibility:hidden element cannot be focused. */
    if (G) G.killTweensOf(pop);
    pop.style.visibility = "visible";
    if (G) G.fromTo(pop, { opacity: 0, y: T(p.below ? -6 : 6), scale: RM.matches ? 1 : 0.97, transformOrigin: p.ox + "px " + (p.below ? "0%" : "100%") },
      { opacity: 1, y: 0, scale: 1, duration: T(0.32), ease: "expo.out" });
    if (lines) { var first = popTabs()[0]; if (first) first.focus({ preventScroll: true }); }
  }
  function closePop(instant) {
    if (!popFor) return;
    var btn = popFor, pop = $("#pop");
    btn.setAttribute("aria-expanded", "false"); popFor = null;
    /* Focus inside the leaf goes back to its "?", never to <body>. */
    if (pop && pop.contains(document.activeElement)) btn.focus({ preventScroll: true });
    if (G) G.to(pop, { autoAlpha: 0, y: T(-4), duration: instant ? 0 : T(0.18), ease: "power2.in" });
    else pop.style.visibility = "hidden";
  }
  function popKey(e) {
    var tabs = popTabs(), i = tabs.indexOf(e.target);
    if (i >= 0 && ["ArrowLeft", "ArrowRight", "Home", "End"].indexOf(e.key) >= 0) {
      e.preventDefault();
      var n = tabs.length;
      var j = e.key === "Home" ? 0 : e.key === "End" ? n - 1 : (i + (e.key === "ArrowRight" ? 1 : -1) + n) % n;
      selectPopTab(tabs[j], true);
      tabs[j].focus({ preventScroll: true });
      return;
    }
    if (e.key === "Tab") {
      var f = popFocusables();
      if (!f.length) return;
      var k = f.indexOf(e.target);
      e.preventDefault();
      f[e.shiftKey ? (k <= 0 ? f.length - 1 : k - 1) : (k < 0 || k >= f.length - 1 ? 0 : k + 1)].focus({ preventScroll: true });
    }
  }

  /* ------------------------------------------------------------ cite popovers (.cite) */
  function closeCites(except) {
    $$(".cite.is-open").forEach(function (c) {
      if (c === except) return;
      c.classList.remove("is-open");
      var b = $(".cite-btn", c); if (b) b.setAttribute("aria-expanded", "false");
    });
  }

  /* ------------------------------------------------------------ segmented thumbs and tab ink */
  /* The header menu's segments (.mseg) are radio menu items (aria-checked), the help leaf's are tabs
     (aria-selected); the in-page ones use aria-pressed. */
  function placeThumb(seg, animate) {
    if (!seg) return;
    var on = $('[aria-pressed="true"], [aria-checked="true"], [aria-selected="true"]', seg), th = $(".thumb", seg);
    if (!on || !th) return;
    var v = { x: on.offsetLeft - (seg.classList.contains("mini-seg") ? 2 : 0), width: on.offsetWidth, left: 0 };
    if (animate && G) G.to(th, Object.assign(v, { duration: T(0.45), ease: "expo.out" }));
    else set(th, v);
  }
  /* ------------------------------------------------------------ the working (Ask) and the checks (Backtest) */
  /* Each page has its own "Show the working" button (.work-btn, aria-controls names the panel). The panel is
     height 0 and inert while closed, so its "?" buttons are not tab stops. Open panels stay open across an
     HTMX swap of #result and a clock change (openWork carries their ids over the swap). */
  var openWork = [];
  function setWork(btn, open, animate) {
    var el = btn && document.getElementById(btn.getAttribute("aria-controls"));
    if (!el) return;
    btn.setAttribute("aria-expanded", String(open));
    var lbl = $(".sw-lbl", btn), want = btn.getAttribute(open ? "data-hide" : "data-show");
    if (lbl && want) { if (animate) easeText(lbl, want); else lbl.textContent = want; }
    el.inert = !open;
    var was = el.classList.contains("is-open");
    /* On Ask the working sits below the pitch and the club rules, off screen: a click that opens it brings it up,
       so the button visibly does something. Skipped when the panel's top is already on screen. */
    if (animate && open && !was) {
      var top = el.getBoundingClientRect().top;
      if (top > window.innerHeight * 0.7 || top < 0) el.scrollIntoView({ behavior: RM.matches ? "auto" : "smooth", block: "start" });
    }
    if (!animate || !G || was === open) {
      el.classList.toggle("is-open", open);
      if (open) drawExpert(el);
      return;
    }
    if (open) {
      el.classList.add("is-open");
      G.fromTo(el, { height: 0 }, { height: "auto", duration: T(0.7), ease: "expo.out", clearProps: "height" });
      G.fromTo($$(".ex-card", el), { autoAlpha: 0, y: T(16) }, { autoAlpha: 1, y: 0, stagger: T(0.06), duration: T(0.6), ease: "expo.out", delay: T(0.05) });
      drawExpert(el);
    } else {
      G.to(el, { height: 0, duration: T(0.45), ease: "power3.inOut", onComplete: function () {
        el.classList.remove("is-open");
        G.set(el, { clearProps: "height" });
      } });
    }
  }
  function syncWork(root) {
    $$(".work-btn", root).forEach(function (b) { setWork(b, openWork.indexOf(b.getAttribute("aria-controls")) >= 0, false); });
  }
  function keepWork() { openWork = $$(".expert.is-open").map(function (el) { return el.id; }); }

  /* Charts inside Expert draw in the first time they are opened. */
  function drawExpert(el) {
    if (!el || el.getAttribute("data-drawn") === "1" || !G) return;
    el.setAttribute("data-drawn", "1");
    var sc = $("#scatter", el);
    if (sc) G.from($$("circle", sc), { scale: 0, transformOrigin: "50% 50%", duration: T(0.5), ease: "back.out(2)", stagger: { each: T(0.008), from: "random" }, delay: T(0.15) });
    var cal = $("#cal", el);
    if (cal) {
      var ln = $(".ln", cal), len = ln && ln.getTotalLength ? ln.getTotalLength() : 400;
      if (ln) G.fromTo(ln, { strokeDasharray: len, strokeDashoffset: len }, { strokeDashoffset: 0, duration: T(1.2), ease: "expo.out", delay: T(0.1) });
      G.from($$(".dt", cal), { scale: 0, transformOrigin: "50% 50%", stagger: T(0.08), duration: T(0.5), ease: "back.out(2)", delay: T(0.3) });
    }
    var sens = $$(".sens .c, .sweep .c", el);
    if (sens.length) G.from(sens, { autoAlpha: 0, scale: RM.matches ? 1 : 0.92, duration: T(0.4), ease: "expo.out", stagger: T(0.025), delay: T(0.2) });
  }

  /* ------------------------------------------------------------ theme */
  function curTheme() {
    return document.documentElement.getAttribute("data-theme") || (window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
  }
  function paintTheme(animate) {
    var seg = $("#themeSeg"); if (!seg) return;
    var cur = curTheme();
    $$("button", seg).forEach(function (b) { b.setAttribute("aria-checked", String(b.getAttribute("data-theme-set") === cur)); });
    placeThumb(seg, animate);
  }
  function setTheme(nx) {
    if (nx !== "light" && nx !== "dark") return;
    if (nx === curTheme()) return;
    var flip = function () { document.documentElement.setAttribute("data-theme", nx); store.set("tda-theme", nx); };
    /* The thumb moves at once; the page dims, flips and comes back. */
    var seg = $("#themeSeg");
    if (seg) { $$("button", seg).forEach(function (b) { b.setAttribute("aria-checked", String(b.getAttribute("data-theme-set") === nx)); }); placeThumb(seg, true); }
    if (!G || !T(1)) { flip(); return; }
    G.to("main", { autoAlpha: 0.25, duration: T(0.15), ease: "power1.in", onComplete: function () {
      flip(); G.to("main", { autoAlpha: 1, duration: T(0.35), ease: "power2.out" });
    } });
  }

  /* ------------------------------------------------------------ date picker */
  var MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
  /* The picker holds a pending date (pend): a day, a quick step (-1 year, -1 month, +1 month, +1 year) or "Latest data" only
     moves it, and Save posts it through the clock form. Cancel, Esc or a click outside leave the clock as it was. */
  var dpOpen = false, viewM = null, pend = null;
  function parseISO(s) { if (!s) return null; var p = s.split("-"); return new Date(+p[0], +p[1] - 1, +p[2]); }
  function iso(d) { return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0"); }
  function dpBounds() {
    var b = $("#dateBtn"); if (!b) return {};
    var today = parseISO(b.getAttribute("data-today")) || new Date();
    var end = parseISO(b.getAttribute("data-end"));
    var max = end && end < today ? end : today;
    /* min: the first day the clock accepts (settings.data_start); without it only the server refuses earlier dates. */
    return { cur: parseISO(b.getAttribute("data-cur")) || max, end: end, today: today, max: max, min: parseISO(b.getAttribute("data-start")) };
  }
  function outside(d, B) { return d > B.max || (B.min && d < B.min); }
  function renderDp() {
    var dp = $("#dp"), B = dpBounds();
    var y = viewM.getFullYear(), mo = viewM.getMonth();
    var first = (new Date(y, mo, 1).getDay() + 6) % 7, days = new Date(y, mo + 1, 0).getDate();
    var g = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"].map(function (w) { return '<span class="w" aria-hidden="true">' + w + "</span>"; }).join("");
    for (var i = 0; i < first; i++) g += "<span></span>";
    for (var d = 1; d <= days; d++) {
      var dt = new Date(y, mo, d), early = !!(B.min && dt < B.min), dis = dt > B.max || early, sel = pend && dt.getTime() === pend.getTime(), now = B.cur && dt.getTime() === B.cur.getTime(), isEnd = B.end && dt.getTime() === B.end.getTime();
      g += '<button type="button" ' + (dis ? "disabled " : "") + 'class="' + (sel ? "sel " : "") + (now ? "now " : "") + (isEnd ? "end" : "") + '" data-d="' + iso(dt) + '" aria-pressed="' + (sel ? "true" : "false") + '" aria-label="' + d + " " + MONTHS[mo] + " " + y + (early ? ", before the data starts" : (dis ? ", after the data ends" : "")) + (now ? ", current" : "") + '">' + d + "</button>";
    }
    var step = function (k, lbl) { var to = dpStep(k); return '<button type="button" data-dp="' + k + '"' + (to ? "" : " disabled") + ">" + lbl + "</button>"; };
    var same = B.cur && pend && pend.getTime() === B.cur.getTime();
    var lastM = B.max.getFullYear() * 12 + B.max.getMonth(), thisM = y * 12 + mo, firstM = B.min ? B.min.getFullYear() * 12 + B.min.getMonth() : null;
    var endLbl = B.end ? "Data ends " + B.end.getDate() + " " + MONTHS[B.end.getMonth()].slice(0, 3) + " " + B.end.getFullYear() : "Latest data: today";
    dp.innerHTML = '<div class="dp-h"><button type="button" aria-label="Previous month" data-dp="prev"' + (firstM !== null && thisM <= firstM ? " disabled" : "") + '><svg aria-hidden="true"><use href="#i-l"/></svg></button><span>' + MONTHS[mo] + " " + y +
      '</span><button type="button" aria-label="Next month" data-dp="next"' + (thisM >= lastM ? " disabled" : "") + '><svg aria-hidden="true"><use href="#i-r"/></svg></button></div><div class="dp-g">' + g +
      '</div><div class="dp-q" role="group" aria-label="Move the date">' + step("y-1", "-1 year") + step("m-1", "-1 month") + step("m+1", "+1 month") + step("y+1", "+1 year") +
      '</div><div class="dp-f"><span>' + endLbl + '</span><button type="button" data-dp="latest">Latest data</button></div>' +
      '<p class="dp-sel" aria-live="polite">New date: <b>' + dlbl(pend) + "</b>" + (same ? " (no change)" : "") + "</p>" +
      '<div class="dp-a"><button type="button" class="btn btn-ghost btn-sm" data-dp="cancel">Cancel</button><button type="button" class="btn btn-primary btn-sm" data-dp="save"' + (same ? " disabled" : "") + ">Save</button></div>";
  }
  function dlbl(d) { return d ? d.getDate() + " " + MONTHS[d.getMonth()].slice(0, 3) + " " + d.getFullYear() : "not set"; }
  /* A quick step from the pending date, or null when it would pass the last day with data or fall before the first
     day the clock accepts (no clamping at either end). A month step keeps the day where it can and lands on the
     month's last day where it cannot (31 Jan + 1 month is 28 or 29 Feb). */
  function dpStep(k) {
    if (!pend) return null;
    var B = dpBounds(), y = pend.getFullYear(), mo = pend.getMonth() + ({ "y-1": -12, "m-1": -1, "m+1": 1 }[k] || 12);
    var last = new Date(y, mo + 1, 0).getDate(), to = new Date(y, mo, Math.min(pend.getDate(), last));
    return outside(to, B) ? null : to;
  }
  /* Move the pending date, show its month and keep focus in the picker (the button that was used, or the day). */
  function dpSet(d, keep) {
    var dir = d && viewM ? (d.getFullYear() * 12 + d.getMonth()) - (viewM.getFullYear() * 12 + viewM.getMonth()) : 0;
    pend = d; viewM = new Date(d.getFullYear(), d.getMonth(), 1);
    renderDp();
    var f = keep && !$('#dp [data-dp="' + keep + '"]').disabled ? $('#dp [data-dp="' + keep + '"]') : $('#dp .dp-g button[data-d="' + iso(d) + '"]');
    if (f) f.focus();
    if (dir && G) G.fromTo($("#dp .dp-g"), { x: T((dir > 0 ? 1 : -1) * 16), autoAlpha: 0 }, { x: 0, autoAlpha: 1, duration: T(0.3), ease: "expo.out" });
  }
  function slideDp(dir) {
    var g = $("#dp .dp-g");
    if (!G || !g) { renderDp(); return; }
    G.to(g, { x: T(-dir * 16), autoAlpha: 0, duration: T(0.12), onComplete: function () {
      renderDp(); G.fromTo($("#dp .dp-g"), { x: T(dir * 16), autoAlpha: 0 }, { x: 0, autoAlpha: 1, duration: T(0.3), ease: "expo.out" });
    } });
  }
  function openDp() {
    var dp = $("#dp"), btn = $("#dateBtn"); if (!dp || !btn) return;
    var B = dpBounds(); pend = B.cur; viewM = new Date(B.cur.getFullYear(), B.cur.getMonth(), 1);
    renderDp();
    var r = btn.getBoundingClientRect();
    dp.style.left = Math.max(16, Math.min(r.left, window.innerWidth - 316)) + "px";
    /* The menu sits at the foot of the sidebar: open above the date button when the space below is short. */
    var h = dp.offsetHeight, up = r.bottom + 10 + h > window.innerHeight - 8 && r.top - 10 - h >= 8;
    dp.style.top = (up ? r.top - 10 - h : r.bottom + 10) + "px";
    dpOpen = true; btn.setAttribute("aria-expanded", "true");
    /* Visible at once (only opacity eases), so focus can land on a day in this same tick. */
    if (G) { G.killTweensOf(dp); G.set(dp, { visibility: "visible" }); G.fromTo(dp, { opacity: 0, y: T(up ? 8 : -8), scale: RM.matches ? 1 : 0.98, transformOrigin: up ? "20% 100%" : "20% 0" }, { opacity: 1, y: 0, scale: 1, duration: T(0.35), ease: "expo.out" }); }
    else dp.style.visibility = "visible";
    var f = $(".dp-g .sel", dp) || $(".dp-g button:not(:disabled)", dp); if (f) f.focus();
  }
  function closeDp(refocus) {
    if (!dpOpen) return; dpOpen = false;
    if (refocus) { var db = $("#dateBtn"); if (db) db.focus(); }
    var btn = $("#dateBtn"); if (btn) btn.setAttribute("aria-expanded", "false");
    if (G) G.to("#dp", { autoAlpha: 0, y: T(-6), duration: T(0.16), ease: "power2.in" });
    else $("#dp").style.visibility = "hidden";
  }
  /* Save: post the pending date through the clock form (no advance_days: requestSubmit without a submitter).
     The label and hidden input change before the POST; clockPrev keeps what they held, so a refused date (a 400,
     no answer, a timeout) puts them back (restoreClock, from onFail). A swap of the body clears it. */
  function pickDate(isoDate) {
    closeDp();
    var inp = $("#clockDate"), form = $("#clockForm"), lbl = $("#dateLbl"); if (!inp || !form) return;
    var d = parseISO(isoDate);
    clockPrev = { val: inp.value, lbl: lbl ? lbl.textContent : null };
    easeText(lbl, d.getDate() + " " + MONTHS[d.getMonth()].slice(0, 3) + " " + d.getFullYear());
    inp.value = isoDate;
    clockChanged = true;
    if (form.requestSubmit) form.requestSubmit(); else form.submit();
  }
  function restoreClock() {
    var p = clockPrev; clockPrev = null; clockChanged = false;
    if (!p) return;
    var inp = $("#clockDate"), lbl = $("#dateLbl");
    if (inp) inp.value = p.val;
    if (lbl && p.lbl !== null) {
      /* an ease to the refused date may still be running: stop it first, or it lands after the restore */
      if (G) { G.killTweensOf(lbl); G.set(lbl, { clearProps: "opacity,visibility,transform" }); }
      easeText(lbl, p.lbl);
    }
  }
  var clockChanged = false, clockPrev = null;

  /* ------------------------------------------------------------ sidebar menu (clock and view) */
  /* One menu button at the foot of the sidebar opens a card to the right of the sidebar, bottom-aligned with the
     button (a full-width sheet under the bar on phones), holding the clock row and Theme.
     Esc and an outside click close it; focus goes to its first item on open and back to the button on a
     keyboard close. Arrow keys, Home and End move through the items; Tab walks them in order and closes the
     menu when focus leaves it. The date picker opens from inside and counts as inside. */
  var menuOpen = false;
  function menuItems() {
    return $$('#hmenu [role="menuitem"], #hmenu [role="menuitemradio"]').filter(function (b) { return !b.disabled && b.offsetParent !== null; });
  }
  function openMenu() {
    var mn = $("#hmenu"), btn = $("#menuBtn"); if (!mn || !btn || menuOpen) return;
    closePop(true); closeCites();
    menuOpen = true; btn.setAttribute("aria-expanded", "true");
    $$(".mseg", mn).forEach(function (s) { placeThumb(s, false); });
    var sheet = window.innerWidth <= 900;
    if (G) {
      /* Visible at once (only opacity eases), so focus can move into the menu in this same tick. */
      G.killTweensOf(mn); /* a close still easing out must not hide the menu again */
      G.set(mn, { visibility: "visible" });
      G.fromTo(mn, { opacity: 0, x: sheet ? 0 : T(-6), y: sheet ? T(-6) : 0, scale: RM.matches || sheet ? 1 : 0.98, transformOrigin: sheet ? "50% 0" : "0 100%" },
        { opacity: 1, x: 0, y: 0, scale: 1, duration: T(0.3), ease: "expo.out" });
      G.fromTo($(".mb-chev", btn), { rotation: sheet ? 90 : 0 }, { rotation: sheet ? 270 : 180, duration: T(0.3), ease: "expo.out", overwrite: true });
    } else mn.style.visibility = "visible";
    var first = menuItems()[0]; if (first) first.focus();
  }
  function closeMenu(refocus, instant) {
    if (!menuOpen) return; menuOpen = false;
    closeDp();
    var mn = $("#hmenu"), btn = $("#menuBtn");
    if (btn) btn.setAttribute("aria-expanded", "false");
    if (G) {
      G.killTweensOf(mn);
      G.to(mn, { autoAlpha: 0, x: window.innerWidth <= 900 ? 0 : T(-4), y: window.innerWidth <= 900 ? T(-4) : 0, duration: instant ? 0 : T(0.16), ease: "power2.in" });
      /* the chevron points right beside the sidebar, down on phones (sidebar.css); the inline rotation is cleared
         once it lands, so a later resize across 900px gets the CSS one, not the one picked at this width */
      if (btn) G.to($(".mb-chev", btn), { rotation: window.innerWidth <= 900 ? 90 : 0, duration: instant ? 0 : T(0.25), ease: "power2.out", overwrite: true, clearProps: "transform" });
    } else if (mn) mn.style.visibility = "hidden";
    if (refocus && btn) btn.focus();
  }
  function menuKey(e) {
    var items = menuItems(); if (!items.length) return;
    var i = items.indexOf(document.activeElement), n = items.length, k = e.key, j = -1;
    if (k === "ArrowDown" || k === "ArrowRight") j = i < 0 ? 0 : (i + 1) % n;
    else if (k === "ArrowUp" || k === "ArrowLeft") j = i < 0 ? n - 1 : (i - 1 + n) % n;
    else if (k === "Home") j = 0;
    else if (k === "End") j = n - 1;
    if (j < 0) return;
    e.preventDefault(); items[j].focus();
  }


  /* ------------------------------------------------------------ shirts and figures (Ask and Backtest) */
  function countFig(el) {
    if (!el || !G) return;
    var v = parseFloat(el.getAttribute("data-v"));
    if (isNaN(v)) return;
    var end = Math.round(v * 100), o = { v: 0 };
    if (!T(1)) { el.textContent = end + "%"; return; }
    G.to(o, { v: end, duration: T(1.2), ease: "expo.out", onUpdate: function () { el.textContent = Math.round(o.v) + "%"; } });
  }

  /* ------------------------------------------------------------ errors */
  function errText(xhr) {
    if (!xhr) return "The server did not answer. Check that the panel is still running, then try again.";
    var t = xhr.responseText || "";
    try { var j = JSON.parse(t); if (j && j.detail) return typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail); } catch (e) { /* not JSON */ }
    t = t.replace(/<[^>]*>/g, " ").replace(/\s+/g, " ").trim();
    return t ? t.slice(0, 600) : "The request failed (" + xhr.status + "). Nothing changed.";
  }
  function flash(msg) {
    var f = $("#flash"); if (!f) return;
    $(".flash-msg", f).textContent = msg;
    f.hidden = false;
    fromTo(f, { autoAlpha: 0, y: T(-6) }, { autoAlpha: 1, y: 0, duration: T(0.35), ease: "expo.out" });
  }
  function hideFlash() {
    var f = $("#flash"); if (!f || f.hidden) return;
    if (!G) { f.hidden = true; return; }
    G.to(f, { autoAlpha: 0, duration: T(0.2), onComplete: function () { f.hidden = true; G.set(f, { clearProps: "all" }); } });
  }
  function onFail(e, msg) {
    var elt = e.detail && e.detail.elt, tgt = e.detail && e.detail.target;
    if (elt && elt.closest && elt.closest("#clockForm")) restoreClock(); /* the date the picker showed was never set */
    /* The club drawer: the flash sits under its scrim and outside the dialog, so the reason goes in the drawer. */
    if (cpOpen && ((tgt && tgt.id === "cpBody") || (elt && elt.closest && elt.closest("#clubDrawer")))) { cpFail(msg); return; }
    if (run("fail", e, msg)) return; /* Ask: the progress card, the explanation card, the shirts, a rule switch */
    flash(msg);
  }

  /* ------------------------------------------------------------ sidebar: collapse to an icon rail */
  /* html[data-sb="collapsed"] is set before first paint from localStorage tda-sidebar (base.html), so the state
     survives a reload and the clock form's body swap. The width eases over --sb-dur (sidebar.css), set here
     through T() so reduced motion makes it instant. Desktop only: at 900px and below the sidebar is a top bar. */
  function sbCollapsed() { return document.documentElement.getAttribute("data-sb") === "collapsed"; }
  function syncSb() {
    var b = $("#sbCol"); if (!b) return;
    var c = sbCollapsed();
    b.setAttribute("aria-expanded", String(!c));
    b.setAttribute("aria-label", c ? "Expand sidebar" : "Collapse sidebar");
    b.setAttribute("title", (c ? "Expand sidebar" : "Collapse sidebar") + " ([)");
  }
  function toggleSb() {
    var r = document.documentElement, c = !sbCollapsed();
    closeMenu(false, true); closePop(true); closeDp();
    r.style.setProperty("--sb-dur", T(0.22) + "s");
    if (c) r.setAttribute("data-sb", "collapsed"); else r.removeAttribute("data-sb");
    store.set("tda-sidebar", c ? "collapsed" : "expanded");
    syncSb();
    window.setTimeout(function () { r.style.removeProperty("--sb-dur"); }, T(0.22) * 1000 + 50);
  }

  /* ------------------------------------------------------------ club drawer (the club profile form) */
  /* Edit, Switch club and the rail's crest open a modal drawer from the right, filled from GET /club/panel (the
     same form as Queue's). Its forms post into its body (HX-Target cpBody); a save also swaps the sidebar card
     out of band. Focus stays inside (the help leaf counts as inside), Esc closes it (an open help leaf first),
     and focus goes back to the button that opened it, or to that button's copy if a save redrew the card. */
  var cpOpen = false, cpBack = null;
  function cpEls() { return { d: $("#clubDrawer"), s: $("#cpScrim"), b: $("#cpBody") }; }
  /* The help leaf (#pop) is not part of the drawer's Tab cycle: it keeps its own keys (popKey). */
  function cpFocusables() {
    var d = $("#clubDrawer"); if (!d) return [];
    return $$('a[href], button:not(:disabled), input:not(:disabled):not([type="hidden"]), select:not(:disabled), textarea:not(:disabled), [tabindex="0"]', d)
      .filter(function (x) { return x.offsetParent !== null && !x.closest("#pop"); });
  }
  /* Modal for every reader: the page behind is inert while the drawer is open, and the one help leaf moves inside
     the dialog so a "?" in the form opens it within the dialog's tree. Both are put back on close. */
  function cpModal(on) {
    $$("body > .shell, body > .skip").forEach(function (el) { el.inert = on; });
    var pop = $("#pop"), d = $("#clubDrawer"), tip = $("#tip");
    if (!pop || !d) return;
    if (on && pop.parentNode !== d) d.appendChild(pop);
    else if (!on && pop.parentNode === d) document.body.insertBefore(pop, tip && tip.parentNode === document.body ? tip : null);
  }
  /* The openers are links (Queue's own form without JavaScript); with it they open a dialog, and say so. */
  function cpOpeners() {
    $$("[data-club-open]").forEach(function (a) {
      a.setAttribute("role", "button");
      a.setAttribute("aria-haspopup", "dialog");
      a.setAttribute("aria-controls", "clubDrawer");
      a.setAttribute("aria-expanded", String(cpOpen));
    });
  }
  function cpSay(msg) {
    var st = $("#cpStatus"); if (!st) return;
    st.textContent = "";
    if (msg) window.setTimeout(function () { st.textContent = msg; }, 60);
  }
  /* A failed load or save: the reason under the drawer's header, and no loading line left behind. */
  function cpFail(msg) {
    var er = $("#cpErr"), ld = $("#cpBody .cpd-load");
    if (ld) ld.remove();
    if (er) er.textContent = (ld ? "The club profile did not load. " : "") + msg;
  }
  function cpReset() {
    cpOpen = false; cpBack = null;
    var c = cpEls(); if (c.d) c.d.hidden = true; if (c.s) c.s.hidden = true; if (c.b) c.b.innerHTML = "";
    document.documentElement.classList.remove("cpd-on");
    cpModal(false);
    var er = $("#cpErr"); if (er) er.textContent = "";
    cpSay("");
    cpOpeners();
  }
  function openDrawer(opener) {
    var c = cpEls(); if (!c.d || !c.b || !window.htmx) return false;
    var mode = opener.getAttribute("data-club-open");
    closeMenu(false, true); closePop(true); closeDp();
    cpBack = opener.classList.contains("sb-crest-btn") ? "#sbClub .sb-crest-btn" : '#sbClub .sb-btn[data-club-open="' + mode + '"]';
    cpOpen = true;
    c.b.innerHTML = '<p class="muted small cpd-load">Loading the club profile.</p>';
    var er = $("#cpErr"); if (er) er.textContent = "";
    cpSay("");
    c.d.hidden = false; c.s.hidden = false;
    document.documentElement.classList.add("cpd-on");
    cpModal(true);
    cpOpeners();
    if (G) {
      G.killTweensOf([c.d, c.s]);
      G.fromTo(c.s, { autoAlpha: 0 }, { autoAlpha: 1, duration: T(0.2), ease: "power1.out" });
      /* transform cleared when it lands: a transformed drawer would be the containing block of the fixed help leaf */
      G.fromTo(c.d, { autoAlpha: 0, x: T(32) }, { autoAlpha: 1, x: 0, duration: T(0.32), ease: "expo.out", clearProps: "transform" });
    }
    var h = $("#cpTitle"); if (h) h.focus();
    window.htmx.ajax("GET", "/club/panel", { target: "#cpBody", swap: "innerHTML" }).then(function () {
      if (!cpOpen) return;
      /* Switch club goes straight to the club picker (the typed club's name when the snapshot lists no clubs). */
      var f = mode === "switch" ? ($("#dr-club-id") || $("#dr-own-name")) : null;
      if (f) f.focus();
    }, function () { /* no answer: htmx:sendError has already put the reason in the drawer (onFail) */ });
    return true;
  }
  function closeDrawer(refocus, instant) {
    if (!cpOpen) return; cpOpen = false;
    closePop(true);
    var c = cpEls(), back = cpBack;
    document.documentElement.classList.remove("cpd-on");
    cpModal(false);
    cpOpeners();
    /* Emptied once hidden, so the page never holds a second, stale copy of the form. */
    var hide = function () {
      if (cpOpen) return;
      c.d.hidden = true; c.s.hidden = true; c.b.innerHTML = "";
      var er = $("#cpErr"); if (er) er.textContent = "";
      cpSay("");
    };
    if (G && !instant) {
      G.killTweensOf([c.d, c.s]);
      G.to(c.s, { autoAlpha: 0, duration: T(0.16), ease: "power1.in" });
      G.to(c.d, { autoAlpha: 0, x: T(24), duration: T(0.18), ease: "power2.in", onComplete: hide });
    } else hide();
    if (refocus) {
      /* the opener, or its copy in a redrawn card; a forgotten club leaves only "Set your club" (or the rail's crest) */
      var vis = function (x) { return x && x.offsetParent !== null; };
      var b = back && $(back);
      if (!vis(b)) b = $$("#sbClub [data-club-open]").filter(vis)[0];
      if (vis(b)) b.focus();
    }
  }

  function boot() {
    menuOpen = false;
    paintTheme(false);
    syncSb();
    cpReset();
    syncWork(document);
    $$(".mseg, .mini-seg").forEach(function (s) { placeThumb(s, false); });
    run("boot"); /* the page's own first paint: Ask's shirts and charts, Backtest's bars, Queue's shirts, Runs' trace */
    if (clockChanged) { clockChanged = false; var ct = $("#clockTxt"); if (ct) fromTo(ct, { autoAlpha: 0, y: T(6) }, { autoAlpha: 1, y: 0, duration: T(0.35), ease: "expo.out" }); }
  }

  /* ------------------------------------------------------------ events */
  document.addEventListener("click", function (e) {
    var t = e.target;
    if (t.closest("#menuBtn")) { if (menuOpen) closeMenu(false); else openMenu(); return; }
    if (t.closest("#sbCol")) { toggleSb(); return; }
    var co = t.closest("[data-club-open]");
    if (co && !e.metaKey && !e.ctrlKey && !e.shiftKey && openDrawer(co)) { e.preventDefault(); return; }
    if (cpOpen && (t.closest("#cpClose") || t.closest("#cpScrim"))) { closeDrawer(true); return; }
    if (run("click:chart", e)) return;
    if (menuOpen && !t.closest("#hmenu") && !t.closest("#dp")) closeMenu(false);
    var q = t.closest(".q");
    if (q) { e.preventDefault(); e.stopPropagation(); openPop(q); return; }
    /* Outside click closes the leaf before any handler below can return (examples, re-solve buttons). */
    if (!t.closest("#pop")) closePop();
    if (run("click", e)) return; /* Ask: an example question, the steps toggle */
    var pt = t.closest("#popTabs [role=tab]");
    if (pt) { selectPopTab(pt, true); return; }

    var cb = t.closest(".cite-btn");
    if (cb) {
      e.preventDefault();
      var c = cb.closest(".cite"), open = !c.classList.contains("is-open");
      closeCites(c);
      c.classList.toggle("is-open", open);
      c.classList.toggle("is-dismissed", !open);
      cb.setAttribute("aria-expanded", String(open));
      return;
    }
    if (!t.closest(".cite")) closeCites();

    var dpb = t.closest("[data-dp]");
    if (dpb && t.closest("#dp")) {
      var k = dpb.getAttribute("data-dp");
      if (k === "prev") { viewM = new Date(viewM.getFullYear(), viewM.getMonth() - 1, 1); slideDp(-1); }
      else if (k === "next") { viewM = new Date(viewM.getFullYear(), viewM.getMonth() + 1, 1); slideDp(1); }
      else if (k === "latest") { var B = dpBounds(); dpSet(B.end && B.end < B.today ? B.end : B.today, "latest"); }
      else if (k === "y-1" || k === "m-1" || k === "m+1" || k === "y+1") { var st = dpStep(k); if (st) dpSet(st, k); }
      else if (k === "cancel") closeDp(true);
      else if (k === "save" && pend) pickDate(iso(pend));
      return;
    }
    var day = t.closest("#dp .dp-g button[data-d]");
    if (day) { if (!day.disabled) dpSet(parseISO(day.getAttribute("data-d"))); return; }
    if (t.closest("#dateBtn")) { if (dpOpen) closeDp(); else openDp(); return; }
    if (!t.closest("#dp")) closeDp();

    var plus = t.closest("#plus30");
    if (plus && !plus.disabled) clockChanged = true;
    /* "Use latest data": post today's date, which clears the clock. Submitted directly, not through
       pickDate, so the date label is never rewritten to a date the page will not show. */
    var lb = t.closest("#latestBtn");
    if (lb && !lb.disabled) {
      var ci = $("#clockDate"), cf = $("#clockForm"), td = lb.getAttribute("data-today");
      if (ci && cf && td) { ci.value = td; clockChanged = true; if (cf.requestSubmit) cf.requestSubmit(); else cf.submit(); }
      return;
    }

    var wb = t.closest(".work-btn");
    if (wb) {
      var goOpen = wb.getAttribute("aria-expanded") !== "true", wp = document.getElementById(wb.getAttribute("aria-controls"));
      setWork(wb, goOpen, true);
      if (goOpen && wp) window.setTimeout(function () { wp.scrollIntoView({ behavior: RM.matches ? "auto" : "smooth", block: "start" }); }, RM.matches ? 0 : 120);
      return;
    }
    var ts = t.closest("#themeSeg button[data-theme-set]");
    if (ts) { setTheme(ts.getAttribute("data-theme-set")); return; }
    if (t.closest(".flash-x")) { hideFlash(); return; }

    /* A page link marks itself current at once, so the accent bar moves before the next page paints. */
    var tab = t.closest(".sb-nav a.sb-link");
    if (tab && !e.metaKey && !e.ctrlKey && !e.shiftKey) {
      $$(".sb-nav a.sb-link").forEach(function (a) { if (a === tab) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current"); });
    }

    run("click:late", e); /* Queue: the confirm boxes; Runs: a row click */
  });

  document.addEventListener("mouseout", function (e) {
    var c = e.target.closest && e.target.closest(".cite.is-dismissed");
    if (c && !c.contains(e.relatedTarget)) c.classList.remove("is-dismissed");
  });

  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape") {
      /* One layer per press: the date picker first, then the menu, each handing focus back to its opener. */
      if (dpOpen) { closeDp(true); return; }
      if (menuOpen) { closeMenu(true); return; }
      if (cpOpen) {
        if (popFor) { var pq = popFor; closePop(); if (pq.offsetParent !== null) pq.focus(); return; }
        closeDrawer(true); return;
      }
      if (run("escape", e)) return; /* Ask: the chart tooltip, then the ringed player */
      closePop(); closeCites(); return;
    }
    if (run("keydown:early", e)) return; /* Ask: the chart keys */
    /* The club card's openers carry role="button" (cpOpeners), so Space opens the drawer as Enter does. */
    if (e.key === " " && e.target && e.target.matches && e.target.matches('a[data-club-open][role="button"]')) { e.preventDefault(); openDrawer(e.target); return; }
    /* [ collapses or expands the sidebar, except while typing, with a modifier, or with a dialog or menu open. */
    if (e.key === "[" && !e.metaKey && !e.ctrlKey && !e.altKey && !cpOpen && !dpOpen && !menuOpen && !popFor) {
      var ty = e.target && e.target.closest && e.target.closest("input, textarea, select, [contenteditable], .confirm");
      var sc = $("#sbCol");
      if (!ty && sc && sc.offsetParent !== null) { e.preventDefault(); toggleSb(); return; }
    }
    /* The club drawer is modal: Tab cycles through it (the help leaf keeps its own keys). */
    if (cpOpen && e.key === "Tab" && !(e.target && e.target.closest && e.target.closest("#pop"))) {
      var cf = cpFocusables();
      if (cf.length) {
        var ci = cf.indexOf(document.activeElement), cn = cf.length;
        e.preventDefault();
        cf[e.shiftKey ? (ci <= 0 ? cn - 1 : ci - 1) : (ci < 0 || ci >= cn - 1 ? 0 : ci + 1)].focus();
      }
    }
    if (menuOpen && e.target && e.target.closest && e.target.closest("#hmenu")) menuKey(e);
    if (popFor && e.target && e.target.closest && e.target.closest("#pop")) popKey(e);
    /* The picker sits at the end of <body>: keep Tab inside it while it is open, so Shift+Tab never jumps
       to the footer. Esc or a pick hands focus back. */
    if (dpOpen && e.key === "Tab" && e.target && e.target.closest && e.target.closest("#dp")) {
      var dpb = $$("#dp button").filter(function (b) { return !b.disabled; });
      if (dpb.length) {
        var di = dpb.indexOf(e.target), dn = dpb.length;
        e.preventDefault();
        dpb[e.shiftKey ? (di <= 0 ? dn - 1 : di - 1) : (di < 0 || di >= dn - 1 ? 0 : di + 1)].focus();
      }
    }
    run("keydown", e); /* Ask: Enter in the question field */
  });
  /* Tab out of the menu closes it (focus stays where it went); the date picker counts as inside. */
  document.addEventListener("focusout", function (e) {
    if (!menuOpen || !e.target.closest || !e.target.closest("#hmenu, #dp, #menuBtn")) return;
    var nx = e.relatedTarget;
    if (nx && !nx.closest("#hmenu, #dp, #menuBtn")) closeMenu(false);
  });
  document.addEventListener("input", function (e) { run("input", e); }); /* Ask: the question field; Queue: a reason */


  window.addEventListener("scroll", function () { closePop(true); }, { passive: true });
  /* The drawer's body scrolls on its own: a leaf left open would float away from its "?". */
  document.addEventListener("scroll", function (e) { if (e.target && e.target.id === "cpBody") closePop(true); }, { capture: true, passive: true });
  window.addEventListener("resize", function () {
    $$(".mseg, .mini-seg").forEach(function (s) { placeThumb(s, false); }); closePop(true); closeDp(); run("resize");
  });


  /* HTMX: a clock change closes the menu; the pages add their own (Ask: lift the shirts, move a rule's thumb;
     Runs: mark the clicked row), then the swap hooks keep the Flip state, play the page motions and show failures
     in the flash. */
  document.addEventListener("htmx:beforeRequest", function (e) {
    var elt = e.detail.elt;
    /* A clock change closes the menu, so the phone sheet never covers the "Working" note. */
    if (elt && elt.closest && elt.closest("#clockForm")) closeMenu(true); /* focus to #menuBtn, not <body>, while it runs */
  });
  document.addEventListener("htmx:beforeSwap", function (e) {
    var tg = e.detail.target;
    if (!e.detail.shouldSwap || !tg) return;
    if (tg === document.body) clockPrev = null; /* the clock was set: the new body carries its own label and input */
    /* A swap parses its HTML with scripting off, so a <noscript> block would arrive as live markup (its style shows
       the closed club rules, its button doubles the slider). HTMX only runs with JavaScript on: drop them. */
    if (typeof e.detail.serverResponse === "string" && e.detail.serverResponse.indexOf("<noscript") !== -1) {
      e.detail.serverResponse = e.detail.serverResponse.replace(/<noscript\b[^>]*>[\s\S]*?<\/noscript>/gi, "");
    }
    /* The drawer's form, asked for when it opened, lands after a quick close: leave the hidden drawer empty. A save
       that lands late still swaps, so its out-of-band card does too. */
    var rc = e.detail.requestConfig;
    if (tg.id === "cpBody" && !cpOpen && rc && String(rc.verb).toLowerCase() === "get") { e.detail.shouldSwap = false; return; }
    if (run("beforeSwap", e)) return; /* Ask: a progress poll is applied in place; the Flip state is kept */
    if (tg.id === "result" || tg === document.body) { closePop(true); keepWork(); }
    if (tg === document.body) { closeDp(); closeMenu(false, true); }
  });
  document.addEventListener("htmx:load", function (e) {
    var el = e.target || e.detail.elt;
    if (!el || !el.id && !el.classList) return;
    if (run("load", el)) return; /* Ask: #result and #explain; Queue: a decided row and the title */
    if (el.id === "qbadge") {
      if (!el.hidden) fromTo(el, { scale: 0 }, { scale: 1, duration: T(0.4), ease: "back.out(2)" });
    }
  });
  /* A clock change swaps the whole body (htmx swaps body contents in place): run the page intro again, so
     the shirts re-hang on the new date's answer. */
  document.addEventListener("htmx:afterSettle", function (e) {
    if (booted && e.detail && e.detail.target === document.body) boot();
    cpOpeners(); /* a save, or a chip removed under an answer, may have redrawn the sidebar card out of band */
    if (cpOpen && e.detail && e.detail.target && e.detail.target.id === "cpBody") {
      var er = $("#cpErr"); if (er) er.textContent = "";
      var ok = $("#cpBody .cpd-ok"); cpSay(ok ? ok.textContent.trim() : "");
      /* a refused save: its field, or the reason itself when it names no field (positions, squad places) */
      var d = $("#clubDrawer"), bad = $('#cpBody [aria-invalid="true"]') || $("#cpBody .cp-err");
      if (bad) { if (!bad.matches("input, select, textarea, button")) bad.tabIndex = -1; bad.focus(); }
      else if (d && !d.contains(document.activeElement)) { var ht = $("#cpTitle"); if (ht) ht.focus(); }
    }
    run("afterSettle", e); /* Runs: the new trace */
  });
  /* Back and Forward restore the page as htmx saved it, which is mid-request: on Runs the clicked row still
     loading and marked over the old trace; on Ask the shirts lifted and dimmed and #why faded by the next ask.
     Put both back to rest. */
  document.addEventListener("htmx:historyRestore", function () {
    if (run("historyRestore:early")) return; /* Ask: a snapshot taken mid-ask would poll again, so it reloads */
    /* The snapshot holds the sidebar as it was: the collapse button follows html[data-sb] again, and the club card
       is fetched afresh, since a save made after the snapshot is not in it. */
    syncSb(); cpReset();
    if (window.htmx && $("#sbClub")) window.htmx.ajax("GET", "/club/card", { target: "#sbClub", swap: "outerHTML" }).then(cpOpeners, function () {});
    run("historyRestore"); /* Runs: the row marks; Ask: the lifted shirts */
  });
  document.addEventListener("htmx:responseError", function (e) { onFail(e, errText(e.detail.xhr)); });
  document.addEventListener("htmx:sendError", function (e) { onFail(e, errText(null)); });
  document.addEventListener("htmx:timeout", function (e) { onFail(e, "The request timed out. Nothing changed; try again."); });

  /* A page link click moves aria-current before the page leaves; a Back from the back/forward cache restores that
     DOM, so put the current link back from body[data-page] and close the menu and the club drawer. */
  window.addEventListener("pageshow", function (e) {
    if (!e.persisted) return;
    var pg = document.body.getAttribute("data-page"), href = { ask: "/", queue: "/queue", backtest: "/backtest", replay: "/replay", runs: "/runs", run: "/runs" }[pg];
    $$(".sb-nav a.sb-link").forEach(function (a) { if (a.getAttribute("href") === href) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current"); });
    closeMenu(false, true);
    closeDrawer(false, true);
  });

  var booted = false;
  function start() {
    if (booted) return;
    booted = true;
    if (document.fonts && document.fonts.ready) document.fonts.ready.then(boot); else boot();
  }
  /* The page scripts load after this one (all deferred) and add their hooks first: boot waits for DOMContentLoaded,
     which fires after every deferred script has run. */
  if (document.readyState === "complete") start();
  else { document.addEventListener("DOMContentLoaded", start); window.addEventListener("load", start); }

  window.TDA = {
    RM: RM, T: T, $: $, $$: $$, G: G, F: F, to: to, fromTo: fromTo, set: set, store: store,
    easeText: easeText, placeThumb: placeThumb, countFig: countFig, setWork: setWork, syncWork: syncWork,
    keepWork: keepWork, closePop: closePop, flash: flash, hideFlash: hideFlash, on: on
  };
})();
