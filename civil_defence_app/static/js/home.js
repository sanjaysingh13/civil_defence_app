/**
 * Homepage tagline rotator (English → Bengali → Hindi → …).
 *
 * How it works (high level):
 * 1. Find the wrapper marked with [data-home-tagline-rotator] in home.html.
 * 2. Collect every .home-hero__tagline child inside that wrapper.
 * 3. Every N milliseconds (default 10000 = 10 seconds), hide the current line
 *    and show the next one by toggling the .is-active CSS class.
 * 4. CSS (home.css) fades the newly active line in with opacity.
 *
 * Accessibility notes:
 * - Inactive lines get the HTML "hidden" attribute so assistive tech ignores them.
 * - Users who prefer reduced motion keep a single language (no auto-cycle).
 */
(function () {
  // "use strict" turns on stricter JavaScript rules (e.g. undeclared variables throw).
  "use strict";

  /**
   * Start the rotator for one wrapper element on the page.
   * @param {HTMLElement} rotator - The [data-home-tagline-rotator] container.
   */
  function startTaglineRotator(rotator) {
    // querySelectorAll returns a static NodeList of every tagline element.
    // Spread into an Array so we can use .findIndex and other array helpers.
    const taglines = Array.from(
      rotator.querySelectorAll(".home-hero__tagline"),
    );

    // Need at least two lines to rotate; otherwise leave the page alone.
    if (taglines.length < 2) {
      return;
    }

    // data-interval-ms on the HTML element lets designers change timing without
    // editing this file. parseInt falls back to 10000 if the attribute is missing
    // or not a number. Number.isFinite guards against NaN / Infinity.
    const rawInterval = parseInt(rotator.getAttribute("data-interval-ms"), 10);
    const intervalMs =
      Number.isFinite(rawInterval) && rawInterval > 0 ? rawInterval : 10000;

    // Track which tagline is currently visible (0-based index into taglines).
    let activeIndex = taglines.findIndex((el) =>
      el.classList.contains("is-active"),
    );
    if (activeIndex < 0) {
      activeIndex = 0;
    }

    /**
     * Make exactly one tagline visible.
     * @param {number} nextIndex - Index of the line that should become active.
     */
    function showTagline(nextIndex) {
      taglines.forEach((el, index) => {
        const isActive = index === nextIndex;
        // classList.toggle(name, force) adds the class when force is true,
        // removes it when force is false — cleaner than if/else add/remove.
        el.classList.toggle("is-active", isActive);
        // The boolean "hidden" attribute mirrors CSS visibility for a11y and
        // matches the initial markup in home.html.
        el.hidden = !isActive;
      });
      activeIndex = nextIndex;
    }

    // Ensure the initial state matches the first .is-active (or index 0).
    showTagline(activeIndex);

    // window.matchMedia reads the user's OS/browser "reduce motion" preference.
    // If they asked for less animation, keep English (or whichever is first) only.
    const prefersReducedMotion = window.matchMedia(
      "(prefers-reduced-motion: reduce)",
    );
    if (prefersReducedMotion.matches) {
      return;
    }

    // setInterval runs the callback forever every intervalMs milliseconds.
    // The modulo (%) wraps back to 0 after the last language.
    window.setInterval(() => {
      const nextIndex = (activeIndex + 1) % taglines.length;
      showTagline(nextIndex);
    }, intervalMs);
  }

  /**
   * DOMContentLoaded fires when HTML is parsed (defer scripts wait for this).
   * If this file somehow runs after that event, document.readyState will already
   * be "interactive" or "complete", so we start immediately instead of waiting.
   */
  function onReady(callback) {
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", callback);
    } else {
      callback();
    }
  }

  onReady(() => {
    // Support multiple rotators if the template is reused; usually there is one.
    document
      .querySelectorAll("[data-home-tagline-rotator]")
      .forEach(startTaglineRotator);
  });
})();
