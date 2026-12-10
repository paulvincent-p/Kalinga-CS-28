/* Dashboard: keep the claim figures current by reading the REST API.
   The page is already filled in by the server, so if the API is unreachable the
   numbers simply stay as they are. Same elements, same look. */
(function () {
  "use strict";

  var section = document.getElementById("h-claims");
  if (!section || !window.fetch) { return; }

  function peso(centavos) {
    return "\u20b1" + (centavos / 100).toLocaleString("en-PH", {
      minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }

  function setText(name, value) {
    document.querySelectorAll('[data-api="' + name + '"]').forEach(function (el) {
      el.textContent = value;
    });
  }

  function apply(totals) {
    setText("rate", String(totals.rate));
    setText("schedules", String(totals.schedules));
    setText("schedule-word", totals.schedules === 1 ? "schedule" : "schedules");
    setText("claimed_count", String(totals.claimed_count));
    setText("claimed_centavos", peso(totals.claimed_centavos));
    setText("carried_count", String(totals.carried_count));
    setText("carried_centavos", peso(totals.carried_centavos));
    setText("unclaimed_count", String(totals.unclaimed_count));
    setText("outstanding_centavos", peso(totals.outstanding_centavos));
    var meter = section.parentNode.querySelector(".claim-overview .meter");
    if (meter) {
      meter.setAttribute("aria-label", totals.rate + " percent of expected pensions settled");
      var fill = meter.querySelector(".meter-fill");
      if (fill) { fill.style.width = totals.rate + "%"; }
    }
  }

  function refresh() {
    fetch("/api/reports/summary", {
      credentials: "same-origin", headers: { Accept: "application/json" }
    }).then(function (response) {
      if (!response.ok) { throw new Error("HTTP " + response.status); }
      return response.json();
    }).then(function (data) {
      if (data && data.totals) { apply(data.totals); }
    }).catch(function () { /* keep the figures already on the page */ });
  }

  refresh();
  window.addEventListener("focus", refresh);                    // back on the tab
  window.setInterval(function () {
    if (!document.hidden) { refresh(); }
  }, 30000);
})();
