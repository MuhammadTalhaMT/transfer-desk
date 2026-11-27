/* Approvals page (queue.html, proposal rows): the approve, reject and send confirms and their motions. Moved out of
   the former js/app.js unchanged; it plugs into js/shell.js through window.TDA and TDA.on. */
(function () {
  var TDA = window.TDA; if (!TDA) return; /* js/shell.js did not load */
  var $ = TDA.$, $$ = TDA.$$, T = TDA.T, RM = TDA.RM, G = TDA.G, F = TDA.F, to = TDA.to, fromTo = TDA.fromTo, set = TDA.set;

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

  function queueIntro() {
    var sh = $$(".prop:not(.is-sent):not(.is-rejected) .mshirt");
    if (G && sh.length) G.fromTo(sh, { rotation: function () { return RM.matches ? 0 : G.utils.random(-12, 12); }, transformOrigin: "50% 0" },
      { rotation: 0, duration: T(1.4), ease: "elastic.out(1,.3)", stagger: T(0.05) });
  }

  /* ------------------------------------------------------------ the shell's hook points (js/shell.js) */
  TDA.on("boot", queueIntro);
  TDA.on("click:late", function (e) {
    var t = e.target;
    var cf = t.closest("[data-confirm]");
    if (cf) { openConfirm(cf); return true; }
    var cancel = t.closest("[data-cancel]");
    if (cancel) { closeConfirm(cancel.closest(".confirm")); return true; }
    return false;
  });
  TDA.on("input", function (e) { var f = e.target.closest && e.target.closest(".confirm"); if (f) validateReason(f); });
  TDA.on("load", function (el) {
    if (el.classList && el.classList.contains("prop")) { propActed(el); return true; }
    if (el.id === "qTitle") { fromTo(el, { autoAlpha: 0, y: T(6) }, { autoAlpha: 1, y: 0, duration: T(0.35), ease: "expo.out" }); return true; }
    return false;
  });
})();
