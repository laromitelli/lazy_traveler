// "Show more" (U2): every trip of the search is in the page; cards past the first page are hidden and the
// button reveals the next page at once. Without JavaScript the button is a link to the same search with a
// bigger page. Streamed updates replace the whole list, so the number revealed is kept and re-applied.
(function () {
  var box = document.getElementById('results');
  if (!box) return;
  var shown = 0;  // cards the user has revealed so far; 0 = only the first page

  function apply() {
    var cards = box.querySelectorAll('.trip'), btn = box.querySelector('.show-more');
    if (!btn) return;
    var step = parseInt(btn.dataset.step, 10) || 40;
    if (shown < step) shown = step;
    cards.forEach(function (c, i) { c.hidden = i >= shown; });
    var left = cards.length - shown;
    if (left <= 0) { btn.remove(); return; }
    btn.innerHTML = 'Show ' + Math.min(step, left) + ' more <small>(' + left + ' not shown)</small>';
  }

  box.addEventListener('click', function (e) {
    var btn = e.target.closest('.show-more');
    if (!btn) return;
    e.preventDefault();
    shown += parseInt(btn.dataset.step, 10) || 40;
    apply();
  });
  new MutationObserver(apply).observe(box, { childList: true });  // after each streamed update
  apply();
})();
