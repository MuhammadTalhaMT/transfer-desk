/* The Ask answer (partials/result.html) and the player summary dialog: keep each source popover 16px inside the
   viewport. Many cites sit at the right edge of a column (the alternatives' fees, the settle-in comparison), where
   the centred .cite-pop from app.css would run past a 390px screen and scroll the page sideways. Runs after
   js/shell.js opens the popover.
   In the dialog the popover is placed with position:fixed from its icon, because the dialog scrolls (overflow:auto)
   and would clip an absolute popover at its edges. The "Remembered" list (details.mem) gets the same nudge. */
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
  function fitFixed(cite, pop) {
    var s = pop.style;
    s.position = "fixed"; s.transform = "none"; s.marginLeft = ""; s.left = "0px"; s.top = "0px";
    var p = pop.getBoundingClientRect();
    if (!p.width) return;
    var b = (cite.querySelector(".cite-btn") || cite).getBoundingClientRect();
    var W = window.innerWidth, H = window.innerHeight;
    var left = Math.min(Math.max(b.left + b.width / 2 - p.width / 2, PAD), W - PAD - p.width);
    var top = b.bottom + 6;
    if (top + p.height > H - PAD && b.top - 6 - p.height >= PAD) top = b.top - 6 - p.height;
    s.left = Math.max(left, PAD) + "px"; s.top = top + "px";
  }
  function onEvent(e) {
    var c = e.target.closest && e.target.closest("#result .cite, dialog.pm .cite");
    if (!c) return;
    requestAnimationFrame(function () {
      var p = c.querySelector(".cite-pop");
      if (!p) return;
      if (c.closest("dialog.pm")) fitFixed(c, p); else fit(p);
    });
  }
  ["mouseover", "focusin", "click"].forEach(function (t) { document.addEventListener(t, onEvent, true); });
  // a fixed popover does not follow the dialog's scroll: hide it until the next hover
  document.addEventListener("scroll", function (e) {
    var d = e.target && e.target.closest && e.target.closest("dialog.pm");
    if (!d) return;
    Array.prototype.forEach.call(d.querySelectorAll(".cite.is-open"), function (c) { c.classList.remove("is-open"); });
    if (document.activeElement && document.activeElement.closest && document.activeElement.closest("dialog.pm .cite")) document.activeElement.blur();
  }, true);
  document.addEventListener("toggle", function (e) {
    var d = e.target;
    if (!d.matches || !d.matches("details.mem") || !d.open) return;
    var p = d.querySelector(".mem-pop");
    if (p) fit(p);
  }, true);
})();
