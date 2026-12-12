// The page's side of the JARVIS iPhone app (NativeBridge.swift is the phone's side).
// Injected before the page's own scripts. It adds window.JarvisNative, and gives the
// page working location and wake-lock APIs, which iOS turns off on plain http pages.
(function () {
  if (window.JarvisNative || !window.webkit || !window.webkit.messageHandlers || !window.webkit.messageHandlers.jarvis) return;
  var post = function (message) { window.webkit.messageHandlers.jarvis.postMessage(message); };
  var next = 1;
  var waiting = {};
  var levels = {};
  var watches = {};

  window.__jarvisNative = {
    reply: function (id, ok, value) {
      var w = waiting[id];
      if (!w) return;
      delete waiting[id];
      delete levels[id];
      if (ok) w.resolve(value); else w.reject(new Error(String(value || 'The app could not do that.')));
    },
    level: function (id, value) { var f = levels[id]; if (f) f(value); },
    location: function (watch, position) { var w = watches[watch]; if (w && w.ok) w.ok(position); },
    locationError: function (watch, message) {
      var w = watches[watch];
      if (w && w.fail) w.fail({ code: 2, message: String(message), PERMISSION_DENIED: 1, POSITION_UNAVAILABLE: 2, TIMEOUT: 3 });
    },
  };

  function call(cmd, args) {
    var id = next++;
    return new Promise(function (resolve, reject) {
      waiting[id] = { resolve: resolve, reject: reject };
      post({ id: id, cmd: cmd, args: args || {} });
    });
  }

  window.JarvisNative = {
    platform: 'ios',
    version: 2,
    call: call,
    /** One thing said: {base64, mime} when something was said, null when not. onLevel gets 0..1. */
    listenOnce: function (options, onLevel) {
      var id = next++;
      if (onLevel) levels[id] = onLevel;
      return new Promise(function (resolve, reject) {
        waiting[id] = { resolve: resolve, reject: reject };
        post({ id: id, cmd: 'listen', args: options || {} });
      });
    },
    stopListening: function () { post({ id: 0, cmd: 'stopListening', args: {} }); },
    /** Stop, and keep what was said so far. */
    finishListening: function () { post({ id: 0, cmd: 'finishListening', args: {} }); },
    keepAwake: function (on) { return call('keepAwake', { on: !!on }); },
    notify: function (title, body) { return call('notify', { title: title, body: body || '' }); },
    haptic: function () { return call('haptic'); },
    menu: function () { return call('menu'); },
    info: function () { return call('info'); },
  };

  // navigator.geolocation, answered by the phone's own GPS.
  var geolocation = {
    getCurrentPosition: function (ok, fail) {
      call('location.get').then(ok, function (error) {
        if (fail) fail({ code: 1, message: error.message, PERMISSION_DENIED: 1, POSITION_UNAVAILABLE: 2, TIMEOUT: 3 });
      });
    },
    watchPosition: function (ok, fail) {
      var watch = next++;
      watches[watch] = { ok: ok, fail: fail };
      waiting[watch] = {
        resolve: function () {},
        reject: function (error) {
          delete watches[watch];
          if (fail) fail({ code: 1, message: error.message, PERMISSION_DENIED: 1, POSITION_UNAVAILABLE: 2, TIMEOUT: 3 });
        },
      };
      post({ id: watch, cmd: 'location.watch', args: {} });
      return watch;
    },
    clearWatch: function (watch) {
      delete watches[watch];
      post({ id: 0, cmd: 'location.clear', args: { watch: watch } });
    },
  };
  try { Object.defineProperty(navigator, 'geolocation', { value: geolocation, configurable: true }); } catch (e) { /* keep the original */ }

  // navigator.wakeLock: the screen stays on while directions are showing.
  var wakeLock = {
    request: function () {
      return call('keepAwake', { on: true }).then(function () {
        var lock = {
          released: false, type: 'screen', onrelease: null,
          release: function () {
            if (lock.released) return Promise.resolve();
            lock.released = true;
            return call('keepAwake', { on: false }).then(function () { if (lock.onrelease) lock.onrelease(); });
          },
          addEventListener: function () {}, removeEventListener: function () {},
        };
        return lock;
      });
    },
  };
  try { Object.defineProperty(navigator, 'wakeLock', { value: wakeLock, configurable: true }); } catch (e) { /* none */ }
})();
