/* Approvals page (queue.html, partials/proposal_row.html): the approve, reject and send confirms and their motions
   on the player avatars (.mav). It plugs into js/shell.js through window.TDA and TDA.on. Reduced motion: T() makes
   every duration 0, so the final state lands at once. */
(function () {
  var TDA = window.TDA; if (!TDA) return; /* js/shell.js did not load */
  var $ = TDA.$, $$ = TDA.$$, T = TDA.T, RM = TDA.RM, G = TDA.G, F = TDA.F, to = TDA.to, fromTo = TDA.fromTo, set = TDA.set;

  /* ------------------------------------------------------------ approvals */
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
    var sh = $$(".mav", art), pill = $(".q-meta .pill", art);
    if (pill) G.fromTo(pill, { autoAlpha: 0, scale: RM.matches ? 1 : 0.9 }, { autoAlpha: 1, scale: 1, duration: T(0.4), ease: "back.out(2)" });
    if (kind === "reject") {
      /* the avatars settle down and grey (the .is-rejected rule); the motion only eases them there */
      G.fromTo(sh, { y: T(-6) }, { y: 0, duration: T(0.6), ease: "power2.out", stagger: T(0.04), clearProps: "transform" });
    } else if (kind === "approve" && !art.classList.contains("prop-sent")) {
      G.fromTo(sh, { scale: RM.matches ? 1 : 0.88 }, { scale: 1, duration: T(0.5), ease: "back.out(2.2)", stagger: T(0.05), clearProps: "transform" });
    } else if (kind === "send" || (kind === "approve" && art.classList.contains("prop-sent"))) {
      /* the avatars leave to the right, the sent tag (a tick, or "Sent to the club" on a noticed card) holds
         their place, then they come back as the history row shows them (the page-load state of a sent draft) */
      var tag = $(".sent-tag", art);
      G.timeline({ onComplete: function () { art.classList.add("is-sent"); G.set(sh.concat(tag ? [tag] : []), { clearProps: "all" }); } })
        .to(sh, { x: T(160), autoAlpha: 0, duration: T(0.6), ease: "expo.in", stagger: T(0.05) })
        .fromTo(tag, { autoAlpha: 0, y: T(6) }, { autoAlpha: 1, y: 0, duration: T(0.35), ease: "power2.out" })
        .to(tag, { autoAlpha: 0, duration: T(0.3), ease: "power2.in" }, "+=" + T(1.2))
        .fromTo(sh, { x: 0, y: T(-8), autoAlpha: 0 }, { y: 0, autoAlpha: 1, duration: T(0.45), ease: "expo.out", stagger: T(0.04) });
      if (!T(1)) art.classList.add("is-sent");
    }
  }

  /* The waiting cards' avatars rise in once; a card a watch just noticed is js/proactive.js's to move. */
  function queueIntro() {
    var sh = $$(".prop.q-card:not([data-noticed]) .mav");
    if (G && sh.length && T(1)) G.from(sh, { y: 8, autoAlpha: 0, duration: 0.5, ease: "expo.out", stagger: 0.04, clearProps: "all" });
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
