/*
 * Hides Cloudinary flyers after their last day, so nobody has to delete them by hand.
 *
 * Give a flyer its last day in ONE of these ways (in the Cloudinary Media Library):
 *   1. Put the date in its name (public ID), after its order number:  8_2026-12-20
 *   2. Or, on its Metadata tab, add a contextual field  show_until = 2026-12-20
 *      (any field whose name contains "until", "expire" or "end" works, as does a
 *      structured metadata date field with such a name).
 * The flyer shows through the end of that day (Central time) and then disappears.
 * Flyers with no date stay up until they are deleted, as before.
 *
 * Used by slideshow.html: it must be loaded before the slideshow's own script.
 */
(function () {
  var realFetch = window.fetch.bind(window);

  function todayCentral() {
    var now = typeof syncedNow === 'function' ? syncedNow() : Date.now();
    // "en-CA" formats dates as YYYY-MM-DD
    return new Date(now).toLocaleDateString('en-CA', { timeZone: 'America/Chicago' });
  }

  function toDay(value) {
    if (value === null || value === undefined) return null;
    var s = String(value);
    var m = s.match(/(20\d\d)[-_.\/]?(0[1-9]|1[0-2])[-_.\/]?(0[1-9]|[12]\d|3[01])/);
    if (m) return m[1] + '-' + m[2] + '-' + m[3];
    m = s.match(/\b(0?[1-9]|1[0-2])[-_.\/](0?[1-9]|[12]\d|3[01])[-_.\/](20\d\d)\b/); // 12-20-2026
    if (m) return m[3] + '-' + ('0' + m[1]).slice(-2) + '-' + ('0' + m[2]).slice(-2);
    return null;
  }

  function lastDay(resource) {
    var fields = [];
    var custom = resource.context && (resource.context.custom || resource.context);
    if (custom && typeof custom === 'object') fields.push(custom);
    if (resource.metadata && typeof resource.metadata === 'object') fields.push(resource.metadata);
    for (var i = 0; i < fields.length; i++) {
      for (var key in fields[i]) {
        if (/until|expire|end|last.?day/i.test(key)) {
          var d = toDay(fields[i][key]);
          if (d) return d;
        }
      }
    }
    return toDay(resource.public_id);
  }

  window.fetch = function (input, init) {
    var url = typeof input === 'string' ? input : (input && input.url) || '';
    var call = realFetch(input, init);
    if (!/res\.cloudinary\.com\/[^/]+\/image\/list\/[^?]+\.json/.test(url)) return call;
    return call.then(function (response) {
      if (!response.ok) return response;
      return response.clone().json().then(function (data) {
        if (!data || !Array.isArray(data.resources)) return response;
        var today = todayCentral();
        data.resources = data.resources.filter(function (r) {
          var day = lastDay(r);
          return !day || day >= today;
        });
        return new Response(JSON.stringify(data), {
          status: 200,
          headers: { 'Content-Type': 'application/json' }
        });
      }).catch(function () { return response; });
    });
  };
})();
