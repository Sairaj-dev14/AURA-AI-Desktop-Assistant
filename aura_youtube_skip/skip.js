// AURA YouTube Skip: clicks the Skip button YouTube shows (never hides or speeds up anything).
(function () {
  "use strict";
  var SELECTORS = [
    ".ytp-skip-ad-button",
    ".ytp-ad-skip-button",
    ".ytp-ad-skip-button-modern",
    ".ytp-ad-skip-button-container button",
    "button.ytp-ad-skip-button-modern",
    ".ytp-skip-ad button"
  ];
  var last = 0;

  function visible(el) {
    if (!el) return false;
    var r = el.getBoundingClientRect();
    var cs = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && cs.visibility !== "hidden" && cs.display !== "none";
  }

  function trySkip() {
    for (var i = 0; i < SELECTORS.length; i++) {
      var list = document.querySelectorAll(SELECTORS[i]);
      for (var j = 0; j < list.length; j++) {
        var b = list[j];
        if (visible(b) && !b.disabled && Date.now() - last > 400) {
          last = Date.now();
          b.click();
          return true;
        }
      }
    }
    return false;
  }

  var timer = null;
  function schedule() {
    if (timer) return;
    timer = setTimeout(function () { timer = null; trySkip(); }, 120);
  }

  new MutationObserver(schedule).observe(document.documentElement, { childList: true, subtree: true, attributes: true, attributeFilter: ["class", "style"] });
  setInterval(trySkip, 700);      // safety net if the page changes without a DOM event
})();
