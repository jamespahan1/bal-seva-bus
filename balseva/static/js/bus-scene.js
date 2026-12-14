/* Login scene (item 25): the school bus drives its round.
   Everything moves with transform and opacity only (composited, no layout or paint per frame), from one
   requestAnimationFrame loop. Distances are in scene units (the scene is 400 units tall), so a resize changes nothing
   but the unit size. Still picture (the bus waiting at the stop) with reduced motion; paused when the tab is hidden
   or the scene is off screen. Tap or click: a short honk mark and a brief burst of speed. Decorative: aria-hidden. */
(function () {
  "use strict";
  var root = document.querySelector("[data-bus-scene]");
  if (!root || !window.requestAnimationFrame) return;
  var box = root.querySelector(".sc-box");
  var bus = root.querySelector(".sc-bus");
  var body = root.querySelector(".sc-body");
  var wheels = root.querySelectorAll(".sc-wheel");
  var stop = root.querySelector(".sc-stop");
  var kid = root.querySelector(".sc-kid");
  var honk = root.querySelector(".sc-honk");
  var layers = [].map.call(root.querySelectorAll("[data-depth]"), function (el) {
    // shift: how far the layer leans (px) with the pointer or the phone's tilt; the road, bus and stop lean together.
    var depth = parseFloat(el.getAttribute("data-depth"));
    return { el: el, depth: depth, drift: parseFloat(el.getAttribute("data-drift") || "0"), shift: 3 + 11 * depth, px: 1 };
  });
  var reduce = window.matchMedia("(prefers-reduced-motion: reduce)");

  var TILE = 1200, CRUISE = 92, ACCEL = 34, WHEEL_R = 18.9;   // units, units/s, units/s^2, wheel radius in units
  var u = 1;                 // px per unit
  var dist = 0, v = 0, cloud = 0, wheelDeg = 0;
  var mode = "dwell", modeT = 0, stopAt = 0, brakeA = 0, boostUntil = 0;
  var kidOut = 0;            // 0 at the stop .. 1 inside the bus
  var prevAt = null, restX = 0;   // the stop just left (still scrolling away), and the stop's resting x in units
  var px = 0, py = 0, tx = 0, ty = 0;   // pointer lean, smoothed
  var running = false, visible = true, last = 0, raf = 0, clock = 0;

  function measure() {
    u = box.getBoundingClientRect().height / 400 || 1;
    restX = stop.offsetLeft / u;
    // px per tile unit for each layer (the clouds sit in the sky at their own scale)
    for (var i = 0; i < layers.length; i++) layers[i].px = layers[i].el.getBoundingClientRect().width / (3 * TILE) || u;
  }
  function nextStop() { stopAt = dist + 1500 + Math.random() * 900; }   // 15 to 25 seconds of road between stops

  // Write a style only when it changes: most frames the stop and the child do not move.
  function put(el, prop, val) { if (el["_" + prop] !== val) { el["_" + prop] = val; el.style[prop] = val; } }

  function place() {
    var lean = -px, leanY = -py;
    for (var i = 0; i < layers.length; i++) {
      var L = layers[i], off = (L.drift ? cloud * L.drift + dist * L.depth : dist * L.depth) % TILE;
      put(L.el, "transform", "translate3d(" + (-off * L.px + lean * L.shift).toFixed(2) + "px," + (leanY * L.shift * 0.4).toFixed(2) + "px,0)");
    }
    var near = lean * 14, nearY = leanY * 14 * 0.4;
    // The stop's resting place (CSS) is where it stands when the bus has halted at stopAt.
    // One stop element: the stop just left while it is still on screen (its child already aboard), else the next.
    var gap = stopAt - dist, out = mode === "dwell" ? kidOut : 0;
    if (prevAt !== null && prevAt - dist > -(restX + 90)) { gap = prevAt - dist; out = 1; }
    put(stop, "transform", "translate3d(" + (gap * u + near).toFixed(2) + "px," + nearY.toFixed(2) + "px,0)");
    var walk = Math.min(1, out / 0.8), hop = out > 0 && out < 0.8 ? Math.abs(Math.sin(out * 34)) * -1.4 : 0;
    put(kid, "transform", "translate3d(" + (-60 * walk * u).toFixed(2) + "px," + (hop * u).toFixed(2) + "px,0)");
    put(kid, "opacity", String(out < 0.8 ? 1 : Math.max(0, 1 - (out - 0.8) * 5).toFixed(3)));
    var bob = v > 4 ? Math.sin(clock * 9.5) * 0.45 * Math.min(1, v / CRUISE) : 0;
    put(bus, "transform", "translate3d(" + near.toFixed(2) + "px," + nearY.toFixed(2) + "px,0)");
    put(body, "transform", "translate3d(0," + (bob * u).toFixed(2) + "px,0)");
    var turn = "rotate(" + (wheelDeg % 360).toFixed(1) + "deg)";
    put(wheels[0], "transform", turn); put(wheels[1], "transform", turn);
  }

  function step(dt) {
    clock += dt;
    cloud += dt;
    var t = clock;
    if (mode === "dwell") {
      v = 0;
      var d = t - modeT;
      kidOut = d < 0.8 ? 0 : Math.min(1, (d - 0.8) / 2.2);   // the doors open, the child walks to them and is aboard
      if (d > 4) { mode = "go"; prevAt = stopAt; nextStop(); }
    } else if (mode === "brake") {
      var rem = stopAt - dist;
      if (rem <= 0.4) { dist = stopAt; v = 0; mode = "dwell"; modeT = t; kidOut = 0; }
      else { v = Math.sqrt(2 * brakeA * rem); }
    } else {
      var target = t < boostUntil ? CRUISE * 2.1 : CRUISE;
      v += Math.sign(target - v) * Math.min(Math.abs(target - v), (v < target ? ACCEL * (t < boostUntil ? 2.4 : 1) : ACCEL * 1.6) * dt);
      if (v >= CRUISE * 0.98) mode = "cruise";
      // Start braking so the bus halts exactly at the stop: a gentle, constant deceleration.
      var remaining = stopAt - dist, need = v * v / (2 * 26);
      if (remaining > 0 && remaining <= need) { mode = "brake"; brakeA = v * v / (2 * remaining); }
    }
    dist += v * dt;
    wheelDeg += (v * dt / WHEEL_R) * 57.2958;
    var k = Math.min(1, dt * 3.5);
    px += (tx - px) * k; py += (ty - py) * k;
  }

  function frame(now) {
    if (!running) return;
    var dt = Math.min(0.05, (now - last) / 1000);
    last = now;
    step(dt);
    place();
    raf = requestAnimationFrame(frame);
  }

  function sync() {
    var want = visible && !document.hidden && !reduce.matches;
    if (want && !running) { running = true; last = performance.now(); raf = requestAnimationFrame(frame); }
    else if (!want && running) { running = false; cancelAnimationFrame(raf); }
  }

  function lean(nx, ny) { tx = Math.max(-1, Math.min(1, nx)); ty = Math.max(-1, Math.min(1, ny)); }

  function honkNow() {
    if (reduce.matches) return;
    if (honk.animate) {
      honk.animate([
        { opacity: 0, transform: "translate3d(0,0,0) scale(.6)" },
        { opacity: 1, transform: "translate3d(0,0,0) scale(1)", offset: 0.2 },
        { opacity: 0, transform: "translate3d(4px,-2px,0) scale(1.12)" }
      ], { duration: 650, easing: "cubic-bezier(.23, 1, .32, 1)" });
    }
    if (mode === "cruise" || mode === "go") { boostUntil = clock + 1.3; mode = "go"; }
  }

  // Start: parked at the stop, the child about to board.
  measure();
  stopAt = 0; mode = "dwell"; modeT = -0.2;
  place();

  if (window.ResizeObserver) new ResizeObserver(function () { measure(); place(); }).observe(box);
  else window.addEventListener("resize", function () { measure(); place(); });
  if (window.IntersectionObserver) {
    new IntersectionObserver(function (es) { visible = es[es.length - 1].isIntersecting; sync(); }).observe(root);
  }
  document.addEventListener("visibilitychange", sync);
  if (reduce.addEventListener) reduce.addEventListener("change", sync);

  // preventDefault: a tap on the scene never takes focus away from the username field.
  root.addEventListener("pointerdown", function (e) { if (e.button === 0) { e.preventDefault(); honkNow(); } });
  window.addEventListener("pointermove", function (e) {
    if (e.pointerType !== "mouse") return;
    lean(e.clientX / innerWidth * 2 - 1, e.clientY / innerHeight * 2 - 1);
  }, { passive: true });
  // Android phones: a slight lean with the phone's tilt (no permission prompt; iOS needs one, so it stays still there).
  window.addEventListener("deviceorientation", function (e) {
    if (e.gamma == null) return;
    lean(e.gamma / 25, ((e.beta || 45) - 45) / 30);
  }, { passive: true });
  document.documentElement.addEventListener("mouseleave", function () { lean(0, 0); });

  sync();
})();
