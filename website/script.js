/* AI Vtuber Coding ASMR landing page — progressive enhancement only. */
(function () {
  "use strict";

  /* ---------- Mobile nav toggle ---------- */
  const toggle = document.querySelector(".nav-toggle");
  const links = document.getElementById("nav-links");

  function setNavOpen(open) {
    if (!toggle || !links) return;
    toggle.setAttribute("aria-expanded", String(open));
    links.classList.toggle("is-open", open);
  }

  if (toggle && links) {
    toggle.addEventListener("click", function () {
      setNavOpen(toggle.getAttribute("aria-expanded") !== "true");
    });

    links.addEventListener("click", function (event) {
      if (event.target instanceof Element && event.target.closest("a")) {
        setNavOpen(false);
      }
    });

    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape") setNavOpen(false);
    });
  }

  /* ---------- Hero status pill cycle ---------- */
  const statusEl = document.querySelector("[data-status-cycle]");
  const statuses = [
    "@Coder: WRITING SPEC.md",
    "@Coder: WRITING src/app.py",
    "@Reviewer: AUDITING src/app.py",
    "terminal: git push -u origin main",
    "@PM: #lounge coffee break",
    "@Coder: ARCHITECTING blueprint",
  ];

  if (statusEl && !window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
    let index = 0;
    window.setInterval(function () {
      index = (index + 1) % statuses.length;
      statusEl.textContent = statuses[index];
    }, 3400);
  }

  /* ---------- Copy buttons ---------- */
  function fallbackCopy(text) {
    const area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    let ok = false;
    try {
      ok = document.execCommand("copy");
    } catch (_err) {
      ok = false;
    }
    document.body.removeChild(area);
    return ok;
  }

  document.querySelectorAll(".copy-btn[data-copy]").forEach(function (button) {
    button.addEventListener("click", function () {
      const targetSelector = button.getAttribute("data-copy");
      const target = targetSelector ? document.querySelector(targetSelector) : null;
      if (!target) return;

      const text = target.textContent || "";
      const original = button.textContent;

      const done = function (ok) {
        button.textContent = ok ? "Copied!" : "Copy failed";
        button.classList.toggle("copied", ok);
        window.setTimeout(function () {
          button.textContent = original;
          button.classList.remove("copied");
        }, 1800);
      };

      if (navigator.clipboard && window.isSecureContext) {
        navigator.clipboard.writeText(text).then(
          function () { done(true); },
          function () { done(fallbackCopy(text)); }
        );
      } else {
        done(fallbackCopy(text));
      }
    });
  });

  /* ---------- Scroll reveal ---------- */
  const revealEls = Array.from(document.querySelectorAll("[data-reveal]"));

  if ("IntersectionObserver" in window && revealEls.length > 0) {
    const revealObserver = new IntersectionObserver(
      function (entries, observer) {
        entries.forEach(function (entry) {
          if (entry.isIntersecting) {
            const el = entry.target;
            const siblings = el.parentElement
              ? Array.from(el.parentElement.querySelectorAll(":scope > [data-reveal]"))
              : [];
            const order = Math.max(0, siblings.indexOf(el));
            el.style.transitionDelay = Math.min(order * 55, 330) + "ms";
            el.classList.add("visible");
            observer.unobserve(el);
          }
        });
      },
      { rootMargin: "0px 0px -8% 0px", threshold: 0.08 }
    );

    revealEls.forEach(function (el) { revealObserver.observe(el); });
  } else {
    revealEls.forEach(function (el) { el.classList.add("visible"); });
  }

  /* ---------- Active nav link highlighting ---------- */
  const navAnchors = Array.from(document.querySelectorAll('#nav-links a[href^="#"]'));
  const sections = navAnchors
    .map(function (a) { return document.querySelector(a.getAttribute("href")); })
    .filter(function (el) { return el instanceof HTMLElement; });

  if ("IntersectionObserver" in window && sections.length > 0) {
    const sectionObserver = new IntersectionObserver(
      function (entries) {
        entries.forEach(function (entry) {
          if (!entry.isIntersecting) return;
          const id = "#" + entry.target.id;
          navAnchors.forEach(function (a) {
            a.classList.toggle("active", a.getAttribute("href") === id);
          });
        });
      },
      { rootMargin: "-35% 0px -55% 0px" }
    );

    sections.forEach(function (section) { sectionObserver.observe(section); });
  }
})();
