/* The Transfer Agent chat column (partials/followup_column.html, followup.html, agent_entry.html, revision.html;
   chat.css). Loaded from the Ask page's aside slot, after js/shell.js and js/ask.js.

   - The conversation: every #result swap and every page load brings a #followup section for the run on the card
     (inside the answer, so the HTMX answer carries it). It is moved into the column (#agBody) and the conversation
     is loaded from GET /runs/{card run}/followup, unless the column already holds the conversation that run belongs
     to (the root run itself, or a re-solve one of its follow-ups made): then the incoming copy is dropped, so
     "Use this pick" and Undo change the card and leave the chat alone. Only one #followup is ever in the page.
   - Asking: the form posts to POST /runs/{root}/followup (hx-sync drops a second submit). The question bubble and
     a thinking state are added at once; a failed request takes them away and gives the field back.
   - The pick card: the Before/After panel (shown after a re-solve answer, or on "Show on the card", while the card
     shows the root run) and the Undo bar (while the card shows a re-solve of the conversation) are copied from
     the answer's <template>s and moved to the top of the card. "Use" and Undo are GET /?run_id=N swapped into
     #result with the URL pushed. "Send for approval" posts /runs/{run}/queue; its HX-Trigger (tda:queued) is toasted.
   - The column: closed on load, opened from "Change this pick" or the phone pill. Desktop: a grid track that eases
     from 0 to its width (none while dragging, on a window resize or with reduced motion), a resizer (320px up, the
     answer keeps 480px, at most 60%; arrow keys; double-click resets; width kept in localStorage tda-chat-w), and
     the sidebar collapses while it is open unless the user toggled the sidebar themselves (tda-chat-sb = "user").
     760px and below: a full-screen sheet with the page behind inert. Esc closes it when nothing else took Esc.
   Every listener is delegated from document and no node is held across swaps: a clock change swaps the whole
   body, and the state is put back after it. */
