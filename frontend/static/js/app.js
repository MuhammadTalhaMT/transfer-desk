/* Transfer Decision Agent control panel: motion and small interactions only.
   Every word and number on screen is rendered by the server (Jinja). This file positions, animates and
   toggles: help popovers (with their Simple / Expert tabs), the sidebar (collapse to an icon rail, the club drawer)
   and its menu (clock, theme), the "Show the working" panels, the date picker that posts the clock form,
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
    $$(".rules .mini-seg", why).forEach(function (s) { placeThumb(s, false); });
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
    chartsIn();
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

  function onFail(e, msg) {
    var elt = e.detail && e.detail.elt, tgt = e.detail && e.detail.target;
    /* The club drawer: the flash sits under its scrim and outside the dialog, so the reason goes in the drawer. */
    if (cpOpen && ((tgt && tgt.id === "cpBody") || (elt && elt.closest && elt.closest("#clubDrawer")))) { cpFail(msg); return; }
    if (elt && elt.id === "result" && elt.classList.contains("progress")) { progressFail(elt, msg); return; }
    var sec = elt && elt.closest ? elt.closest(".explain-pending") : null;
    if (sec && explainFailed(sec, msg)) return;
    if (elt && elt.closest && elt.closest("#askForm")) restoreHangers();
    var rseg = elt && elt.closest ? elt.closest(".rules .mini-seg") : null;
    if (rseg) revertSeg(rseg);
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
    fitQ($("#qInput"));
    hangIntro();
    chartsIn();
    backtestIntro();
    queueIntro();
    runsIntro();
    if (clockChanged) { clockChanged = false; var ct = $("#clockTxt"); if (ct) fromTo(ct, { autoAlpha: 0, y: T(6) }, { autoAlpha: 1, y: 0, duration: T(0.35), ease: "expo.out" }); }
  }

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
        if (pinned === p.el) { hideTip(); return true; }
        point(svg, p); pinned = p.el; tipEl().classList.add("pinned"); return true;
      }
      setSel(p.pid); return true;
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
      if ((e.key === "Enter" || e.key === " ") && svg._cur) { e.preventDefault(); setSel(svg._cur.pid); return true; }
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
  /* The over-budget switch: CSS swaps the two drawings; each dot then glides from where it was (same data-i). */
  document.addEventListener("change", function (e) {
    if (!e.target.classList || !e.target.classList.contains("ovr")) return;
    hideTip();
    var sec = e.target.closest(".deals"); if (!sec || !G || !T(1)) return;
    var on = e.target.checked, from = on ? "lay-in" : "lay-all", into = on ? "lay-all" : "lay-in";
    $$(".deal-panel", sec).forEach(function (pn) {
      var b = $$("svg." + into, pn).filter(function (s) { return s.getBoundingClientRect().width > 0; })[0]; if (!b) return;
      var sz = (b.getAttribute("class").match(/sz-[wmn]/) || [""])[0], a = $("svg." + from + "." + sz, pn); if (!a) return;
      var old = {};
      $$(".dots circle", a).forEach(function (c) { old[c.getAttribute("data-i")] = [c.getAttribute("cx"), c.getAttribute("cy")]; });
      $$(".dots circle", b).forEach(function (c) {
        var o = old[c.getAttribute("data-i")];
        if (o) G.fromTo(c, { attr: { cx: o[0], cy: o[1] } }, { attr: { cx: c.getAttribute("cx"), cy: c.getAttribute("cy") }, duration: T(0.6), ease: "expo.inOut" });
      });
      G.fromTo($$(".lab, .lead, .beyond, .strip", b), { autoAlpha: 0 }, { autoAlpha: 1, duration: T(0.4), delay: T(0.35) });
      G.fromTo($$(".axt, .gr, .tk", b), { autoAlpha: 0.2 }, { autoAlpha: 1, duration: T(0.45), ease: "power2.out" });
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
        G.from(dots, { attr: { r: 0 }, duration: T(0.35), ease: "expo.out", stagger: { amount: T(0.4), from: "start" }, delay: T(0.15) });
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

  /* ------------------------------------------------------------ events */
  document.addEventListener("click", function (e) {
    var t = e.target;
    if (t.closest("#menuBtn")) { if (menuOpen) closeMenu(false); else openMenu(); return; }
    if (t.closest("#sbCol")) { toggleSb(); return; }
    var co = t.closest("[data-club-open]");
    if (co && !e.metaKey && !e.ctrlKey && !e.shiftKey && openDrawer(co)) { e.preventDefault(); return; }
    if (cpOpen && (t.closest("#cpClose") || t.closest("#cpScrim"))) { closeDrawer(true); return; }
    if (chartClick(e)) return;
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
    var stt = t.closest("#stepsT");
    if (stt) { toggleSteps(stt); return; }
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

    var cf = t.closest("[data-confirm]");
    if (cf) { openConfirm(cf); return; }
    var cancel = t.closest("[data-cancel]");
    if (cancel) { closeConfirm(cancel.closest(".confirm")); return; }

    /* A page link marks itself current at once, so the accent bar moves before the next page paints. */
    var tab = t.closest(".sb-nav a.sb-link");
    if (tab && !e.metaKey && !e.ctrlKey && !e.shiftKey) {
      $$(".sb-nav a.sb-link").forEach(function (a) { if (a === tab) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current"); });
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
      if (cpOpen) {
        if (popFor) { var pq = popFor; closePop(); if (pq.offsetParent !== null) pq.focus(); return; }
        closeDrawer(true); return;
      }
      if (ctip && ctip.style.visibility === "visible") { hideTip(); return; }
      if (selPid) { setSel(null); return; }
      closePop(); closeCites(); return;
    }
    if (chartKey(e)) return;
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
  /* The drawer's body scrolls on its own: a leaf left open would float away from its "?". */
  document.addEventListener("scroll", function (e) { if (e.target && e.target.id === "cpBody") closePop(true); }, { capture: true, passive: true });
  window.addEventListener("resize", function () {
    $$(".mseg, .mini-seg").forEach(function (s) { placeThumb(s, false); }); closePop(true); closeDp(); fitQ($("#qInput"));
  });

  /* HTMX: lift the shirts while a question solves, keep the Flip state before #result is replaced, then
     re-hang; play the Queue motions; show failures in the flash. */
  document.addEventListener("htmx:beforeRequest", function (e) {
    var elt = e.detail.elt;
    /* Club rule switches (non-EU cap, age, foot, over 29, squad places): move the thumb at once; the re-solve
       answer re-hangs the shirts, and a failed one puts the thumb back (onFail, revertSeg). This runs here,
       not on click: htmx handles the click first and hx-disabled-elt has disabled every switch by then. */
    if (elt && elt.matches && elt.matches(".rules .mini-seg button") && elt.getAttribute("aria-pressed") !== "true") {
      var rs = elt.parentNode, rb = $$("button", rs);
      rs.setAttribute("data-prev", String(rb.findIndex(function (b) { return b.getAttribute("aria-pressed") === "true"; })));
      rb.forEach(function (b) { b.setAttribute("aria-pressed", String(b === elt)); });
      placeThumb(rs, true);
    }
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
      if ($("#why")) to("#why", { autoAlpha: 0.2, duration: T(0.3) });
    }
  });
  document.addEventListener("htmx:beforeSwap", function (e) {
    var tg = e.detail.target;
    if (!e.detail.shouldSwap || !tg) return;
    /* The drawer's form, asked for when it opened, lands after a quick close: leave the hidden drawer empty. A save
       that lands late still swaps, so its out-of-band card does too. */
    var rc = e.detail.requestConfig;
    if (tg.id === "cpBody" && !cpOpen && rc && String(rc.verb).toLowerCase() === "get") { e.detail.shouldSwap = false; return; }
    if (tg.id === "result" && tg.classList.contains("progress") && /^\s*<div id="result" class="result progress"/.test(e.detail.serverResponse || "")) {
      e.detail.shouldSwap = false; progressMorph(tg, e.detail.serverResponse); return;
    }
    if (tg.id === "result" && F) flipState = F.getState("#result .hanger");
    if (tg.id === "result" || tg === document.body) { closePop(true); keepWork(); }
    if (tg === document.body) { closeDp(); closeMenu(false, true); }
  });
  document.addEventListener("htmx:load", function (e) {
    var el = e.target || e.detail.elt;
    if (!el || !el.id && !el.classList) return;
    if (el.id === "result") {
      if (el.classList.contains("progress")) { progressIn(el); return; }
      setBusy(false); rehang(); return;
    }
    if (el.classList && el.classList.contains("prop")) { propActed(el); return; }
    if (el.id === "explain") { fromTo(el, { autoAlpha: 0, y: T(8) }, { autoAlpha: 1, y: 0, duration: T(0.4), ease: "expo.out" }); return; }
    if (el.id === "qTitle") { fromTo(el, { autoAlpha: 0, y: T(6) }, { autoAlpha: 1, y: 0, duration: T(0.35), ease: "expo.out" }); return; }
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
    /* hx-disabled-elt turns Solve back on when the (now instant) POST returns: keep it off while progress shows. */
    if (el && (el.id === "askForm" || el.id === "result") && $("#result.progress")) window.setTimeout(function () { if ($("#result.progress")) setBusy(true); }, 0);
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
  /* The drawer's requests name the page they come from, so a save on Queue also redraws Queue's own form. */
  document.addEventListener("htmx:configRequest", function (e) {
    var tg = e.detail && e.detail.target;
    if (tg && tg.id === "cpBody") e.detail.headers["X-Page"] = document.body.getAttribute("data-page") || "";
  });
  document.addEventListener("htmx:historyRestore", function () {
    if ($("#result.progress")) { window.location.reload(); return; } /* a snapshot taken mid-ask would poll again */
    /* The snapshot holds the sidebar as it was: the collapse button follows html[data-sb] again, and the club card
       is fetched afresh, since a save made after the snapshot is not in it. */
    syncSb(); cpReset();
    if (window.htmx && $("#sbClub")) window.htmx.ajax("GET", "/club/card", { target: "#sbClub", swap: "outerHTML" }).then(cpOpeners, function () {});
    runsSync();
    var lifted = $$("#result .hanger, #why");
    if (!lifted.length) return;
    if (G) { G.killTweensOf(lifted); G.set(lifted, { clearProps: "transform,opacity,visibility" }); }
    else lifted.forEach(function (el) { el.style.transform = ""; el.style.opacity = ""; el.style.visibility = ""; });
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
    booted = true;
    if (document.fonts && document.fonts.ready) document.fonts.ready.then(boot); else boot();
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
})();
