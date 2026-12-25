// Results stream (U5, D6): each event carries the whole results block as HTML, which replaces the old one.
(function () {
  var box = document.getElementById('results');
  if (!box || !box.dataset.stream || !window.EventSource) return;
  var done = false;
  var es = new EventSource(box.dataset.stream);
  es.addEventListener('results', function (e) { box.innerHTML = e.data; });
  es.addEventListener('done', function (e) { done = true; box.innerHTML = e.data; es.close(); });
  es.onerror = function () {
    es.close();  // no automatic reconnect: that would start the search again
    if (!done) window.location.href = box.dataset.wait;
  };
})();
