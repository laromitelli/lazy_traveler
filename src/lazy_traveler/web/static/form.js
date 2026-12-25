// Dates (U1): picking a departure moves the return to the same day, unless the return is already later.
// The return can't be set before the departure.
(function () {
  var out = document.getElementById('out'), back = document.getElementById('back');
  if (!out || !back) return;
  function sync() {
    if (!out.value) return;
    back.min = out.value;
    if (!back.value || back.value < out.value) back.value = out.value;  // ISO dates compare as text
  }
  out.addEventListener('change', sync);
  if (out.value) back.min = out.value;
})();
