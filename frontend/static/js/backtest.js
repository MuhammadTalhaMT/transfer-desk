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

  /* ------------------------------------------------------------ the shell's hook points (js/shell.js) */
  TDA.on("boot", backtestIntro);
})();
