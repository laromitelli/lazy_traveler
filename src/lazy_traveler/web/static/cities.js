// City autocomplete (U4) for "From" and the optional "To": asks /cities?field=..&q= 150 ms after the last key
// and shows the list under the field.
(function () {
  function setup(field) {
    var input = document.getElementById(field), list = document.getElementById(field + '-list');
    if (!input || !list) return;
    var timer, asked = '';
    function items() { return list.querySelectorAll('li'); }
    function close() { list.hidden = true; list.innerHTML = ''; input.setAttribute('aria-expanded', 'false'); }
    function select(i) {
      var li = items();
      li.forEach(function (x, j) { x.classList.toggle('sel', j === i); x.setAttribute('aria-selected', j === i); });
      if (li[i]) input.setAttribute('aria-activedescendant', li[i].id);
    }
    function current() { var li = items(); for (var i = 0; i < li.length; i++) if (li[i].classList.contains('sel')) return i; return -1; }
    function choose(li) { input.value = li.dataset.value; close(); }
    input.addEventListener('input', function () {
      clearTimeout(timer);
      var q = input.value.trim();
      if (!q) { close(); return; }
      timer = setTimeout(function () {
        asked = q;
        fetch('/cities?field=' + field + '&q=' + encodeURIComponent(q)).then(function (r) { return r.text(); }).then(function (html) {
          if (asked !== input.value.trim()) return;      // an older answer
          list.innerHTML = html;
          list.hidden = !items().length;
          input.setAttribute('aria-expanded', String(!list.hidden));
        });
      }, 150);
    });
    input.addEventListener('keydown', function (e) {
      var n = items().length, i = current();
      if (list.hidden || !n) return;
      if (e.key === 'ArrowDown') { select((i + 1) % n); e.preventDefault(); }
      else if (e.key === 'ArrowUp') { select((i - 1 + n) % n); e.preventDefault(); }
      else if (e.key === 'Enter' && i >= 0) { choose(items()[i]); e.preventDefault(); }
      else if (e.key === 'Escape') close();
    });
    list.addEventListener('mousedown', function (e) {
      var li = e.target.closest('li'); if (li) { choose(li); e.preventDefault(); }
    });
    input.addEventListener('blur', function () { setTimeout(close, 100); });
  }
  setup('from');
  setup('to');

  // "Everywhere" (the default) hides the To field; unticked, it shows it. A hidden field is disabled so it
  // isn't sent. A fixed destination makes the minimum distance meaningless, so that field is turned off then.
  var box = document.getElementById('everywhere'), wrap = document.getElementById('to-field'),
      to = document.getElementById('to'), km = document.getElementById('min_km');
  if (!box || !wrap || !to) return;
  function sync(focus) {
    wrap.hidden = box.checked;
    to.disabled = box.checked;
    if (km) km.disabled = !box.checked;
    if (focus && !box.checked) to.focus();
  }
  box.addEventListener('change', function () { sync(true); });
  sync(false);
})();
