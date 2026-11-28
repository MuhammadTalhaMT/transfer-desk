/* Track record page (backtest.html): the headline figure counts up, the bars and the weight strips grow in. Moved
   out of the former js/app.js unchanged; it plugs into js/shell.js through window.TDA and TDA.on. */
(function () {
  var TDA = window.TDA; if (!TDA) return; /* js/shell.js did not load */
  var $ = TDA.$, $$ = TDA.$$, T = TDA.T, RM = TDA.RM, G = TDA.G, F = TDA.F, to = TDA.to, fromTo = TDA.fromTo, set = TDA.set;
  var countFig = TDA.countFig;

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

  /* "What is your club's goal?": a tablist over one pane per goal. Server-rendered with the tablist hidden and
     every pane shown, so without JS all three goals read in order; boot unhides the switch and shows one pane. */
  function goalSelect(btn, focus) {
    var list = btn.closest(".tr-seg"); if (!list) return;
    var card = list.closest(".tr-goal");
    $$('[role="tab"]', list).forEach(function (b) {
      var on = b === btn;
      b.setAttribute("aria-selected", on ? "true" : "false");
      b.tabIndex = on ? 0 : -1;
      var pane = card && card.querySelector("#" + b.getAttribute("aria-controls"));
      if (pane) pane.hidden = !on;
    });
    if (focus) btn.focus();
    var pane = card && card.querySelector("#" + btn.getAttribute("aria-controls"));
    if (pane && G && !(RM && RM.matches)) G.fromTo(pane, { opacity: 0, y: 6 }, { opacity: 1, y: 0, duration: T(0.3), ease: "power2.out", clearProps: "transform,opacity" });
  }

  function goalBoot() {
    $$(".tr-goal .tr-seg").forEach(function (list) {
      var sel = list.querySelector('[aria-selected="true"]') || list.querySelector('[role="tab"]');
      list.hidden = false;
      if (sel) {
        var card = list.closest(".tr-goal");
        $$('[role="tab"]', list).forEach(function (b) {
          var pane = card && card.querySelector("#" + b.getAttribute("aria-controls"));
          if (pane) pane.hidden = b !== sel;
        });
      }
    });
  }

  /* ------------------------------------------------------------ the shell's hook points (js/shell.js) */
  TDA.on("boot", function () { goalBoot(); backtestIntro(); });
  TDA.on("click", function (e) {
    var btn = e.target.closest && e.target.closest('.tr-seg [role="tab"]');
    if (!btn) return;
    goalSelect(btn, false);
    return true;
  });
  TDA.on("keydown", function (e) {
    var btn = e.target.closest && e.target.closest('.tr-seg [role="tab"]');
    if (!btn) return;
    var tabs = $$('[role="tab"]', btn.closest(".tr-seg")), i = tabs.indexOf(btn), j = -1;
    if (e.key === "ArrowRight" || e.key === "ArrowDown") j = (i + 1) % tabs.length;
    else if (e.key === "ArrowLeft" || e.key === "ArrowUp") j = (i - 1 + tabs.length) % tabs.length;
    else if (e.key === "Home") j = 0;
    else if (e.key === "End") j = tabs.length - 1;
    if (j < 0) return;
    e.preventDefault();
    goalSelect(tabs[j], true);
    return true;
  });
})();
