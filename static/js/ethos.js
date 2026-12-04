/* ETHOS'27 · IIM Sambalpur — front-end behaviour.
   Plain JS, no libraries. Everything is progressive: the site works
   without this file, it just loses the motion and the filters. */
(function () {
  "use strict";

  var html = document.documentElement;
  html.classList.add("reveal");   // CSS hides [data-reveal] blocks only when this file runs
  var reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var $ = function (sel, root) { return (root || document).querySelector(sel); };
  var $$ = function (sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); };

  /* ---------------------------------------------------------- intro */
  function finishIntro() {
    try { sessionStorage.setItem("ethos-intro", "1"); } catch (e) {}
    if (html.classList.contains("intro")) {
      html.classList.add("intro-out");
      setTimeout(function () { html.classList.remove("intro", "intro-out"); }, 800);
    }
    html.classList.add("ready");
  }
  if (html.classList.contains("intro")) {
    // letters + line take ~1.4s; then the curtain lifts
    setTimeout(finishIntro, 1500);
  } else {
    requestAnimationFrame(function () { requestAnimationFrame(finishIntro); });
  }

  /* ---------------------------------------------------------- nav */
  var nav = $("[data-nav]");
  if (nav) {
    var toggle = $("[data-nav-toggle]", nav);
    var lastY = window.scrollY, ticking = false;
    var onScroll = function () {
      var y = window.scrollY;
      nav.classList.toggle("scrolled", y > 24);
      if (!nav.classList.contains("open")) nav.classList.toggle("hide", y > 400 && y > lastY + 4);
      if (y < lastY - 4 || y < 400) nav.classList.remove("hide");
      lastY = y;
      ticking = false;
    };
    window.addEventListener("scroll", function () {
      if (!ticking) { ticking = true; requestAnimationFrame(onScroll); }
    }, { passive: true });
    onScroll();

    var setOpen = function (open) {
      nav.classList.toggle("open", open);
      if (toggle) toggle.setAttribute("aria-expanded", open ? "true" : "false");
    };
    if (toggle) toggle.addEventListener("click", function () { setOpen(!nav.classList.contains("open")); });
    $$(".nav-links a", nav).forEach(function (a) { a.addEventListener("click", function () { setOpen(false); }); });
    document.addEventListener("keydown", function (e) { if (e.key === "Escape") setOpen(false); });
  }

  /* ---------------------------------------------------------- split headings into words */
  $$("[data-split]").forEach(function (el) {
    if (el.children.length) return;           // leave headings with markup alone
    var words = el.textContent.trim().split(/\s+/);
    el.setAttribute("aria-label", el.textContent.trim());
    el.innerHTML = words.map(function (w, i) {
      return '<span class="w" aria-hidden="true"><span style="--wi:' + i + '">' + w.replace(/[&<>]/g, function (c) {
        return { "&": "&amp;", "<": "&lt;", ">": "&gt;" }[c];
      }) + "</span></span>";
    }).join(" ");
  });

  /* ---------------------------------------------------------- scroll reveal + counters */
  function countUp(el) {
    var target = parseInt(el.getAttribute("data-count"), 10);
    if (!target || reduced) return;
    var start = null, dur = 1100;
    var step = function (t) {
      if (start === null) start = t;
      var p = Math.min(1, (t - start) / dur);
      el.textContent = Math.round(target * (1 - Math.pow(1 - p, 3)));
      if (p < 1) requestAnimationFrame(step);
    };
    el.textContent = "0";
    requestAnimationFrame(step);
  }

  var revealEls = $$("[data-reveal], [data-split]");
  if ("IntersectionObserver" in window && !reduced) {
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (en) {
        if (!en.isIntersecting) return;
        en.target.classList.add("in");
        $$("[data-count]", en.target).forEach(countUp);
        io.unobserve(en.target);
      });
    }, { rootMargin: "0px 0px -8% 0px", threshold: 0.08 });
    revealEls.forEach(function (el) { io.observe(el); });
  } else {
    revealEls.forEach(function (el) { el.classList.add("in"); });
  }

  /* ---------------------------------------------------------- pause hero loops when off screen */
  if ("IntersectionObserver" in window) {
    var pausers = $$("[data-hero], .marquee");
    var po = new IntersectionObserver(function (entries) {
      entries.forEach(function (en) { en.target.classList.toggle("paused", !en.isIntersecting); });
    });
    pausers.forEach(function (el) { po.observe(el); });
    document.addEventListener("visibilitychange", function () {
      pausers.forEach(function (el) { if (document.hidden) el.classList.add("paused"); });
      if (!document.hidden) pausers.forEach(function (el) { po.unobserve(el); po.observe(el); });
    });
  }

  /* ---------------------------------------------------------- parallax (transform only, rAF) */
  var para = $$("[data-parallax]");
  if (para.length && !reduced) {
    var pTick = false;
    var paint = function () {
      var vh = window.innerHeight;
      para.forEach(function (el) {
        var r = el.getBoundingClientRect();
        if (r.bottom < -200 || r.top > vh + 200) return;
        var speed = parseFloat(el.getAttribute("data-parallax")) || 0.1;
        var shift = (r.top + r.height / 2 - vh / 2) * -speed;
        el.style.translate = "0 " + shift.toFixed(1) + "px";
      });
      pTick = false;
    };
    window.addEventListener("scroll", function () {
      if (!pTick) { pTick = true; requestAnimationFrame(paint); }
    }, { passive: true });
    paint();
  }

  /* ---------------------------------------------------------- card spotlight follows the pointer */
  if (window.matchMedia("(hover: hover)").matches) {
    document.addEventListener("pointermove", function (e) {
      var card = e.target.closest && e.target.closest(".ev-card");
      if (!card) return;
      var r = card.getBoundingClientRect();
      card.style.setProperty("--mx", (e.clientX - r.left) + "px");
      card.style.setProperty("--my", (e.clientY - r.top) + "px");
    }, { passive: true });
  }

  /* ---------------------------------------------------------- countdown */
  var cd = $("[data-countdown]");
  if (cd) {
    var startAt = new Date(cd.getAttribute("data-countdown")).getTime();
    var endAt = new Date(cd.getAttribute("data-end")).getTime();
    var cells = {};
    $$("[data-cd]", cd).forEach(function (b) { cells[b.getAttribute("data-cd")] = b; });
    var pad = function (n) { return n < 10 ? "0" + n : String(n); };
    var tick = function () {
      var now = Date.now();
      if (now >= endAt) { cd.setAttribute("data-state", "done"); cd.hidden = true; return false; }
      if (now >= startAt) { cd.setAttribute("data-state", "live"); return true; }
      var s = Math.floor((startAt - now) / 1000);
      cells.d && (cells.d.textContent = pad(Math.floor(s / 86400)));
      cells.h && (cells.h.textContent = pad(Math.floor(s % 86400 / 3600)));
      cells.m && (cells.m.textContent = pad(Math.floor(s % 3600 / 60)));
      cells.s && (cells.s.textContent = pad(s % 60));
      return true;
    };
    if (!isNaN(startAt) && tick()) {
      var timer = setInterval(function () { if (!tick()) clearInterval(timer); }, 1000);
    }
  }

  /* ---------------------------------------------------------- day tabs */
  $$("[data-tabs]").forEach(function (list) {
    var tabs = $$("[data-tab]", list);
    var show = function (tab, focus) {
      tabs.forEach(function (t) {
        var on = t === tab;
        t.classList.toggle("on", on);
        t.setAttribute("aria-selected", on ? "true" : "false");
        t.tabIndex = on ? 0 : -1;
        var panel = document.querySelector('[data-panel="' + t.getAttribute("data-tab") + '"]');
        if (panel) panel.hidden = !on;
      });
      if (focus) tab.focus();
    };
    tabs.forEach(function (t, i) {
      t.tabIndex = t.classList.contains("on") ? 0 : -1;
      t.addEventListener("click", function () { show(t); });
      t.addEventListener("keydown", function (e) {
        var d = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
        if (d) { e.preventDefault(); show(tabs[(i + d + tabs.length) % tabs.length], true); }
      });
    });
  });

  /* ---------------------------------------------------------- featured rail: buttons + drag */
  var rail = $("[data-rail]");
  if (rail) {
    var by = function (dir) {
      var card = rail.querySelector(".ev-card");
      var w = card ? card.getBoundingClientRect().width + 20 : 300;
      rail.scrollBy({ left: dir * w * 2, behavior: reduced ? "auto" : "smooth" });
    };
    var prev = $("[data-rail-prev]"), next = $("[data-rail-next]");
    if (prev) prev.addEventListener("click", function () { by(-1); });
    if (next) next.addEventListener("click", function () { by(1); });

    var down = false, moved = false, sx = 0, sl = 0;
    rail.addEventListener("pointerdown", function (e) {
      if (e.pointerType !== "mouse") return;
      down = true; moved = false; sx = e.clientX; sl = rail.scrollLeft;
    });
    window.addEventListener("pointermove", function (e) {
      if (!down) return;
      var dx = e.clientX - sx;
      if (!moved && Math.abs(dx) > 6) { moved = true; rail.classList.add("dragging"); }
      if (moved) rail.scrollLeft = sl - dx;
    });
    window.addEventListener("pointerup", function () {
      if (!down) return;
      down = false;
      setTimeout(function () { rail.classList.remove("dragging"); }, 0);
    });
    rail.addEventListener("click", function (e) { if (moved) { e.preventDefault(); moved = false; } }, true);
    rail.addEventListener("dragstart", function (e) { e.preventDefault(); });
  }

  /* ---------------------------------------------------------- events page filters */
  var grid = $("[data-filter-grid]");
  if (grid) {
    var chips = $$("[data-filter]");
    var search = $("[data-filter-search]");
    var empty = $("[data-filter-empty]");
    var cards = $$(".ev-card", grid);
    var current = "all";
    var apply = function () {
      var q = search ? search.value.trim().toLowerCase() : "";
      var shown = 0;
      cards.forEach(function (c) {
        var ok = (current === "all" || c.getAttribute("data-cat") === current) &&
                 (!q || (c.getAttribute("data-search") || "").indexOf(q) !== -1);
        c.classList.toggle("filtered-out", !ok);
        if (ok) { shown++; c.classList.add("in"); }
      });
      if (empty) empty.hidden = shown !== 0;
    };
    chips.forEach(function (chip) {
      chip.addEventListener("click", function () {
        current = chip.getAttribute("data-filter");
        chips.forEach(function (c) {
          var on = c === chip;
          c.classList.toggle("on", on);
          c.setAttribute("aria-pressed", on ? "true" : "false");
        });
        apply();
      });
    });
    if (search) search.addEventListener("input", apply);
    // allow /events#business style deep links
    var hash = location.hash.replace("#", "");
    var match = chips.filter(function (c) { return c.getAttribute("data-filter") === hash; })[0];
    if (match) match.click();
  }

  /* ---------------------------------------------------------- confirm before destructive forms */
  document.addEventListener("submit", function (e) {
    var form = e.target;
    var msg = form.getAttribute && form.getAttribute("data-confirm");
    if (msg && !window.confirm(msg)) e.preventDefault();
  });

  /* ---------------------------------------------------------- toasts: remove from DOM once faded */
  $$(".toast").forEach(function (t) {
    t.addEventListener("click", function () { t.remove(); });
    setTimeout(function () { t.remove(); }, 8000);
  });
})();
