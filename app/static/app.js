(function () {
  "use strict";

  function qs(selector, root) {
    return (root || document).querySelector(selector);
  }

  function qsa(selector, root) {
    return Array.prototype.slice.call((root || document).querySelectorAll(selector));
  }

  /* Mobile navigation */
  var navToggle = qs("[data-nav-toggle]");
  var nav = qs("#main-nav");
  if (navToggle && nav) {
    navToggle.addEventListener("click", function () {
      var open = nav.classList.toggle("open");
      navToggle.setAttribute("aria-expanded", open ? "true" : "false");
    });
  }

  /* Order creation form: preliminary totals */
  var orderForm = qs("[data-order-form]");
  if (orderForm) {
    var formatMoney = function (value) {
      return value.toLocaleString("ru-RU", {
        minimumFractionDigits: 2,
        maximumFractionDigits: 2
      }) + " ₽";
    };
    var recalc = function () {
      var total = 0;
      var norm = 0;
      qsa("[data-work-row]", orderForm).forEach(function (row) {
        var checkbox = qs('input[type="checkbox"][name="works"]', row);
        var price = parseFloat(row.getAttribute("data-price")) || 0;
        var normTime = parseInt(row.getAttribute("data-norm"), 10) || 0;
        var countInput = qs(".count-input", row);
        var count = countInput ? parseInt(countInput.value, 10) : 1;
        if (!count || count < 1) count = 1;
        if (countInput && !countInput.disabled) {
          countInput.disabled = !checkbox || !checkbox.checked;
        }
        if (checkbox && checkbox.checked) {
          total += price * count;
          norm += normTime * count;
        }
      });
      var totalEl = qs("[data-prelim-total]", orderForm);
      var timeEl = qs("[data-prelim-time]", orderForm);
      if (totalEl) totalEl.textContent = formatMoney(total);
      if (timeEl) timeEl.textContent = norm + " мин";
    };
    orderForm.addEventListener("change", function (event) {
      if (event.target && event.target.name === "works") recalc();
    });
    orderForm.addEventListener("input", function (event) {
      if (event.target && event.target.classList.contains("count-input")) recalc();
    });
    recalc();
  }

  /* Parts search on the master order page */
  qsa("[data-parts-filter]").forEach(function (input) {
    var scope = input.closest("form") || document;
    var rows = qsa("[data-part-row]", scope);
    var emptyRow = qs("[data-parts-empty]", scope);
    var applyFilter = function () {
      var query = (input.value || "").trim().toLowerCase();
      var shown = 0;
      rows.forEach(function (row) {
        var haystack = (row.getAttribute("data-part-search") || row.textContent || "").toLowerCase();
        var matches = !query || haystack.indexOf(query) !== -1;
        row.hidden = !matches;
        if (matches) shown += 1;
      });
      if (emptyRow) emptyRow.hidden = shown !== 0;
    };
    input.addEventListener("input", applyFilter);
    applyFilter();
  });
})();
