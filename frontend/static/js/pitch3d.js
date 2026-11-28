/* Transfer Decision Agent: the 3D pitch on the Ask answer ("Where <player> plays").
   Progressive enhancement over the flat SVG pitch that result.html renders, opt-in: only an svg.pitch that
   carries data-p3d (the Ask answer) is enhanced; the Replay story pitch is left flat. This file reads that SVG
   (zone rect, the ten team-mates' circles, the pick's token and initials), wraps it in a CSS 3D stage and
   stands the eleven players up as upright markers on the grass. Without this file, without GSAP or without
   3D transforms the flat SVG stays exactly as rendered.
   Motion: when the pitch scrolls into view (or the answer lands in view) the field tilts from top-down into
   a broadcast camera angle, then the players stand up from the shadows they cast. Reduced motion lands the
   final tilted state at once, with no parallax. Every duration goes through T(), like js/shell.js. */
(function () {
  "use strict";

  var VB_W = 420, VB_H = 260;                 /* the pitch SVG's viewBox */
  var FIELD = [14, 14, 392, 232];             /* touchlines and goal lines inside it */
  var TILT = 48;                              /* final camera tilt, degrees */
  var SHIRT_D = "M72 8Q100 26 128 8L172 24L198 76L162 92L154 72L154 210L46 210L46 72L38 92L2 76L28 24Z";
  var COLLAR_D = "M72 8Q100 26 128 8", CUFF_D = "M198 76L162 92M2 76L38 92";
  var SVGNS = "http://www.w3.org/2000/svg";

  var RM = window.matchMedia("(prefers-reduced-motion: reduce)");
  var FINE = window.matchMedia("(hover: hover) and (pointer: fine)");
  var T = function (s) { return RM.matches ? 0 : s; };
  var seq = 0;

  function supports3d() {
    return !!(window.CSS && CSS.supports && CSS.supports("transform-style", "preserve-3d") &&
      CSS.supports("container-type", "inline-size"));
  }
  function num(el, a) { var v = parseFloat(el.getAttribute(a)); return isFinite(v) ? v : null; }
  function px(x) { return (x / VB_W * 100).toFixed(3) + "%"; }
  function py(y) { return (y / VB_H * 100).toFixed(3) + "%"; }
  function el(tag, cls, parent) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (parent) parent.appendChild(e);
    return e;
  }
  function svgEl(tag, attrs, parent) {
    var e = document.createElementNS(SVGNS, tag);
    for (var k in attrs) e.setAttribute(k, attrs[k]);
    if (parent) parent.appendChild(e);
    return e;
  }
  /* The shirt silhouette, the same path as the #shirt symbol in base.html (inlined so the marker does not
     depend on the sprite being on the page). */
  function shirt(cls, initials) {
    var s = svgEl("svg", { viewBox: "0 0 200 216", "class": cls, "aria-hidden": "true", focusable: "false" });
    svgEl("path", { d: SHIRT_D }, s);
    svgEl("path", { d: COLLAR_D, "class": "p3d-trim", "stroke-width": "8" }, s);
    svgEl("path", { d: CUFF_D, "class": "p3d-trim", "stroke-width": "7" }, s);
    if (initials) {
      var t = svgEl("text", { x: "100", y: "152", "text-anchor": "middle" }, s);
      t.textContent = initials;
    }
    return s;
  }
  /* Tags near a touchline would hang off the stage: align them inwards instead of centring. */
  function edge(x) { return x < 70 ? " al-l" : x > VB_W - 70 ? " al-r" : ""; }

  /* "Where Kouassi plays" gives the surname; fall back to the pick hanger, then the initials. */
  function surnameFor(section, initials) {
    var h = section && section.querySelector("h3");
    var first = h && h.firstChild && h.firstChild.nodeType === 3 ? h.firstChild.textContent : "";
    var m = /^\s*Where\s+(.+?)\s+plays\s*$/.exec(first || "");
    if (m && m[1] && m[1] !== "he") return m[1];
    var nm = document.querySelector(".hanger.pick .nm");
    var parts = nm ? nm.textContent.trim().split(/\s+/) : [];
    return parts.length ? parts[parts.length - 1] : initials;
  }

  function addTurf(svg, id) {
    /* Mowing stripes and a far-side shade: tonal, inside the room's palette, shown only once tilted. */
    var defs = svgEl("defs", { "class": "p3d-defs" }, null);
    var pat = svgEl("pattern", { id: id + "-mow", patternUnits: "userSpaceOnUse", x: FIELD[0], y: "0",
      width: (FIELD[2] / 6).toFixed(3), height: VB_H }, defs);
    svgEl("rect", { x: "0", y: "0", width: (FIELD[2] / 12).toFixed(3), height: VB_H, "class": "p3d-mowband" }, pat);
    var g = svgEl("linearGradient", { id: id + "-far", x1: "0", y1: "0", x2: "0", y2: "1" }, defs);
    svgEl("stop", { offset: "0", "class": "p3d-far0" }, g);
    svgEl("stop", { offset: ".55", "class": "p3d-far1" }, g);
    var grp = svgEl("g", { "class": "p3d-turf" }, null);
    svgEl("rect", { x: FIELD[0], y: FIELD[1], width: FIELD[2], height: FIELD[3], fill: "url(#" + id + "-mow)" }, grp);
    svgEl("rect", { x: "1", y: "1", width: "418", height: "258", rx: "8", fill: "url(#" + id + "-far)" }, grp);
    var turf = svg.querySelector(".turf");
    svg.insertBefore(defs, svg.firstChild);
    if (turf && turf.nextSibling) svg.insertBefore(grp, turf.nextSibling); else svg.appendChild(grp);
    return grp;
  }

  function build(svg) {
    if (!svg || svg.closest(".p3d")) return null;
    var tok = svg.querySelector("circle.tok");
    if (!tok) return null;                              /* nothing to stand up: leave the flat pitch alone */
    var tx = num(tok, "cx"), ty = num(tok, "cy");
    if (tx === null || ty === null) return null;
    var others = Array.prototype.slice.call(svg.querySelectorAll("circle.other")).map(function (c) {
      return [num(c, "cx"), num(c, "cy")];
    }).filter(function (p) { return p[0] !== null && p[1] !== null; });
    var zr = svg.querySelector("rect.zone");
    var zone = zr ? [num(zr, "x"), num(zr, "y"), num(zr, "width"), num(zr, "height")] : null;
    if (zone && zone.some(function (v) { return v === null; })) zone = null;
    var tt = svg.querySelector(".tok-t");
    var initials = tt ? tt.textContent.trim() : "";
    var section = svg.closest("section");
    var strong = section && section.querySelector("p strong");
    var zoneName = strong ? strong.textContent.trim() : "";
    var name = surnameFor(section, initials);

    var id = "p3d" + (++seq);
    var stage = document.createElement("div");
    stage.className = "p3d";
    stage.setAttribute("data-p3d-stage", id);
    var cam = el("div", "p3d-cam", stage);
    var plane = el("div", "p3d-plane", cam);
    svg.parentNode.insertBefore(stage, svg);
    plane.appendChild(svg);
    var turf = addTurf(svg, id);
    var layer = el("div", "p3d-layer", plane);
    layer.setAttribute("aria-hidden", "true");

    var glow = null;
    if (zone) {
      glow = el("div", "p3d-zone", layer);
      glow.style.left = px(zone[0]); glow.style.top = py(zone[1]);
      glow.style.width = px(zone[2]); glow.style.height = py(zone[3]);
    }
    /* Team-mates first, ordered from our goal outwards so they rise as a team; the pick last. */
    var pts = others.slice().sort(function (a, b) { return a[0] - b[0] || a[1] - b[1]; });
    var shadows = [], bodies = [], tagEl = null;
    function marker(x, y, pick) {
      var sh = el("i", "p3d-sh" + (pick ? " is-pick" : ""), layer);
      sh.style.left = px(x); sh.style.top = py(y);
      shadows.push(sh);
      var a = el("div", "p3d-a" + (pick ? " is-pick" + edge(x) : ""), layer);
      a.style.left = px(x); a.style.top = py(y);
      a.style.zIndex = String(Math.round(y));         /* nearer players overlap farther ones */
      /* .p3d-b places the body (a CSS translate in % and cqw that GSAP never touches, so it holds through a
         resize); .p3d-s inside it is what stands up. */
      var b = el("div", "p3d-s", el("div", "p3d-b", a));
      if (pick) {
        /* A broadcast-style caption: his name, and under it the position the club asked for. */
        var tag = el("span", "p3d-tag", b);
        tagEl = tag;
        el("b", "p3d-nm", tag).textContent = name;
        if (zoneName) el("span", "p3d-zl", tag).textContent = zoneName;
        b.appendChild(shirt("p3d-shirt", initials));
      } else {
        b.appendChild(shirt("p3d-mini"));
      }
      bodies.push(b);
      return b;
    }
    pts.forEach(function (p) { marker(p[0], p[1], false); });
    var pickBody = marker(tx, ty, true);

    var flat = Array.prototype.slice.call(svg.querySelectorAll(".other, .tokg, .zone"));
    var st = { stage: stage, plane: plane, turf: turf, glow: glow, shadows: shadows, bodies: bodies,
      pickBody: pickBody, tag: tagEl, flat: flat, played: false };
    stage._p3d = st;
    return st;
  }

  /* The caption must not hide a team-mate (football people count to eleven). With the stage in its final
     state, try the caption above the shirt, a little higher, and beside it, sliding sideways, and keep the
     placement that hides the least of any team-mate or of his own shirt while staying inside the stage;
     ties go to the smallest move. Measured, so it holds at any width. Everything here sits above the feet,
     so it stays in front of the grass. */
  function dodge(st) {
    var tag = st.tag;
    if (!tag) return;
    var set = function (dx, dy) {
      tag.style.setProperty("--p3d-dx", dx.toFixed(1) + "px");
      tag.style.setProperty("--p3d-dy", dy.toFixed(1) + "px");
    };
    set(0, 0);
    var own = st.pickBody.querySelector("svg");
    var obstacles = st.bodies.filter(function (b) { return b !== st.pickBody; }).map(function (b) {
      return (b.firstElementChild || b).getBoundingClientRect();
    });
    if (own) obstacles.push(own.getBoundingClientRect());
    var box = st.stage.getBoundingClientRect();
    var t0 = tag.getBoundingClientRect(), w = t0.width || 1;
    var sh = own ? own.getBoundingClientRect().height : 0;
    var dxs = [0];
    for (var k = 1; k <= 12; k++) { dxs.push(k * w / 8); dxs.push(-k * w / 8); }
    var best = null;
    [0, -sh * 0.5, sh * 0.5, -sh, sh].forEach(function (dy, j) {
      dxs.forEach(function (dx) {
        set(dx, dy);
        var r = tag.getBoundingClientRect();
        if (r.left < box.left - 0.5 || r.right > box.right + 0.5 || r.top < box.top - 0.5) return;
        var cover = 0;
        obstacles.forEach(function (m) {
          var ix = Math.max(0, Math.min(r.right, m.right) - Math.max(r.left, m.left));
          var iy = Math.max(0, Math.min(r.bottom, m.bottom) - Math.max(r.top, m.top));
          var f = ix * iy / Math.max(1, m.width * m.height);
          if (f > 0.02) cover += f;
        });
        var cost = cover + 0.04 * Math.abs(dx) / w + 0.03 * j;
        if (!best || cost < best.cost - 1e-6) best = { dx: dx, dy: dy, cost: cost };
      });
    });
    if (best) set(best.dx, best.dy); else set(0, 0);
  }

  /* The final state is CSS (.p3d.is-up); GSAP only animates towards it, so reduced motion, a missing GSAP
     or an interrupted tween all end on the same picture. */
  function play(st) {
    if (st.played) return;
    st.played = true;
    var G = window.gsap, s = st.stage;
    /* The flat zone, dots and token fade from the opacity they had (the zone is drawn at .14). */
    var was = st.flat.map(function (e) { return parseFloat(getComputedStyle(e).opacity) || 0; });
    s.classList.add("is-up");
    dodge(st);                                          /* measured in the final state, before any tween */
    if (!G || !T(1)) { parallax(st); return; }
    var standers = st.bodies.filter(function (b) { return b !== st.pickBody; });
    var tl = G.timeline({ defaults: { overwrite: "auto" }, onComplete: function () { parallax(st); } });
    tl.fromTo(s, { "--p3d-rx": 0 }, { "--p3d-rx": TILT, duration: T(1.05), ease: "power3.inOut" }, T(0.1))
      .fromTo(st.flat, { opacity: function (i) { return was[i]; } }, { opacity: 0, duration: T(0.45),
        ease: "power2.out" }, T(0.45))
      .fromTo(st.turf, { autoAlpha: 0 }, { autoAlpha: 1, duration: T(0.8), ease: "power2.out" }, T(0.35))
      .fromTo(st.shadows, { autoAlpha: 0, scale: 0.4 }, { autoAlpha: 1, scale: 1, duration: T(0.5),
        ease: "power2.out", stagger: T(0.02) }, T(0.5))
      .fromTo(standers, { rotationX: 84, autoAlpha: 0 }, { rotationX: 0, autoAlpha: 1, duration: T(0.65),
        ease: "back.out(1.6)", stagger: T(0.03) }, T(0.68))
      .fromTo(st.pickBody, { rotationX: 84, autoAlpha: 0 }, { rotationX: 0, autoAlpha: 1, duration: T(0.8),
        ease: "back.out(1.9)" }, T(0.98));
    if (st.glow) tl.fromTo(st.glow, { autoAlpha: 0, scale: 0.92 }, { autoAlpha: 1, scale: 1, duration: T(0.9),
      ease: "expo.out" }, T(0.8));
    st.tl = tl;
  }

  /* A few degrees of camera orbit under a mouse; none on touch or under reduced motion. */
  function parallax(st) {
    var G = window.gsap, s = st.stage;
    if (!G || st.px || RM.matches || !FINE.matches) return;
    st.px = true;
    var mv = function (e) {
      if (e.pointerType && e.pointerType !== "mouse") return;
      if (RM.matches) return;
      var r = s.getBoundingClientRect();
      var nx = Math.max(-1, Math.min(1, ((e.clientX - r.left) / r.width) * 2 - 1));
      var ny = Math.max(-1, Math.min(1, ((e.clientY - r.top) / r.height) * 2 - 1));
      G.to(s, { "--p3d-rz": nx * -3, "--p3d-py": ny * 3, duration: 0.6, ease: "power3.out", overwrite: "auto" });
    };
    var out = function () {
      G.to(s, { "--p3d-rz": 0, "--p3d-py": 0, duration: 0.8, ease: "expo.out", overwrite: "auto" });
    };
    s.addEventListener("pointermove", mv);
    s.addEventListener("pointerleave", out);
  }

  var io = null, watched = [];
  function watch(st) {
    if (!("IntersectionObserver" in window)) { play(st); return; }
    if (!io) io = new IntersectionObserver(function (entries) {
      entries.forEach(function (en) {
        if (!en.isIntersecting || !en.target._p3d) return;
        io.unobserve(en.target);
        play(en.target._p3d);
      });
    }, { threshold: 0.45 });
    io.observe(st.stage);
    watched.push(st.stage);
  }
  function prune() {
    watched = watched.filter(function (s) {
      if (s.isConnected) return true;
      if (io) io.unobserve(s);
      if (s._p3d && s._p3d.tl) s._p3d.tl.kill();
      return false;
    });
  }

  /* Put a stage back to the flat SVG it wrapped. A stage without its state object is a copy (an HTMX history
     snapshot taken mid-animation, say): it is frozen, so it is unwrapped and built again. */
  function unwrap(stage) {
    var svg = stage.querySelector("svg.pitch");
    if (stage._p3d && stage._p3d.tl) stage._p3d.tl.kill();
    if (io) io.unobserve(stage);
    if (!svg) { stage.remove(); return; }
    Array.prototype.forEach.call(svg.querySelectorAll(".p3d-defs, .p3d-turf"), function (n) { n.remove(); });
    Array.prototype.forEach.call(svg.querySelectorAll(".other, .tokg, .zone"), function (n) {
      n.style.removeProperty("opacity"); n.style.removeProperty("visibility");
    });
    stage.parentNode.insertBefore(svg, stage);
    stage.remove();
  }

  function enhance() {
    if (!supports3d()) return;
    Array.prototype.forEach.call(document.querySelectorAll(".p3d"), function (s) { if (!s._p3d) unwrap(s); });
    prune();
    var svgs = document.querySelectorAll("svg.pitch[data-p3d]");
    for (var i = 0; i < svgs.length; i++) {
      if (svgs[i].closest(".p3d")) continue;
      var st = build(svgs[i]);
      if (!st) continue;
      if (RM.matches) play(st); else watch(st);
    }
  }

  /* A width change moves the players: re-place the captions of settled pitches. */
  var rz = 0;
  window.addEventListener("resize", function () {
    window.clearTimeout(rz);
    rz = window.setTimeout(function () {
      Array.prototype.forEach.call(document.querySelectorAll(".p3d.is-up"), function (s) {
        var st = s._p3d;
        if (st && !(st.tl && st.tl.isActive())) dodge(st);
      });
    }, 150);
  });

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", enhance);
  else enhance();
  document.addEventListener("htmx:afterSettle", enhance);
  /* Back and forward restore a saved copy of the page: rebuild its pitch from the flat SVG inside. */
  document.addEventListener("htmx:historyRestore", enhance);
  window.addEventListener("pageshow", function (e) { if (e.persisted) enhance(); });
  /* Turning reduced motion on mid-session lands any pending pitch at once. */
  var onRM = function () { if (RM.matches) watched.forEach(function (s) { if (s._p3d) play(s._p3d); }); };
  if (RM.addEventListener) RM.addEventListener("change", onRM);
})();
