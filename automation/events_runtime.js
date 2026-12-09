/*
 * Hides events whose "endsAt" time has passed, so past events disappear on their own,
 * even on days the bulletin bot does not run. On the kiosk screen it also reloads the page
 * when an event ends and every morning at 7:45 (after the bot runs), but only after
 * nobody has touched the screen for two minutes and only if the internet is working.
 */
(function () {
  var now = Date.now();
  var ended = function (e) {
    var t = e && e.endsAt ? Date.parse(e.endsAt) : NaN;
    return !isNaN(t) && t <= now;
  };
  if (Array.isArray(window.OLG_EVENTS)) {
    window.OLG_EVENTS = window.OLG_EVENTS.filter(function (e) { return !ended(e); });
  }

  var self = document.currentScript && document.currentScript.src;
  if (!self || !document.getElementById('view-detail')) return; // only the kiosk screen reloads itself

  var lastTouch = Date.now();
  ['pointerdown', 'touchstart', 'keydown', 'wheel'].forEach(function (type) {
    window.addEventListener(type, function () { lastTouch = Date.now(); }, { passive: true, capture: true });
  });

  var nextReload = (function () {
    var morning = new Date();
    morning.setHours(7, 45, 0, 0);
    if (morning.getTime() <= now) morning.setDate(morning.getDate() + 1);
    var soonest = morning.getTime();
    (window.OLG_EVENTS || []).forEach(function (e) {
      var t = e && e.endsAt ? Date.parse(e.endsAt) : NaN;
      if (!isNaN(t) && t > now && t < soonest) soonest = t;
    });
    return soonest + 5000;
  })();

  function tryReload() {
    if (Date.now() - lastTouch < 120000) return setTimeout(tryReload, 30000);
    fetch(self + (self.indexOf('?') < 0 ? '?' : '&') + 'check=' + Date.now(), { cache: 'no-store' })
      .then(function (r) { if (r.ok) location.reload(); else setTimeout(tryReload, 300000); })
      .catch(function () { setTimeout(tryReload, 300000); });
  }
  (function wait() {
    var left = nextReload - Date.now();
    if (left <= 0) return tryReload();
    setTimeout(wait, Math.min(left, 3600000));
  })();
})();
