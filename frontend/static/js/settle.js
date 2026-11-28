/* The Ask answer (partials/result.html) and the player summary dialog: keep each source popover 16px inside the
   viewport. Many cites sit at the right edge of a column (the alternatives' fees, the settle-in comparison), where
   the centred .cite-pop from app.css would run past a 390px screen and scroll the page sideways. Runs after
   js/shell.js opens the popover. */
(function () {
  var PAD = 16;
  function fit(pop) {
    pop.style.marginLeft = "";
    var r = pop.getBoundingClientRect();
    if (!r.width) return;
    var dx = 0;
    if (r.right > window.innerWidth - PAD) dx = window.innerWidth - PAD - r.right;
    if (r.left + dx < PAD) dx = PAD - r.left;
    if (dx) pop.style.marginLeft = dx + "px";
  }
  function onEvent(e) {
    var c = e.target.closest && e.target.closest("#result .cite, dialog.pm .cite");
    if (!c) return;
    requestAnimationFrame(function () {
      var p = c.querySelector(".cite-pop");
      if (p) fit(p);
    });
  }
  ["mouseover", "focusin", "click"].forEach(function (t) { document.addEventListener(t, onEvent, true); });
})();
