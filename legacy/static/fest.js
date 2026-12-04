/*
  Club Fest - small front-end touches.
  1. Sections fade in gently as they scroll into view
  2. The mobile menu closes after you tap a link
  Everything here is optional: if this file fails, the app still works.
*/
(function () {
  var reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  function setupReveal() {
    if (reduceMotion || !("IntersectionObserver" in window)) return;
    var targets = document.querySelectorAll(
      ".page-head, .section-head, .panel, .table-wrap, .stats, .ev, .step, .faq details, .closing-inner"
    );
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        if (!entry.isIntersecting) return;
        entry.target.classList.add("in");
        io.unobserve(entry.target);
      });
    }, { threshold: 0.1, rootMargin: "0px 0px -40px 0px" });

    targets.forEach(function (el) {
      // things already on screen when the page opens are shown straight away
      if (el.getBoundingClientRect().top < window.innerHeight) return;
      el.classList.add("rv");
      io.observe(el);
    });
  }

  function setupMenu() {
    var toggle = document.getElementById("nav-toggle");
    if (!toggle) return;
    document.querySelectorAll(".nav a").forEach(function (a) {
      a.addEventListener("click", function () { toggle.checked = false; });
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    setupReveal();
    setupMenu();
  });
})();
