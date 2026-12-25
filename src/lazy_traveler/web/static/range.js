// Hour range bars: keep the handles from crossing, update the fill and the label.
// The two inputs stay plain form fields, so the form still sends out_from=8&out_to=14.
document.querySelectorAll('[data-range]').forEach(function (box) {
  var name = box.dataset.range, inputs = box.querySelectorAll('input'), lo = inputs[0], hi = inputs[1];
  var out = document.getElementById(name + '-value');
  var fmt = function (h) { return (h < 10 ? '0' : '') + h + ':00'; };
  function update(e) {
    var a = +lo.value, b = +hi.value;
    if (a >= b) {                       // at least one hour wide
      if (e && e.target === lo) { a = Math.min(a, 23); lo.value = a; b = a + 1; hi.value = b; }
      else { b = Math.max(b, 1); hi.value = b; a = b - 1; lo.value = a; }
    }
    box.style.setProperty('--a', a); box.style.setProperty('--b', b);
    lo.setAttribute('aria-valuetext', fmt(a)); hi.setAttribute('aria-valuetext', fmt(b));
    out.textContent = (a === 0 && b === 24) ? 'any time' : fmt(a) + ' – ' + fmt(b);
    // the lower handle on top when both sit at the right end, so it can still be dragged
    lo.style.zIndex = a > 20 ? 2 : 1;
  }
  lo.addEventListener('input', update); hi.addEventListener('input', update); update();
});