(function () {
  "use strict";
  if (window.TDA_CHAT) return; /* the body swap of a clock change runs this script again */
  window.TDA_CHAT = true;

  var TDA = window.TDA || null;
  var KEY_W = "tda-chat-w", KEY_SB = "tda-chat-sb", MIN_W = 320, MIN_ANSWER = 480, MAX_SHARE = 0.6, STEP = 16;
  var PHONE = window.matchMedia("(max-width:760px)"), RM = window.matchMedia("(prefers-reduced-motion: reduce)");
  var state = { open: false, preview: null, autoSb: false, selfSb: 0, animT: 0, toastT: 0, focusBack: null, swapToast: null };

  function $(s, r) { return (r || document).querySelector(s); }
  function $$(s, r) { return Array.prototype.slice.call((r || document).querySelectorAll(s)); }
  var store = TDA && TDA.store ? TDA.store : {
    get: function (k) { try { return localStorage.getItem(k); } catch (e) { return null; } },
    set: function (k, v) { try { localStorage.setItem(k, v); } catch (e) { /* storage off */ } },
    del: function (k) { try { localStorage.removeItem(k); } catch (e) { /* storage off */ } }
  };
  function shell() { return $(".shell.has-aside"); }
  function col() { return $("#agCol"); }
  function body() { return $("#agBody"); }
  function conv() { var b = body(); return b ? $("#followup", b) : null; }
  function num(v) { var n = parseInt(v, 10); return isNaN(n) ? null : n; }
  function desktopSb() { return window.innerWidth > 900; }

  /* ------------------------------------------------------------ width */
  function sbWidth() {
    if (!desktopSb()) return 0;
    return document.documentElement.getAttribute("data-sb") === "collapsed" ? 76 : 248;
  }
  function bounds() {
    var space = document.documentElement.clientWidth - sbWidth();
    var max = Math.min(Math.round(space * MAX_SHARE), space - MIN_ANSWER);
    return { min: MIN_W, max: Math.max(MIN_W, max), def: Math.round(Math.max(360, space * 0.42)) };
  }
  function clamp(w, b) { return Math.max(b.min, Math.min(b.max, Math.round(w))); }
  function width() {
    var b = bounds(), saved = num(store.get(KEY_W));
    return clamp(saved != null ? saved : b.def, b);
  }
  function applyW(w) {
    var sh = shell(), r = $("#agRsz"), b = bounds();
    if (!sh) return;
    w = clamp(w == null ? width() : w, b);
    sh.style.setProperty("--ag-w", w + "px");
    if (r) {
      r.setAttribute("aria-valuemin", String(b.min)); r.setAttribute("aria-valuemax", String(b.max));
      r.setAttribute("aria-valuenow", String(w)); r.setAttribute("aria-valuetext", w + " pixels wide");
    }
    return w;
  }

  /* ------------------------------------------------------------ sidebar: collapsed while the column is open */
  function syncSb() {
    var b = $("#sbCol"); if (!b) return;
    var c = document.documentElement.getAttribute("data-sb") === "collapsed";
    b.setAttribute("aria-expanded", String(!c));
    b.setAttribute("aria-label", c ? "Expand sidebar" : "Collapse sidebar");
    b.setAttribute("title", (c ? "Expand sidebar" : "Collapse sidebar") + " ([)");
  }
  function userSb() { return store.get(KEY_SB) === "user"; }
  function setSb(collapsed) {
    var r = document.documentElement, now = r.getAttribute("data-sb") === "collapsed";
    if (now === collapsed) return;
    state.selfSb++;
    if (collapsed) r.setAttribute("data-sb", "collapsed"); else r.removeAttribute("data-sb");
    syncSb();
  }
  function autoCollapse() {
    if (!desktopSb() || userSb()) return;
    if (document.documentElement.getAttribute("data-sb") !== "collapsed") { setSb(true); state.autoSb = true; }
  }
  function autoExpand() {
    if (state.autoSb && !userSb()) setSb(false);
    state.autoSb = false;
  }
  /* A data-sb change this script did not make is the user's own toggle (the button or "["): from then on the
     column leaves the sidebar alone. */
  new MutationObserver(function (list) {
    list.forEach(function () {
      if (state.selfSb > 0) { state.selfSb--; return; }
      store.set(KEY_SB, "user"); state.autoSb = false;
    });
    if (state.open) applyW();
  }).observe(document.documentElement, { attributes: true, attributeFilter: ["data-sb"] });

  /* ------------------------------------------------------------ open and close */
  function animate() {
    var sh = shell(); if (!sh || RM.matches) return;
    sh.classList.add("ag-anim");
    window.clearTimeout(state.animT);
    state.animT = window.setTimeout(function () { var s = shell(); if (s) s.classList.remove("ag-anim"); }, 420);
  }
  function setPhoneModal(on) {
    var c = col(), a = $("#aside");
    $$("body > .shell > .col, body > .shell > .sb, body > .skip").forEach(function (el) { el.inert = on; });
    if (c) { if (on) { c.setAttribute("role", "dialog"); c.setAttribute("aria-modal", "true"); } else { c.removeAttribute("role"); c.removeAttribute("aria-modal"); } }
    if (a) a.inert = false;
    document.documentElement.classList.toggle("cpd-on", on); /* app.css: the page behind does not scroll */
  }
  function syncPill() {
    var p = $("#agPill"), sh = shell();
    if (!p || !sh) return;
    var show = PHONE.matches && !state.open && !!$("#agEntry");
    p.hidden = !show; p.setAttribute("aria-expanded", String(state.open));
    sh.classList.toggle("ag-pilled", show);
  }
  function setOpen(open, opt) {
    opt = opt || {};
    var sh = shell(); if (!sh) return;
    if (open === state.open && sh.classList.contains("ag-open") === open) return;
    state.open = open;
    if (PHONE.matches) {
      sh.classList.toggle("ag-open", open);
      setPhoneModal(open);
    } else {
      setPhoneModal(false);
      if (opt.anim !== false) animate();
      if (open) autoCollapse(); else autoExpand();
      applyW();
      sh.classList.toggle("ag-open", open);
    }
    syncPill();
    if (open) { var lg = $("#agBody #fu-list"); if (lg) lg.scrollTop = lg.scrollHeight; }
    if (opt.focus === false) return;
    if (open) {
      state.focusBack = opt.from || null;
      var inp = $("#agBody #fu-input") || $("#agClose");
      if (inp) window.setTimeout(function () { inp.focus({ preventScroll: true }); }, PHONE.matches || RM.matches ? 0 : 60);
    } else {
      var back = state.focusBack && document.contains(state.focusBack) && state.focusBack.offsetParent !== null ? state.focusBack : null;
      back = back || ($("#agPill") && !$("#agPill").hidden ? $("#agPill") : $("#agEntry [data-ag-open]"));
      if (back && back.offsetParent !== null) back.focus({ preventScroll: true });
      state.focusBack = null;
    }
  }

  /* ------------------------------------------------------------ the resizer */
  var drag = null;
  document.addEventListener("pointerdown", function (e) {
    var r = e.target.closest && e.target.closest("#agRsz");
    if (!r || e.button !== 0 || !state.open || PHONE.matches) return;
    var sh = shell(); if (!sh) return;
    e.preventDefault();
    drag = { x: e.clientX, w: col() ? col().getBoundingClientRect().width : width(), id: e.pointerId };
    try { r.setPointerCapture(e.pointerId); } catch (err) { /* capture is a nicety */ }
    sh.classList.add("ag-drag");
  });
  document.addEventListener("pointermove", function (e) {
    if (!drag) return;
    applyW(drag.w + (drag.x - e.clientX));
  });
  function endDrag() {
    if (!drag) return;
    drag = null;
    var sh = shell(); if (sh) sh.classList.remove("ag-drag");
    var r = $("#agRsz"); if (r) store.set(KEY_W, r.getAttribute("aria-valuenow"));
  }
  document.addEventListener("pointerup", endDrag);
  document.addEventListener("pointercancel", endDrag);
  document.addEventListener("dblclick", function (e) {
    if (!e.target.closest || !e.target.closest("#agRsz")) return;
    store.del(KEY_W); animate(); applyW(bounds().def);
    toast("Panel back to its default width.");
  });

  /* ------------------------------------------------------------ the toast (#toast in base.html) */
  function toast(text) {
    var t = $("#toast"), tx = $("#toastTxt");
    if (!t || !tx) return;
    tx.textContent = text;
    window.clearTimeout(state.toastT);
    if (TDA && TDA.fromTo && window.gsap) TDA.fromTo(t, { autoAlpha: 0, y: TDA.T(12) }, { autoAlpha: 1, y: 0, duration: TDA.T(0.3), ease: "expo.out" });
    else t.style.visibility = "visible";
    state.toastT = window.setTimeout(function () {
      if (TDA && TDA.to && window.gsap) TDA.to(t, { autoAlpha: 0, duration: TDA.T(0.25) });
      else t.style.visibility = "hidden";
    }, 4200);
  }

  /* ------------------------------------------------------------ the conversation */
  function belongs(cur, run) {
    if (!cur || run == null) return false;
    return num(cur.getAttribute("data-chat-run")) === run || num(cur.getAttribute("data-card-run")) === run ||
      !!cur.querySelector('[data-after-run="' + run + '"]');
  }
  function noneState() {
    var b = body(); if (!b || $(".ag-none", b)) return;
    var tpl = $("#agNoneTpl");
    b.replaceChildren(tpl ? tpl.content.cloneNode(true) : document.createTextNode(""));
  }
  function load(sec) {
    var src = $("#fu-list[data-src]", sec);
    if (!src || !window.htmx) return;
    window.htmx.ajax("GET", src.getAttribute("data-src"), { target: sec, swap: "outerHTML" });
  }
  /* Called after every swap and on boot. resultSwap: a #result swap or a page load, where a missing section
     means the card has no answer to change. */
  function adopt(resultSwap) {
    var b = body(); if (!b) return;
    var cur = conv();
    $$("#followup").forEach(function (sec) {
      if (b.contains(sec)) return;
      var run = num(sec.getAttribute("data-card-run"));
      if (cur && belongs(cur, run)) { sec.remove(); return; }
      b.replaceChildren(sec);
      cur = sec;
      state.preview = null;
      load(sec);
    });
    if (resultSwap && !$("#result #agEntry") && !$("#result #followup")) {
      if (cur) { cur.remove(); state.preview = null; }
      noneState();
    }
    if (cur && !b.contains(cur)) cur = null;
    if (!$("#followup", b) && !$(".ag-none", b)) noneState();
    var c = col(); if (c) c.setAttribute("data-chat-run", cur ? cur.getAttribute("data-chat-run") : "");
    decorate();
  }

  function fill(slot, tpl) {
    if (!slot) return;
    if (!tpl) { slot.replaceChildren(); slot.hidden = true; return; }
    if (slot.getAttribute("data-from") === tpl.getAttribute("data-after-run") + ":" + tpl.className && !slot.hidden) return;
    slot.replaceChildren(tpl.content.cloneNode(true));
    slot.setAttribute("data-from", tpl.getAttribute("data-after-run") + ":" + tpl.className);
    slot.hidden = false;
    if (window.htmx) window.htmx.process(slot);
  }
  /* The pick card: the Undo bar while it shows a re-solve of this conversation, the Before/After panel while it
     shows the root run and a preview is asked for. Both go to the top of the card. */
  function decorate() {
    var entry = $("#agEntry"), sec = conv();
    syncPill();
    if (!entry) return;
    var card = num(entry.getAttribute("data-card-run")), root = sec ? num(sec.getAttribute("data-chat-run")) : null;
    var holder = entry.closest(".hanger, .pick-card, article") || entry.parentNode;
    var undo = $("#agUndoSlot"), ba = $("#agBaSlot");
    var undoTpl = sec && root !== card ? $('template.ag-tpl-undo[data-after-run="' + card + '"]', sec) : null;
    var baTpl = sec && root === card && state.preview != null ? $('template.ag-tpl-ba[data-after-run="' + state.preview + '"]', sec) : null;
    if (!baTpl) state.preview = null;
    fill(undo, undoTpl); fill(ba, baTpl);
    [ba, undo].forEach(function (s) { if (s && !s.hidden && holder && s.parentNode !== holder) holder.insertBefore(s, holder.firstChild); });
    entry.classList.toggle("ag-changed", !!undoTpl);
  }
  function preview(run, focus) {
    state.preview = run;
    decorate();
    var p = $("#agBa");
    if (!p) return;
    p.scrollIntoView({ block: "nearest", behavior: RM.matches ? "auto" : "smooth" });
    if (focus) p.focus({ preventScroll: true });
  }

  /* ------------------------------------------------------------ asking: the bubble and the thinking state */
  function markClone() {
    var m = $("#agCol .ag-head .ag-amark");
    return m ? m.cloneNode(true) : document.createElement("span");
  }
  function pendingTurn(q, offline) {
    var art = document.createElement("article");
    art.className = "ag-turn ag-pending";
    var uq = document.createElement("div"); uq.className = "ag-uq";
    var p = document.createElement("p"); p.className = "fu-q"; p.textContent = q; uq.appendChild(p);
    var ai = document.createElement("div"); ai.className = "ag-ai";
    var av = document.createElement("span"); av.className = "ag-ai-av"; av.appendChild(markClone());
    var bd = document.createElement("div"); bd.className = "ag-ai-body";
    var th = document.createElement("div"); th.className = "ag-think"; th.setAttribute("role", "status");
    var dots = document.createElement("span"); dots.className = "ag-dots"; dots.setAttribute("aria-hidden", "true");
    dots.innerHTML = "<i></i><i></i><i></i>";
    var tx = document.createElement("span");
    tx.textContent = offline ? "The offline reader is answering." : "Transfer Agent is working on it.";
    var sm = document.createElement("small");
    sm.textContent = offline ? "One tool, no model call. A re-solve takes a few seconds." : "Usually under a minute, at most four. The card stays as it is.";
    tx.appendChild(sm);
    th.appendChild(dots); th.appendChild(tx); bd.appendChild(th);
    ai.appendChild(av); ai.appendChild(bd);
    art.appendChild(uq); art.appendChild(ai);
    return art;
  }
  function askForm(elt) { return elt && elt.closest ? elt.closest("#followup form.ag-form") : null; }
  document.addEventListener("htmx:beforeRequest", function (e) {
    var f = askForm(e.detail.elt);
    if (!f) {
      /* "Use" and Undo: the card changes, the chat stays; on a phone the sheet closes so the card shows. */
      var u = e.detail.elt && e.detail.elt.closest && e.detail.elt.closest("[data-ag-use], [data-ag-undo]");
      if (u) { state.preview = null; if (PHONE.matches && state.open) setOpen(false, { focus: false }); }
      return;
    }
    var inp = $("#fu-input", f), q = inp ? inp.value.trim() : "";
    if (!q) return;
    var sec = f.closest("#followup"), log = $("#fu-list", sec);
    if (!log) return;
    var empty = $(".ag-empty", log); if (empty) empty.remove();
    log.appendChild(pendingTurn(q, sec.getAttribute("data-offline") === "1"));
    log.scrollTop = log.scrollHeight;
    if (inp) inp.readOnly = true;
    $$(".ag-sugg button", sec).forEach(function (b) { b.disabled = true; });
  });
  function failed(e) {
    var f = askForm(e.detail.elt);
    if (!f) return;
    var sec = f.closest("#followup");
    $$(".ag-pending", sec).forEach(function (t) { t.remove(); });
    var inp = $("#fu-input", f); if (inp) { inp.readOnly = false; inp.focus({ preventScroll: true }); }
    $$(".ag-sugg button", sec).forEach(function (b) { b.disabled = false; });
  }
  document.addEventListener("htmx:responseError", failed);
  document.addEventListener("htmx:sendError", failed);
  document.addEventListener("htmx:timeout", failed);

  /* After a swap: adopt any incoming section, then, when a posted answer lands, preview its re-solve on the card
     and keep the newest turn in view. */
  document.addEventListener("htmx:afterSettle", function (e) {
    var tg = e.detail && e.detail.target, elt = e.detail && e.detail.elt;
    if (tg === document.body) { restore(); return; }
    var posted = !!askForm(elt) || (tg && tg.id === "followup" && e.detail.requestConfig && String(e.detail.requestConfig.verb).toLowerCase() === "post");
    adopt(!!(tg && tg.id === "result"));
    if (tg && tg.id === "result" && state.swapToast) { toast(state.swapToast); state.swapToast = null; }
    var sec = conv();
    if (!sec) return;
    var log = $("#fu-list", sec);
    if (log) log.scrollTop = log.scrollHeight;
    if (posted) {
      var last = $$(".fu-item", sec).pop();
      if (last && last.getAttribute("data-usable") === "1") preview(num(last.getAttribute("data-after-run")), false);
      var inp = $("#fu-input", sec);
      if (inp && state.open && !$("#fu-err", sec)) inp.focus({ preventScroll: true });
      else if ($("#fu-err", sec)) $("#fu-input", sec).focus({ preventScroll: true });
    }
  });
  document.addEventListener("htmx:historyRestore", function () { restore(); });
  /* The HTMX answer of POST /runs/{id}/queue names the draft; the badge moved out of band. */
  document.body.addEventListener("tda:queued", function (e) {
    var q = e.detail || {};
    if (q.text) toast(q.text);
    if (!q.run_id || !q.proposal_id) return;
    /* Every other "Send for approval" for that run (the bubble, the stored Undo template) now names the draft. */
    var sel = '[data-ag-send][hx-post="/runs/' + q.run_id + '/queue"]', pid = "P-" + String(q.proposal_id).padStart(4, "0");
    var roots = [document].concat($$("template.ag-tpl-undo, template.ag-tpl-ba").map(function (t) { return t.content; }));
    roots.forEach(function (r) {
      Array.prototype.forEach.call(r.querySelectorAll(sel), function (b) {
        if (b === e.target) return;  /* htmx swaps the server's answer into the clicked one */
        var p = document.createElement("p");
        p.className = "ag-sent";
        p.innerHTML = "<span>In Approvals as " + pid + '.</span> <a href="/queue">Review in Approvals</a>';
        b.replaceWith(p);
      });
    });
  });

  /* ------------------------------------------------------------ clicks and keys */
  document.addEventListener("click", function (e) {
    var t = e.target;
    if (!t.closest) return;
    var o = t.closest("[data-ag-open], #agPill");
    if (o) { e.preventDefault(); setOpen(true, { from: o }); return; }
    if (t.closest("#agClose")) { setOpen(false); return; }
    var chip = t.closest("#agBody .ag-sugg button[data-q]");
    if (chip && !chip.disabled) {
      var sec = chip.closest("#followup"), inp = $("#fu-input", sec), f = $("form.ag-form", sec);
      if (inp && f && !inp.readOnly) { inp.value = chip.getAttribute("data-q"); if (f.requestSubmit) f.requestSubmit(); else f.submit(); }
      return;
    }
    var pv = t.closest("[data-ag-preview]");
    if (pv) {
      var run = num(pv.getAttribute("data-ag-preview")), entry = $("#agEntry"), c = conv();
      if (entry && c && num(entry.getAttribute("data-card-run")) !== num(c.getAttribute("data-chat-run"))) {
        toast("Undo first: the card shows a changed pick. Before and after compares with the original.");
        return;
      }
      if (PHONE.matches && state.open) setOpen(false, { focus: false });
      preview(run, true);
      return;
    }
    if (t.closest("[data-ag-keep]")) {
      var nm = t.closest("[data-ag-keep]").textContent.replace(/^Keep\s+/, "");
      state.preview = null; decorate();
      toast("Kept " + nm + ". The card is unchanged.");
      return;
    }
    /* The clicked button is swapped out with #result, so its own htmx events never reach document: the toast
       waits in state.swapToast until #result settles. */
    var use = t.closest("[data-ag-use]");
    if (use) { state.swapToast = "The card now shows " + use.textContent.replace(/^Use\s+/, "") + ". Undo is at the top of the card."; return; }
    if (t.closest("[data-ag-undo]")) state.swapToast = "Back to the original pick.";
  });
  document.addEventListener("keydown", function (e) {
    var r = e.target && e.target.closest && e.target.closest("#agRsz");
    if (!r) return;
    var w = num(r.getAttribute("aria-valuenow")) || width(), b = bounds(), nw = null;
    if (e.key === "ArrowLeft") nw = w + STEP;
    else if (e.key === "ArrowRight") nw = w - STEP;
    else if (e.key === "Home") nw = b.min;
    else if (e.key === "End") nw = b.max;
    if (nw == null) return;
    e.preventDefault();
    store.set(KEY_W, String(applyW(nw)));
  });
  /* Esc: the shell closes the date picker, the menu and the club drawer first and only then asks the pages; the
     Ask page's own layers (chart tooltip, ringed player) come before this one. A help leaf or source mark still
     open takes this Esc too, so the column waits for the next one, and so does an open dialog (the player
     summary), which the browser closes on the same key. */
  function escape() {
    if (!state.open) return false;
    if ($("dialog[open]")) return false;
    if ($('.q[aria-expanded="true"], .cite-btn[aria-expanded="true"]')) return false;
    var d = $("#clubDrawer"); if (d && !d.hidden) return false;
    setOpen(false);
    return true;
  }
  if (TDA && TDA.on) TDA.on("escape", escape);
  else document.addEventListener("keydown", function (e) { if (e.key === "Escape") escape(); });

  /* ------------------------------------------------------------ window and breakpoints */
  var rzT = 0;
  window.addEventListener("resize", function () {
    var sh = shell(); if (!sh) return;
    sh.classList.add("ag-noanim"); sh.classList.remove("ag-anim");
    window.clearTimeout(rzT);
    rzT = window.setTimeout(function () { var s = shell(); if (s) s.classList.remove("ag-noanim"); }, 200);
    if (state.open) applyW();
  });
  function onBreakpoint() {
    var sh = shell(); if (!sh) return;
    if (state.open) { setPhoneModal(PHONE.matches); if (!PHONE.matches) { autoCollapse(); applyW(); } }
    syncPill();
  }
  if (PHONE.addEventListener) PHONE.addEventListener("change", onBreakpoint); else PHONE.addListener(onBreakpoint);

  /* Boot, and after a body swap (clock change) or a Back: the shell is new, so put the column back as it was. */
  function ensureNoneTpl() {
    var c = col();
    if (!c || $("#agNoneTpl", c)) return;
    var none = $(".ag-none", body());
    if (none) { var tpl = document.createElement("template"); tpl.id = "agNoneTpl"; tpl.content.appendChild(none.cloneNode(true)); c.appendChild(tpl); }
  }
  function restore() {
    var sh = shell(); if (!sh) return;
    ensureNoneTpl();
    var was = state.open;
    state.open = sh.classList.contains("ag-open");
    adopt(true);
    if (was && !state.open) setOpen(true, { anim: false, focus: false });
    else if (state.open) { applyW(); if (PHONE.matches) setPhoneModal(true); }
    syncPill();
  }
  function boot() {
    if (!shell()) return;
    ensureNoneTpl();
    applyW();
    adopt(true);
    syncPill();
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot); else boot();
})();
