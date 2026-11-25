/* Replay a real transfer (/replay): the time machine over one backtest story.

   The page arrives server-rendered with every number in it. This script adds the "before" state (outcomes
   hidden), draws the value chart from #storyData (real valuation rows only: the line is a step that holds
   between valuations, nothing is interpolated), and plays "Jump 2 years": the clock in Graduate runs month by
   month while both lines draw, then the outcomes rise in. Every duration goes through T(s), so reduced motion
   lands the end state at once (frontend/DESIGN.md, The Zero Duration Rule). Without GSAP the jump is instant. */
(function () {
  "use strict";
  var RM = window.matchMedia("(prefers-reduced-motion: reduce)");
  var T = function (s) { return RM.matches ? 0 : s; };
  var NS = "http://www.w3.org/2000/svg";
  var MO = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  var DAY = 86400000;
  var $ = function (s, r) { return (r || document).querySelector(s); };
  var $$ = function (s, r) { return Array.prototype.slice.call((r || document).querySelectorAll(s)); };
  var G = function () { return window.gsap || null; };
  var current = null;

  function parse(iso) { var p = iso.split("-"); return Date.UTC(+p[0], +p[1] - 1, +p[2]); }
  function addMonths(t, n) { var d = new Date(t); return Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + n, d.getUTCDate()); }
  function dLong(t) { var d = new Date(t); return d.getUTCDate() + " " + MO[d.getUTCMonth()] + " " + d.getUTCFullYear(); }
  function dMonth(t) { var d = new Date(t); return MO[d.getUTCMonth()] + " " + d.getUTCFullYear(); }
  function money(v, axis) {
    if (v >= 1e6) return "EUR " + (axis ? String(+(v / 1e6).toFixed(1)) : (v / 1e6).toFixed(2)) + "M";
    if (v >= 1e3) return "EUR " + Math.round(v / 1e3) + "k";
    return "EUR " + Math.round(v);
  }
  function signed(x) { var c = Math.round(x * 100); return (c >= 0 ? "+" : "−") + Math.abs(c) + "%"; }
  function el(name, attrs, parent) {
    var n = document.createElementNS(NS, name);
    for (var k in attrs) if (Object.prototype.hasOwnProperty.call(attrs, k)) n.setAttribute(k, attrs[k]);
    if (parent) parent.appendChild(n);
    return n;
  }
  function topFor(max, n) { var step = niceStep(max * 1.05, n); return Math.ceil(max * 1.08 / step) * step; }
  function niceStep(max, n) {
    var raw = max / n, p = Math.pow(10, Math.floor(Math.log10(raw))), m = raw / p;
    return (m <= 1 ? 1 : m <= 2 ? 2 : m <= 2.5 ? 2.5 : m <= 5 ? 5 : 10) * p;
  }

  /* One series: the valuations the agent could see (before as_of) and the ones that came after. */
  function seriesOf(s, kind) {
    if (!s) return null;
    var pre = (s.before && s.before.length ? s.before : (s.start ? [s.start] : [])).map(function (p) { return { t: parse(p.d), v: p.v }; });
    var post = (s.after || []).map(function (p) { return { t: parse(p.d), v: p.v }; });
    return { kind: kind, name: s.name, pre: pre, post: post, start: s.start ? { t: parse(s.start.d), v: s.start.v } : null,
             end: s.end ? { t: parse(s.end.d), v: s.end.v } : null, left: s.left };
  }
  function valueAt(se, t) {
    var all = se.pre.concat(se.post), hit = null;
    for (var i = 0; i < all.length; i++) if (all[i].t <= t) hit = all[i];
    return hit;
  }

  /* ------------------------------------------------------------ chart */

  function draw(st) {
    var svg = st.svg, data = st.data;
    while (svg.firstChild) svg.removeChild(svg.firstChild);
    var W = svg.clientWidth || 800, H = svg.clientHeight || 320;
    var narrow = W < 560;
    var M = { l: narrow ? 52 : 70, r: narrow ? 10 : 168, t: 30, b: 28 };
    var asOf = parse(data.as_of), hi = parse(data.window_hi) - DAY, lo = parse(data.window_lo);
    var x0 = asOf - 365 * DAY;
    var series = st.series;
    /* The y-axis must not leak the outcome: before the jump it is scaled on what was known on decision day
       only; the jump rescales it (animated) to fit the values that came after. */
    var preMax = 0, fullMax = 0, nT = narrow ? 3 : 4;
    series.forEach(function (se) {
      se.pre.forEach(function (p) { if (p.v > preMax) preMax = p.v; });
      if (se.start && se.start.v > preMax) preMax = se.start.v;
      se.post.forEach(function (p) { if (p.v > fullMax) fullMax = p.v; });
    });
    fullMax = Math.max(fullMax, preMax);
    st.preTop = topFor(preMax || 1, nT); st.fullTop = topFor(fullMax || 1, nT);
    var top = st.topOverride || (st.phase === "before" ? st.preTop : st.fullTop);
    var step = niceStep(top / 1.08, nT);
    var x = function (t) { return M.l + (Math.max(x0, Math.min(hi, t)) - x0) / (hi - x0) * (W - M.l - M.r); };
    var y = function (v) { return M.t + (1 - v / top) * (H - M.t - M.b); };
    st.x = x; st.y = y; st.asOf = asOf; st.hi = hi; st.x0 = x0; st.M = M; st.W = W; st.H = H;

    var g = el("g", { "class": "grid" }, svg);
    for (var v = 0; v <= top + 1; v += step) {
      el("line", { x1: M.l, x2: W - M.r, y1: y(v), y2: y(v) }, g);
      var tx = el("text", { x: M.l - 8, y: y(v) + 4, "text-anchor": "end", "class": "tick" }, svg);
      tx.textContent = v === 0 ? "0" : money(v, true);
    }
    el("line", { x1: M.l, x2: W - M.r, y1: y(0), y2: y(0), "class": "base" }, svg);
    /* x ticks: a year before, the decision day, one and two years after */
    [-12, 12, 24].forEach(function (mo) {
      var t = addMonths(asOf, mo), tt = el("text", { x: x(t), y: H - 8, "text-anchor": "middle", "class": "tick" }, svg);
      tt.textContent = dMonth(t);
      if (mo > 0) el("line", { x1: x(t), x2: x(t), y1: y(0), y2: y(0) + 5, "class": "base" }, svg);
    });
    /* where the 24-month value is read */
    st.band = el("g", { opacity: st.phase === "after" ? 1 : 0 }, svg);
    el("rect", { x: x(lo), y: M.t, width: x(hi) - x(lo), height: y(0) - M.t, "class": "band" }, st.band);
    var bt = el("text", { x: (x(lo) + x(hi)) / 2, y: M.t - 8, "text-anchor": "middle", "class": "band-t" }, st.band);
    bt.textContent = narrow ? "2-year value" : "2-year value read here";
    /* the unknown future, before the jump */
    st.fog = el("rect", { x: x(asOf), y: M.t, width: Math.max(0, x(hi) - x(asOf)), height: y(0) - M.t, "class": "known" }, svg);
    st.fogT = el("text", { x: (x(asOf) + x(hi)) / 2, y: (M.t + y(0)) / 2, "text-anchor": "middle", "class": "unknown-t" }, svg);
    st.fogT.textContent = "Not known on " + dLong(asOf);
    /* the decision line */
    el("line", { x1: x(asOf), x2: x(asOf), y1: M.t - 6, y2: y(0), "class": "now" }, svg);
    var nt = el("text", { x: x(asOf) - 6, y: M.t - 10, "text-anchor": "end", "class": "now-t" }, svg);
    nt.textContent = "Decision, " + dLong(asOf);

    /* the series: known part always drawn, the outcome part clipped by the clock */
    var clipId = "rpClip" + Math.round(Math.random() * 1e6);
    var cp = el("clipPath", { id: clipId }, el("defs", {}, svg));
    st.clip = el("rect", { x: x(asOf) - 2, y: 0, width: 0, height: H }, cp);
    st.heads = []; st.postDots = []; st.labels = [];
    series.forEach(function (se) {
      var cls = se.kind;
      if (se.pre.length) {
        var d = "M" + x(se.pre[0].t) + "," + y(se.pre[0].v);
        for (var i = 1; i < se.pre.length; i++) d += "H" + x(se.pre[i].t) + "V" + y(se.pre[i].v);
        d += "H" + x(asOf);
        el("path", { d: d, "class": "ser " + cls }, svg);
        se.pre.forEach(function (p) { el("circle", { cx: x(p.t), cy: y(p.v), r: 4, "class": "dot " + cls }, svg); });
      }
      var sv = se.start ? se.start.v : (se.post[0] ? se.post[0].v : 0);
      var pd = "M" + x(asOf) + "," + y(sv);
      se.post.forEach(function (p) { pd += "H" + x(p.t) + "V" + y(p.v); });
      el("path", { d: pd, "class": "ser " + cls, "clip-path": "url(#" + clipId + ")" }, svg);
      se.post.forEach(function (p) {
        var isEnd = se.end && p.t === se.end.t;
        st.postDots.push({ t: p.t, n: el("circle", { cx: x(p.t), cy: y(p.v), r: isEnd ? 6 : 4, "class": "dot " + cls, opacity: 0 }, svg) });
      });
      st.heads.push({ se: se, n: el("circle", { cx: x(asOf), cy: y(sv), r: 6, "class": "head " + cls }, svg) });
    });
    /* direct labels at each line's end: the name and the 2-year value (or that he left) */
    var labs = series.map(function (se) {
      var last = se.post.length ? se.post[se.post.length - 1] : (se.start || { t: asOf, v: 0 });
      return { se: se, t: last.t, v: last.v, y: y(last.v) };
    });
    if (labs.length === 2 && Math.abs(labs[0].y - labs[1].y) < 34) {
      var a = labs[0].y <= labs[1].y ? labs[0] : labs[1], b = a === labs[0] ? labs[1] : labs[0];
      var mid = (a.y + b.y) / 2; a.y = mid - 17; b.y = mid + 17;
    }
    labs.forEach(function (L) {
      var se = L.se, surname = se.name.split(" ").slice(-1)[0];
      var lx = narrow ? Math.min(x(L.t), W - M.r) - 8 : x(L.t) + 12, anchor = narrow ? "end" : "start";
      var ly = narrow ? Math.max(M.t + 14, L.y - 14) : L.y;
      var grp = el("g", { "class": "lab", opacity: st.phase === "after" ? 1 : 0 }, svg);
      var t1 = el("text", { x: lx, y: ly - 1, "text-anchor": anchor }, grp);
      t1.textContent = surname;
      var t2 = el("text", { x: lx, y: ly + 14, "text-anchor": anchor, "class": "sub" }, grp);
      t2.textContent = se.end ? money(se.end.v) : "left, no value";
      st.labels.push(grp);
    });
    /* hover: a crosshair that snaps to the day under the pointer and reads every series there */
    st.xhair = el("line", { y1: M.t, y2: y(0), "class": "xhair", opacity: 0 }, svg);
    var hit = el("rect", { x: M.l, y: M.t, width: W - M.l - M.r, height: y(0) - M.t, "class": "hit" }, svg);
    hit.addEventListener("pointermove", function (e) { hover(st, e); });
    hit.addEventListener("pointerleave", function () { st.xhair.setAttribute("opacity", 0); st.tip.classList.remove("on"); });
    setProgress(st, st.phase === "after" ? 1 : 0);
  }

  function hover(st, e) {
    var r = st.svg.getBoundingClientRect(), px = e.clientX - r.left;
    var t = st.x0 + (px - st.M.l) / (st.W - st.M.l - st.M.r) * (st.hi - st.x0);
    t = Math.max(st.x0, Math.min(st.shownTo, t));
    var xx = st.x(t);
    st.xhair.setAttribute("x1", xx); st.xhair.setAttribute("x2", xx); st.xhair.setAttribute("opacity", 1);
    var tip = st.tip;
    while (tip.firstChild) tip.removeChild(tip.firstChild);
    var hd = document.createElement("div"); hd.className = "t-d"; hd.textContent = dLong(t) + (t < st.asOf ? ", before the decision" : ", afterwards");
    tip.appendChild(hd);
    st.series.forEach(function (se) {
      var p = valueAt(se, t), row = document.createElement("div"); row.className = "t-r";
      var i = document.createElement("i"); i.className = se.kind;
      var v = document.createElement("span"); v.className = "t-v"; v.textContent = p ? money(p.v) : "no value yet";
      var n = document.createElement("span"); n.className = "t-n"; n.textContent = se.name + (p ? ", valued " + dLong(p.t) : "");
      row.appendChild(i); row.appendChild(v); row.appendChild(n); tip.appendChild(row);
    });
    var fig = st.root.querySelector(".rp-chart"), fr = fig.getBoundingClientRect();
    tip.classList.add("on");
    var left = r.left - fr.left + xx + 14;
    if (left + tip.offsetWidth > fr.width) left = r.left - fr.left + xx - tip.offsetWidth - 14;
    tip.style.left = Math.max(0, left) + "px";
    tip.style.top = (r.top - fr.top + st.M.t) + "px";
  }

  /* Move the clock to fraction f of the way from the decision day to the end of the 2-year read. */
  function setProgress(st, f) {
    var t = st.asOf + f * (st.clockEnd - st.asOf), xx = st.x(t);
    st.shownTo = f > 0 ? t : st.asOf;
    st.clip.setAttribute("width", Math.max(0, xx - st.x(st.asOf) + 3));
    st.fog.setAttribute("x", xx);
    st.fog.setAttribute("width", f >= 1 ? 0 : Math.max(0, st.x(st.hi) - xx));
    st.fogT.setAttribute("opacity", f > 0 || st.phase === "running" ? 0 : 1);
    st.postDots.forEach(function (d) { d.n.setAttribute("opacity", d.t <= t ? 1 : 0); });
    st.heads.forEach(function (h) {
      var p = valueAt(h.se, t), lastT = h.se.post.length ? h.se.post[h.se.post.length - 1].t : st.asOf;
      var ht = Math.min(t, Math.max(lastT, st.asOf));
      h.n.setAttribute("cx", st.x(ht)); h.n.setAttribute("cy", st.y(p ? p.v : 0));
      h.n.setAttribute("opacity", f > 0 && f < 1 ? 1 : 0);
    });
  }

  /* ------------------------------------------------------------ the jump */

  function setClock(st, text, label) {
    if (text != null) st.clockV.textContent = text.toUpperCase();
    if (label != null) st.clockL.textContent = label;
  }

  function finish(st, animate) {
    st.phase = "after";
    var g = G(), dur = animate ? T : function () { return 0; };
    if (!animate) draw(st);
    setProgress(st, 1);
    setClock(st, dLong(st.clockEnd), "Two years later");
    st.root.classList.remove("is-before");
    st.jump.hidden = true; st.back.hidden = false;
    var after = st.after, nums = $$(".rp-num", after), verdict = $("#rpVerdict", st.root);
    if (!g) {
      st.labels.forEach(function (l) { l.setAttribute("opacity", 1); }); st.band.setAttribute("opacity", 1);
      return;
    }
    g.to(st.labels, { attr: { opacity: 1 }, duration: dur(0.4), ease: "power2.out", stagger: dur(0.08) });
    g.to(st.band, { attr: { opacity: 1 }, duration: dur(0.5), ease: "power2.out" });
    g.fromTo(after, { height: 0, autoAlpha: 0 }, { height: "auto", autoAlpha: 1, duration: dur(0.7), ease: "expo.out", clearProps: "height" });
    g.fromTo($$(".rp-o", after), { y: dur(16), autoAlpha: 0 }, { y: 0, autoAlpha: 1, duration: dur(0.6), ease: "expo.out", stagger: dur(0.08), delay: dur(0.1) });
    nums.forEach(function (n) {
      var end = parseFloat(n.getAttribute("data-v")); if (isNaN(end)) return;
      var o = { v: 0 };
      g.to(o, { v: end, duration: dur(1.2), ease: "expo.out", delay: dur(0.2), onUpdate: function () { n.textContent = signed(o.v); }, onComplete: function () { n.textContent = signed(end); } });
    });
    if (verdict) g.fromTo(verdict, { y: dur(6), autoAlpha: 0 }, { y: 0, autoAlpha: 1, duration: dur(0.5), ease: "power2.out", delay: dur(0.5) });
  }

  function jump(st) {
    if (st.phase !== "before") return;
    var g = G();
    if (!g || RM.matches) { finish(st, false); st.back.focus(); return; }
    st.phase = "running";
    st.jump.disabled = true;
    setClock(st, null, "Moving forward");
    var o = { f: 0 }, lastMonth = -1, sc = { v: st.preTop };
    st.tl = g.timeline({ onComplete: function () { st.jump.disabled = false; finish(st, true); st.back.focus({ preventScroll: true }); } });
    st.tl.to(st.fogT, { attr: { opacity: 0 }, duration: T(0.2), ease: "power2.in" });
    if (st.fullTop !== st.preTop) {
      st.tl.to(sc, { v: st.fullTop, duration: T(0.7), ease: "power2.inOut",
        onUpdate: function () { st.topOverride = sc.v; draw(st); },
        onComplete: function () { st.topOverride = null; draw(st); } });
    }
    st.tl.to(o, { f: 1, duration: T(4.2), ease: "power1.inOut", onUpdate: function () {
      setProgress(st, o.f);
      var t = st.asOf + o.f * (st.clockEnd - st.asOf), d = new Date(t), mk = d.getUTCFullYear() * 12 + d.getUTCMonth();
      if (mk !== lastMonth) { lastMonth = mk; setClock(st, dMonth(t)); }
    } });
  }

  function reset(st) {
    if (st.tl) st.tl.kill();
    st.phase = "before";
    st.topOverride = null;
    st.root.classList.add("is-before");
    draw(st); /* back to the decision-day scale; draw also hides the outcome marks */
    setClock(st, st.clockStart, "Decision day");
    st.back.hidden = true; st.jump.hidden = false; st.jump.disabled = false;
    st.jump.focus({ preventScroll: true });
  }

  /* ------------------------------------------------------------ boot */

  function init(root) {
    if (!root || root.getAttribute("data-rp") === "1") return;
    root.setAttribute("data-rp", "1");
    syncTickets(root.getAttribute("data-key"));
    var dataEl = $("#storyData", root), svg = $("#rpSvg", root);
    var g = G();
    var shirts = $$(".rp-shirt", root);
    if (g && shirts.length) {
      g.fromTo(shirts, { rotation: function (i) { return RM.matches ? 0 : [-8, 6][i % 2]; }, transformOrigin: "50% 0" },
        { rotation: 0, duration: T(1.8), ease: "elastic.out(1,0.3)", stagger: T(0.08), delay: T(0.15) });
    }
    if (!dataEl || !svg) return;
    var data;
    try { data = JSON.parse(dataEl.textContent); } catch (e) { return; }
    var series = data.same ? [seriesOf(data.agent, "agent")] : [seriesOf(data.club, "club"), seriesOf(data.agent, "agent")];
    series = series.filter(Boolean);
    var asOf = parse(data.as_of), clockEnd = addMonths(asOf, 24);
    series.forEach(function (se) { if (se.post.length) clockEnd = Math.max(clockEnd, se.post[se.post.length - 1].t); });
    var tip = document.createElement("div"); tip.className = "rp-tip"; tip.setAttribute("aria-hidden", "true");
    $(".rp-chart", root).appendChild(tip);
    var st = {
      root: root, data: data, svg: svg, series: series, phase: "before", tip: tip, clockEnd: clockEnd,
      clockV: $("#rpClock", root), clockL: $("#rpClockLbl", root), jump: $("#rpJump", root), back: $("#rpBack", root),
      after: $("#rpAfter", root), clockStart: $("#rpClock", root).textContent
    };
    current = st;
    root.classList.add("is-before");
    draw(st);
    st.jump.addEventListener("click", function () { jump(st); });
    st.back.addEventListener("click", function () { reset(st); });
  }

  function syncTickets(key) {
    $$(".rp-tik").forEach(function (a) {
      if (a.getAttribute("data-key") === key) a.setAttribute("aria-current", "true"); else a.removeAttribute("aria-current");
    });
    /* on a phone the tickets scroll sideways: keep the current one in view without moving the page */
    showTicket();
  }

  function showTicket() {
    var tix = document.getElementById("rpTix"), cur = tix && tix.querySelector("[aria-current]");
    if (tix && cur && tix.scrollWidth > tix.clientWidth) {
      tix.scrollLeft = cur.parentElement.offsetLeft - tix.offsetLeft - 4;
    }
  }
  window.addEventListener("load", showTicket);

  function intro() {
    var g = G();
    var bars = $$(".rp-strip .bf");
    if (g && bars.length) g.from(bars, { width: 0, duration: T(1.1), ease: "expo.out", stagger: T(0.07) });
    var tix = $$(".rp-tik");
    if (g && tix.length) g.fromTo(tix, { y: T(10), autoAlpha: 0 }, { y: 0, autoAlpha: 1, duration: T(0.5), ease: "expo.out", stagger: T(0.05), onComplete: showTicket });
    init($("#story"));
  }

  var rz = null;
  window.addEventListener("resize", function () {
    clearTimeout(rz);
    rz = setTimeout(function () {
      if (!current || !document.body.contains(current.root) || current.phase === "running") return;
      draw(current);
    }, 150);
  });
  /* A story link: hold the old story at low opacity while the new one loads (no layout jump). */
  document.addEventListener("htmx:beforeRequest", function (e) {
    var elt = e.detail && e.detail.elt;
    if (!elt || !elt.matches || !elt.matches("a[data-key]")) return;
    syncTickets(elt.getAttribute("data-key"));
    var s = $("#story"), g = G();
    if (current && current.tl) current.tl.kill();
    if (s && g) g.to(s, { autoAlpha: 0.35, duration: T(0.16), ease: "power2.in" });
  });
  document.addEventListener("htmx:load", function (e) {
    var n = e.target || (e.detail && e.detail.elt);
    if (!n || n.id !== "story") return;
    var g = G();
    if (g) g.fromTo(n, { y: T(10), autoAlpha: 0 }, { y: 0, autoAlpha: 1, duration: T(0.45), ease: "expo.out" });
    init(n);
    var top = n.getBoundingClientRect().top;
    if (top < 0 || top > window.innerHeight * 0.6) n.scrollIntoView({ behavior: RM.matches ? "auto" : "smooth", block: "start" });
  });
  document.addEventListener("htmx:afterSettle", function (e) {
    if (e.detail && e.detail.target === document.body) intro(); /* a clock change swaps the whole body */
  });
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", intro); else intro();
})();
