/* "Will he settle in?" (partials/result.html, section w2): keep each source popover 16px inside the viewport.
   Its cites sit at the right edge of the column (minutes, comparison lede), where the centred .cite-pop from
   app.css would run past a 390px screen and scroll the page sideways. Runs after app.js opens the popover. */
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
    var c = e.target.closest && e.target.closest('section[aria-labelledby="w2"] .cite');
    if (!c) return;
    requestAnimationFrame(function () {
      var p = c.querySelector(".cite-pop");
      if (p) fit(p);
    });
  }
  ["mouseover", "focusin", "click"].forEach(function (t) { document.addEventListener(t, onEvent, true); });
})();
