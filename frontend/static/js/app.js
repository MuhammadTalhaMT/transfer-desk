/* Transfer Decision Agent control panel: motion and small interactions only.
   Every word and number on screen is rendered by the server (Jinja). This file positions, animates and
   toggles: help popovers (with their Simple / Expert tabs), the header menu (clock, theme), the "Show the working"
   panels, the date picker that posts the clock form,
   the shirt re-hang (GSAP Flip) when #result changes, the Queue confirms and the Send motion, and the error
   flash. All durations, staggers, delays and offsets go through T(), which returns 0 under reduced motion. */
(function () {
  "use strict";

  var RM = window.matchMedia("(prefers-reduced-motion: reduce)");
  var T = function (s) { return RM.matches ? 0 : s; };
  var $ = function (s, r) { return (r || document).querySelector(s); };
  var $$ = function (s, r) { return Array.prototype.slice.call((r || document).querySelectorAll(s)); };
  var G = window.gsap;
  var F = window.Flip;
  if (G && F) G.registerPlugin(F);

  /* gsap is vendored; if it ever fails to load, every motion becomes an instant set. */
  var to = function (t, v) { if (G) return G.to(t, v); };
  var fromTo = function (t, a, b) { if (G) return G.fromTo(t, a, b); };
  var set = function (t, v) { if (G) G.set(t, v); };

  var store = {
    get: function (k) { try { return window.localStorage.getItem(k); } catch (e) { return null; } },
    set: function (k, v) { try { window.localStorage.setItem(k, v); } catch (e) { /* storage off */ } },
    del: function (k) { try { window.localStorage.removeItem(k); } catch (e) { /* storage off */ } }
  };
  /* The page-wide Simple/Expert switch is gone (each "?" leaf has its own tabs now); drop its old key. */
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
  /* The tab ink is the cream segment behind the current page. CSS paints the current tab cream until the ink
     is placed (nav.inked), so the bar is right before boot and without GSAP. */
  function placeInk(animate, target) {
    var ink = $(".tab-ink"), b = target || $('nav.tabs a[aria-current="page"]');
    if (!ink) return;
    if (!b) { set(ink, { width: 0 }); return; }
    var v = { x: b.offsetLeft, width: b.offsetWidth };
    if (animate && G) G.to(ink, Object.assign(v, { duration: T(0.5), ease: "expo.out" }));
    else set(ink, v);
    if (G) ink.parentNode.classList.add("inked");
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
  var dpOpen = false, viewM = null;
  function parseISO(s) { if (!s) return null; var p = s.split("-"); return new Date(+p[0], +p[1] - 1, +p[2]); }
  function iso(d) { return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0"); }
  function dpBounds() {
    var b = $("#dateBtn"); if (!b) return {};
    var today = parseISO(b.getAttribute("data-today")) || new Date();
    var end = parseISO(b.getAttribute("data-end"));
    var max = end && end < today ? end : today;
    return { cur: parseISO(b.getAttribute("data-cur")) || max, end: end, today: today, max: max };
  }
  function renderDp() {
    var dp = $("#dp"), B = dpBounds();
    var y = viewM.getFullYear(), mo = viewM.getMonth();
    var first = (new Date(y, mo, 1).getDay() + 6) % 7, days = new Date(y, mo + 1, 0).getDate();
    var g = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"].map(function (w) { return '<span class="w" aria-hidden="true">' + w + "</span>"; }).join("");
    for (var i = 0; i < first; i++) g += "<span></span>";
    for (var d = 1; d <= days; d++) {
      var dt = new Date(y, mo, d), dis = dt > B.max, sel = B.cur && dt.getTime() === B.cur.getTime(), isEnd = B.end && dt.getTime() === B.end.getTime();
      g += '<button type="button" ' + (dis ? "disabled " : "") + 'class="' + (sel ? "sel " : "") + (isEnd ? "end" : "") + '" data-d="' + iso(dt) + '" aria-label="' + d + " " + MONTHS[mo] + " " + y + (dis ? ", after the data ends" : "") + (sel ? ", current" : "") + '">' + d + "</button>";
    }
    var lastM = B.max.getFullYear() * 12 + B.max.getMonth(), thisM = y * 12 + mo;
    var endLbl = B.end ? "Data ends " + B.end.getDate() + " " + MONTHS[B.end.getMonth()].slice(0, 3) + " " + B.end.getFullYear() : "Latest data: today";
    dp.innerHTML = '<div class="dp-h"><button type="button" aria-label="Previous month" data-dp="prev"><svg aria-hidden="true"><use href="#i-l"/></svg></button><span>' + MONTHS[mo] + " " + y +
      '</span><button type="button" aria-label="Next month" data-dp="next"' + (thisM >= lastM ? " disabled" : "") + '><svg aria-hidden="true"><use href="#i-r"/></svg></button></div><div class="dp-g">' + g +
      '</div><div class="dp-f"><span>' + endLbl + '</span><button type="button" data-dp="latest">Latest data</button></div>';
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
    var B = dpBounds(); viewM = new Date(B.cur.getFullYear(), B.cur.getMonth(), 1);
    renderDp();
    var r = btn.getBoundingClientRect();
    dp.style.left = Math.max(16, Math.min(r.left, window.innerWidth - 308)) + "px";
    dp.style.top = (r.bottom + 10) + "px";
    dpOpen = true; btn.setAttribute("aria-expanded", "true");
    /* Visible at once (only opacity eases), so focus can land on a day in this same tick. */
    if (G) { G.killTweensOf(dp); G.set(dp, { visibility: "visible" }); G.fromTo(dp, { opacity: 0, y: T(-8), scale: RM.matches ? 1 : 0.98, transformOrigin: "20% 0" }, { opacity: 1, y: 0, scale: 1, duration: T(0.35), ease: "expo.out" }); }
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
  /* Post the chosen date through the clock form (no advance_days: requestSubmit without a submitter). */
  function pickDate(isoDate) {
    closeDp();
    var inp = $("#clockDate"), form = $("#clockForm"); if (!inp || !form) return;
    var d = parseISO(isoDate);
    easeText($("#dateLbl"), d.getDate() + " " + MONTHS[d.getMonth()].slice(0, 3) + " " + d.getFullYear());
    inp.value = isoDate;
    clockChanged = true;
    if (form.requestSubmit) form.requestSubmit(); else form.submit();
  }
  var clockChanged = false;

  /* ------------------------------------------------------------ header menu (clock and view) */
  /* One menu button opens a card (a full-width sheet on phones) holding the clock row, Detail and Theme.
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
      G.fromTo(mn, { opacity: 0, y: T(-6), scale: RM.matches || sheet ? 1 : 0.98, transformOrigin: sheet ? "50% 0" : "100% 0" },
        { opacity: 1, y: 0, scale: 1, duration: T(0.3), ease: "expo.out" });
      G.to($(".mb-chev", btn), { rotation: 180, duration: T(0.3), ease: "expo.out", overwrite: true });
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
      G.to(mn, { autoAlpha: 0, y: T(-4), duration: instant ? 0 : T(0.16), ease: "power2.in" });
      if (btn) G.to($(".mb-chev", btn), { rotation: 0, duration: instant ? 0 : T(0.25), ease: "power2.out", overwrite: true });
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

  /* ------------------------------------------------------------ question field */
  function fitQ(q) { if (!q) return; q.style.height = "52px"; q.style.height = Math.max(52, q.scrollHeight + 2) + "px"; }

  /* ------------------------------------------------------------ shirts: hang, swing, re-hang */
  function countFig(el) {
    if (!el || !G) return;
    var v = parseFloat(el.getAttribute("data-v"));
    if (isNaN(v)) return;
    var end = Math.round(v * 100), o = { v: 0 };
    if (!T(1)) { el.textContent = end + "%"; return; }
    G.to(o, { v: end, duration: T(1.2), ease: "expo.out", onUpdate: function () { el.textContent = Math.round(o.v) + "%"; } });
  }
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
    var mini = $("#euSeg"); if (mini) placeThumb(mini, false);
  }
  /* First paint of a result: the shirts swing on their pegs and the pick's figure counts up. */
  function hangIntro() {
    var res = $("#result"); if (!res) return;
    swing($$(".hanger .shirt", res), 0.15);
    countFig($(".hanger.pick .fig", res));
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
      G.fromTo($$(".hanger .shirt", res), { rotation: function () { return RM.matches ? 0 : G.utils.random(-9, 9); }, transformOrigin: "50% 0" },
        { rotation: 0, duration: T(1.5), ease: "elastic.out(1,0.3)", stagger: T(0.05), delay: T(0.25) });
      countFig($(".hanger.pick .fig", res));
    }
    var v = $("#verdict", res);
    if (v) fromTo(v, { autoAlpha: 0, y: T(6) }, { autoAlpha: 1, y: 0, duration: T(0.5), ease: "power2.out", delay: T(0.5) });
    var w = $("#why", res);
    if (w) fromTo(w, { autoAlpha: 0.2 }, { autoAlpha: 1, duration: T(0.4), ease: "power2.out", delay: T(0.2) });
    whyIn();
    flipState = null;
    syncWork(res);
  }

  /* ------------------------------------------------------------ queue */
  function openConfirm(btn) {
    var f = document.getElementById(btn.getAttribute("aria-controls"));
    if (!f) return;
    var art = f.closest(".prop");
    $$(".confirm.open", art).forEach(function (o) { if (o !== f) closeConfirm(o, true); });
    validateReason(f);
    if (!f.classList.contains("open")) {
      f.classList.add("open");
      fromTo(f, { height: 0, autoAlpha: 0 }, { height: "auto", autoAlpha: 1, duration: T(0.5), ease: "expo.out", clearProps: "height" });
    }
    var ta = $("textarea", f); if (ta) ta.focus();
  }
  function closeConfirm(f, instant) {
    if (!f || !f.classList.contains("open")) return;
    var done = function () { f.classList.remove("open"); set(f, { clearProps: "all" }); };
    if (!G || instant) { done(); return; }
    G.to(f, { height: 0, autoAlpha: 0, duration: T(0.3), ease: "power2.inOut", onComplete: done });
  }
  function validateReason(f) {
    var b = $("[data-needs-reason]", f), ta = $('textarea[name="reason"]', f);
    if (b && ta) b.disabled = ta.value.trim().length < 3;
  }
  function propActed(art) {
    var kind = art.getAttribute("data-acted"); if (!kind || !G) return;
    var sh = $$(".mshirt", art), pill = $(".pill", art);
    if (pill) G.fromTo(pill, { autoAlpha: 0, scale: RM.matches ? 1 : 0.9 }, { autoAlpha: 1, scale: 1, duration: T(0.4), ease: "back.out(2)" });
    if (kind === "reject") {
      G.fromTo(sh, { y: 0, autoAlpha: 1 }, { y: T(10), autoAlpha: 0.35, duration: T(0.6), ease: "power2.inOut", stagger: T(0.04) });
    } else if (kind === "approve" && !art.classList.contains("prop-sent")) {
      G.fromTo(sh, { rotation: function (i) { return RM.matches ? 0 : (i % 2 ? 6 : -6); }, transformOrigin: "50% 0" }, { rotation: 0, duration: T(1.2), ease: "elastic.out(1,0.35)", stagger: T(0.05) });
    } else if (kind === "send" || (kind === "approve" && art.classList.contains("prop-sent"))) {
      var tag = $(".sent-tag", art);
      G.timeline({ onComplete: function () { art.classList.add("is-sent"); G.set(sh, { clearProps: "all" }); } })
        .to(sh, { rotation: T(-6), transformOrigin: "50% 0", duration: T(0.18), ease: "power1.out", stagger: T(0.03) })
        .to(sh, { x: T(320), autoAlpha: 0, rotation: 0, duration: T(0.7), ease: "expo.in", stagger: T(0.05) })
        .fromTo(tag, { autoAlpha: 0, y: T(8) }, { autoAlpha: 1, y: 0, duration: T(0.4), ease: "power2.out" });
      if (!T(1)) art.classList.add("is-sent");
    }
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
  function onFail(e, msg) {
    var elt = e.detail && e.detail.elt;
    var sec = elt && elt.closest ? elt.closest(".explain-pending") : null;
    if (sec && explainFailed(sec, msg)) return;
    if (elt && elt.closest && elt.closest("#askForm")) restoreHangers();
    if (elt && elt.closest && elt.closest("#euSeg")) { var seg = $("#euSeg"); revertSeg(seg); }
    flash(msg);
  }
  function restoreHangers() { var hs = $$("#result .hanger"); if (hs.length) to(hs, { y: 0, autoAlpha: 1, duration: T(0.3) }); to("#why", { autoAlpha: 1, duration: T(0.3) }); }
  function revertSeg(seg) {
    if (!seg) return;
    var prev = seg.getAttribute("data-prev");
    if (prev == null) return;
    $$("button", seg).forEach(function (b, i) { b.setAttribute("aria-pressed", String(String(i) === prev)); });
    placeThumb(seg, true);
  }

  /* ------------------------------------------------------------ page intros */
  function backtestIntro() {
    var fig = $("#btFig"); if (!fig) return;
    countFig(fig);
    if (!G) return;
    var bf = $$("#bars .bf");
    if (bf.length) G.from(bf, { scaleX: 0, transformOrigin: "0 50%", duration: T(1.1), ease: "expo.out", stagger: T(0.07), delay: T(0.1) });
    $$(".wstrip").forEach(function (svg) {
      G.from($$(".cn", svg), { scaleY: 0, transformOrigin: "50% 100%", duration: T(0.6), stagger: T(0.08), ease: "expo.out", delay: T(0.3) });
      G.from($$("circle", svg), { scale: 0, transformOrigin: "50% 50%", duration: T(0.5), stagger: T(0.05), ease: "back.out(2)", delay: T(0.3) });
    });
  }
  function queueIntro() {
    var sh = $$(".prop:not(.is-sent):not(.is-rejected) .mshirt");
    if (G && sh.length) G.fromTo(sh, { rotation: function () { return RM.matches ? 0 : G.utils.random(-12, 12); }, transformOrigin: "50% 0" },
      { rotation: 0, duration: T(1.4), ease: "elastic.out(1,.3)", stagger: T(0.05) });
  }
  function runsIntro() {
    var tb = $$(".gantt .tb");
    if (G && tb.length) G.from(tb, { scaleX: 0, transformOrigin: "0 50%", duration: T(0.7), ease: "expo.out", stagger: T(0.05) });
  }

  function boot() {
    menuOpen = false;
    paintTheme(false);
    placeInk(false);
    syncWork(document);
    $$(".mseg, .mini-seg").forEach(function (s) { placeThumb(s, false); });
    fitQ($("#qInput"));
    hangIntro();
    backtestIntro();
    queueIntro();
    runsIntro();
    if (clockChanged) { clockChanged = false; var ct = $("#clockTxt"); if (ct) fromTo(ct, { autoAlpha: 0, y: T(6) }, { autoAlpha: 1, y: 0, duration: T(0.35), ease: "expo.out" }); }
  }

  /* ------------------------------------------------------------ events */
  document.addEventListener("click", function (e) {
    var t = e.target;
    if (t.closest("#menuBtn")) { if (menuOpen) closeMenu(false); else openMenu(); return; }
    if (menuOpen && !t.closest("#hmenu") && !t.closest("#dp")) closeMenu(false);
    var q = t.closest(".q");
    if (q) { e.preventDefault(); e.stopPropagation(); openPop(q); return; }
    /* Outside click closes the leaf before any handler below can return (examples, re-solve buttons). */
    if (!t.closest("#pop")) closePop();
    /* An example asks through #askForm: the question box shows what was asked, Solve spins, and
       hx-disabled-elt turns every example off until the answer lands (an ask takes 7 to 14 s). */
    var ex = t.closest(".examples [data-ask]"), af = $("#askForm"), qi = $("#qInput");
    if (ex && af && qi && window.htmx) {
      e.preventDefault();
      var sb = $("#solveBtn");
      if (ex.disabled || (sb && sb.disabled)) return;
      qi.value = ex.getAttribute("data-ask") || ""; fitQ(qi);
      if (af.requestSubmit) af.requestSubmit(); else window.htmx.trigger(af, "submit");
      return;
    }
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
      else if (k === "latest") { var B = dpBounds(); pickDate(iso(B.end && B.end < B.today ? B.end : B.today)); }
      return;
    }
    var day = t.closest("#dp .dp-g button[data-d]");
    if (day) { if (!day.disabled) pickDate(day.getAttribute("data-d")); return; }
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

    /* Non-EU cap: move the thumb at once; the re-solve answer re-hangs the shirts. */
    var eb = t.closest("#euSeg button");
    if (eb && !eb.disabled && eb.getAttribute("aria-pressed") !== "true") {
      var seg = eb.parentNode, btns = $$("button", seg);
      seg.setAttribute("data-prev", String(btns.findIndex(function (b) { return b.getAttribute("aria-pressed") === "true"; })));
      btns.forEach(function (b) { b.setAttribute("aria-pressed", String(b === eb)); });
      placeThumb(seg, true);
    }

    var cf = t.closest("[data-confirm]");
    if (cf) { openConfirm(cf); return; }
    var cancel = t.closest("[data-cancel]");
    if (cancel) { closeConfirm(cancel.closest(".confirm")); return; }

    var tab = t.closest("nav.tabs a");
    if (tab && !e.metaKey && !e.ctrlKey && !e.shiftKey) {
      /* Swap the label colours once the cream segment has mostly arrived (expo.out is about 88% there at
         .15 of .5s), so the clicked label never turns navy on the navy well. */
      var mark = function () { $$("nav.tabs a").forEach(function (a) { if (a === tab) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current"); }); };
      placeInk(true, tab);
      if (G && T(1)) G.delayedCall(T(0.15), mark); else mark();
    }

    var row = t.closest("tr[data-href]");
    if (row && !t.closest("a, button")) {
      var ra = row.querySelector("a[hx-get]");
      if (e.metaKey || e.ctrlKey || e.shiftKey) window.open(row.getAttribute("data-href"), "_blank");
      else if (ra && window.htmx) ra.click(); else window.location.href = row.getAttribute("data-href");
    }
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
      closePop(); closeCites(); return;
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
    if (e.target && e.target.id === "qInput" && e.key === "Enter" && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      var f = $("#askForm"), sb0 = $("#solveBtn");
      if (f && !(sb0 && sb0.disabled)) { if (f.requestSubmit) f.requestSubmit(); else f.submit(); } /* no second ask while one runs */
    }
  });
  /* Tab out of the menu closes it (focus stays where it went); the date picker counts as inside. */
  document.addEventListener("focusout", function (e) {
    if (!menuOpen || !e.target.closest || !e.target.closest("#hmenu, #dp, #menuBtn")) return;
    var nx = e.relatedTarget;
    if (nx && !nx.closest("#hmenu, #dp, #menuBtn")) closeMenu(false);
  });
  document.addEventListener("input", function (e) {
    if (e.target.id === "qInput") fitQ(e.target);
    var f = e.target.closest && e.target.closest(".confirm"); if (f) validateReason(f);
  });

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

  window.addEventListener("scroll", function () { closePop(true); }, { passive: true });
  window.addEventListener("resize", function () {
    placeInk(false); $$(".mseg, .mini-seg").forEach(function (s) { placeThumb(s, false); }); closePop(true); closeDp(); fitQ($("#qInput"));
  });

  /* HTMX: lift the shirts while a question solves, keep the Flip state before #result is replaced, then
     re-hang; play the Queue motions; show failures in the flash. */
  document.addEventListener("htmx:beforeRequest", function (e) {
    var elt = e.detail.elt;
    /* Runs: the clicked row shows as chosen and loading at once, before the trace arrives. */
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
    /* A clock change closes the menu, so the phone sheet never covers the "Working" note. */
    if (elt && elt.closest && elt.closest("#clockForm")) closeMenu(true); /* focus to #menuBtn, not <body>, while it runs */
    if (elt && elt.id === "askForm") {
      hideFlash();
      var hs = $$("#result .hanger");
      if (hs.length) to(hs, { y: T(-10), autoAlpha: 0.25, duration: T(0.35), ease: "power2.in", stagger: T(0.05) });
      to("#why", { autoAlpha: 0.2, duration: T(0.3) });
    }
  });
  document.addEventListener("htmx:beforeSwap", function (e) {
    var tg = e.detail.target;
    if (!e.detail.shouldSwap || !tg) return;
    if (tg.id === "result" && F) flipState = F.getState("#result .hanger");
    if (tg.id === "result" || tg === document.body) { closePop(true); keepWork(); }
    if (tg === document.body) { closeDp(); closeMenu(false, true); }
  });
  document.addEventListener("htmx:load", function (e) {
    var el = e.target || e.detail.elt;
    if (!el || !el.id && !el.classList) return;
    if (el.id === "result") { rehang(); return; }
    if (el.classList && el.classList.contains("prop")) { propActed(el); return; }
    if (el.id === "explain") { fromTo(el, { autoAlpha: 0, y: T(8) }, { autoAlpha: 1, y: 0, duration: T(0.4), ease: "expo.out" }); return; }
    if (el.id === "qTitle") { fromTo(el, { autoAlpha: 0, y: T(6) }, { autoAlpha: 1, y: 0, duration: T(0.35), ease: "expo.out" }); placeInk(true); return; }
    if (el.id === "qbadge") {
      if (!el.hidden) fromTo(el, { scale: 0 }, { scale: 1, duration: T(0.4), ease: "back.out(2)" });
      window.requestAnimationFrame(function () { placeInk(true); });
    }
  });
  /* A clock change swaps the whole body (htmx swaps body contents in place): run the page intro again, so
     the shirts re-hang on the new date's answer. */
  document.addEventListener("htmx:afterSettle", function (e) {
    if (booted && e.detail && e.detail.target === document.body) boot();
    /* Runs: an outerHTML swap settles on the new #runDetail itself, not on the row link that asked for it. */
    var el = e.detail && e.detail.elt;
    if (el && el.id === "runDetail") {
      runsSync(); runsIntro();
      el.scrollIntoView({ behavior: RM.matches ? "auto" : "smooth", block: "start" });
      var h = $("#tr-h"); if (h) h.focus({ preventScroll: true });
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
  /* Back and Forward restore the page as htmx saved it, which is mid-request: on Runs the clicked row still
     loading and marked over the old trace; on Ask the shirts lifted and dimmed and #why faded by the next ask.
     Put both back to rest. */
  document.addEventListener("htmx:historyRestore", function () {
    runsSync();
    var lifted = $$("#result .hanger, #why");
    if (!lifted.length) return;
    if (G) { G.killTweensOf(lifted); G.set(lifted, { clearProps: "transform,opacity,visibility" }); }
    else lifted.forEach(function (el) { el.style.transform = ""; el.style.opacity = ""; el.style.visibility = ""; });
  });
  document.addEventListener("htmx:responseError", function (e) { onFail(e, errText(e.detail.xhr)); });
  document.addEventListener("htmx:sendError", function (e) { onFail(e, errText(null)); });
  document.addEventListener("htmx:timeout", function (e) { onFail(e, "The request timed out. Nothing changed; try again."); });

  /* A tab click moves aria-current before the page leaves; a Back from the back/forward cache restores that
     DOM, so put the current tab back from body[data-page] and close the menu. */
  window.addEventListener("pageshow", function (e) {
    if (!e.persisted) return;
    var pg = document.body.getAttribute("data-page"), href = { ask: "/", queue: "/queue", backtest: "/backtest", runs: "/runs", run: "/runs" }[pg];
    $$("nav.tabs a").forEach(function (a) { if (a.getAttribute("href") === href) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current"); });
    closeMenu(false, true);
    placeInk(false);
  });

  var booted = false;
  function start() {
    booted = true;
    if (document.fonts && document.fonts.ready) document.fonts.ready.then(boot); else boot();
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
})();
