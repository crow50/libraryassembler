/* What the layout does with a little script. Every page works without it: the menu is then always shown, times are
   in UTC, and a cover that is not there is the blank cover underneath. */
(function () {
  "use strict";
  document.documentElement.classList.add("js");

  /* Times arrive as <time datetime="2026-12-27T14:00:00Z" data-style="datetime">, with UTC text as the fallback. */
  var formats = {
    datetime: { dateStyle: "medium", timeStyle: "short" },
    date: { dateStyle: "medium" }
  };
  function localise(root) {
    var stamps = (root || document).querySelectorAll("time[datetime]");
    for (var i = 0; i < stamps.length; i++) {
      var stamp = stamps[i];
      var moment = new Date(stamp.getAttribute("datetime"));
      if (isNaN(moment.getTime())) { continue; }
      var style = formats[stamp.getAttribute("data-style")] || formats.datetime;
      if (!stamp.hasAttribute("title")) { stamp.setAttribute("title", stamp.textContent); }
      stamp.textContent = new Intl.DateTimeFormat(undefined, style).format(moment);
    }
  }

  /* A cover that fails to load leaves the blank one showing. Errors do not bubble, so listen while they descend. */
  document.addEventListener("error", function (event) {
    var picture = event.target;
    if (picture && picture.tagName === "IMG" && picture.parentNode && picture.parentNode.classList.contains("cover")) {
      picture.parentNode.classList.add("is-missing");
    }
  }, true);

  document.addEventListener("DOMContentLoaded", function () {
    localise(document);

    var button = document.querySelector(".menu-toggle");
    var menu = document.getElementById("site-menu");
    if (button && menu) {
      var set = function (open) {
        menu.classList.toggle("is-open", open);
        button.setAttribute("aria-expanded", open ? "true" : "false");
      };
      button.addEventListener("click", function () { set(!menu.classList.contains("is-open")); });
      document.addEventListener("keydown", function (event) {
        if (event.key === "Escape" && menu.classList.contains("is-open")) { set(false); button.focus(); }
      });
    }
  });

  /* A fragment htmx swaps in (the downloads on the Activity page) has times too. */
  document.addEventListener("htmx:afterSwap", function (event) { localise(event.target); });
}());
