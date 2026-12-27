/* ORION learning lab -- the engine for "an AI learns to ..." simulations.
 *
 * A population of agents, each with its own small neural network, tries the task. Each is scored, and the
 * best are bred (copied, mixed and mutated) into the next generation, so the score climbs as it learns. Nothing
 * is scripted: what the agents do comes only from their networks.
 *
 * The thing being learned is a separate "world" object handed to Lab.start(world):
 *
 *   title, inputs, outputs            what it's called, how many numbers each agent senses and sends out
 *   reset(agent, random)              put an agent at the start (random() gives the same numbers to every
 *                                     agent in one round, so they all face the same start; use it to vary
 *                                     the start, so they learn the task rather than one way through it)
 *   sense(agent) -> [numbers]         what the agent's network sees, each roughly between -1 and 1
 *   act(agent, outputs, dt)           move the agent by its network's outputs (each between -1 and 1)
 *   done(agent) -> true/false         crashed or finished: it stops for this generation
 *   score(agent) -> number            how well it did -- higher is better
 *   solved(agent) -> true/false       (optional) it really did the task
 *   draw(ctx, agents, best, info)     draw the world and the agents (best = the leader right now)
 *   optional: population, steps, dt, hidden, width, height, keep, mutation, mutationSize, describe(agent)
 *             rounds (starts per generation, default 3: an agent's score is its average over them, so luck
 *             with one easy start isn't mistaken for skill), exam (fixed test starts the best brain is
 *             measured on, default 40, 0 for none), calm (0-1, default 0.6: mutations get smaller as more
 *             agents do it -- explore first, then polish)
 *
 * Every generation the top agent sits the exam: the same fixed starts, never used for breeding. The best exam
 * result so far is "the best brain" -- the one saved, shown and replayed on starts it hasn't seen.
 *
 * Lab.geom and Lab.draw have the shapes, collisions, sensor rays and cars a world usually needs.
 * Works from any folder with no server, no network and no libraries. */
(function (root) {
  'use strict';

  // -- random numbers that can be repeated --------------------------------------------------------------------
  function random(seed) {
    let s = (seed >>> 0) || 1;
    return function () {
      s ^= s << 13; s >>>= 0; s ^= s >>> 17; s ^= s << 5; s >>>= 0;
      return s / 4294967296;
    };
  }
  function gauss(rand) {
    let u = 0, v = 0;
    while (u === 0) u = rand();
    while (v === 0) v = rand();
    return Math.sqrt(-2 * Math.log(u)) * Math.cos(2 * Math.PI * v);
  }

  // -- a small neural network: layers of tanh units -----------------------------------------------------------
  function makeNet(sizes, rand) {
    let count = 0;
    for (let i = 1; i < sizes.length; i++) count += (sizes[i - 1] + 1) * sizes[i];
    const w = new Float64Array(count);
    for (let i = 0; i < count; i++) w[i] = gauss(rand) * 0.7;
    return { sizes: sizes.slice(), w: w };
  }
  function think(net, inputs) {
    const s = net.sizes, w = net.w;
    let a = inputs, k = 0;
    for (let l = 1; l < s.length; l++) {
      const out = new Array(s[l]);
      for (let j = 0; j < s[l]; j++) {
        let sum = w[k++];                                   // the unit's bias
        for (let i = 0; i < s[l - 1]; i++) {
          const x = a[i];
          sum += w[k++] * (typeof x === 'number' && isFinite(x) ? x : 0);
        }
        out[j] = Math.tanh(sum);
      }
      a = out;
    }
    return a;
  }
  function copyNet(net) { return { sizes: net.sizes.slice(), w: Float64Array.from(net.w) }; }
  function breed(a, b, rand, rate, amount) {
    const c = copyNet(a);
    for (let i = 0; i < c.w.length; i++) {
      if (b && rand() < 0.5) c.w[i] = b.w[i];
      if (rand() < rate) c.w[i] += gauss(rand) * amount;
    }
    return c;
  }

  function settings(world) {
    return {
      population: Math.max(10, world.population || 80),
      steps: Math.max(10, world.steps || 600),
      dt: world.dt || 1 / 30,
      hidden: Array.isArray(world.hidden) ? world.hidden : [world.hidden || 12],
      keep: Math.max(1, world.keep || 4),
      rate: world.mutation || 0.12,
      amount: world.mutationSize || 0.5,
      rounds: Math.max(1, Math.floor(world.rounds || 3)),
      exam: world.exam === 0 ? 0 : Math.max(1, Math.floor(world.exam || 40)),
      calm: Math.min(1, Math.max(0, world.calm == null ? 0.6 : Number(world.calm) || 0)),
    };
  }

  // -- a population that learns --------------------------------------------------------------------------------
  function Population(world, seed, start) {
    if (!world || typeof world.sense !== 'function' || typeof world.act !== 'function'
        || typeof world.reset !== 'function' || typeof world.score !== 'function') {
      throw new Error('The world needs reset, sense, act and score.');
    }
    this.world = world;
    this.cfg = settings(world);
    this.rand = random(seed || 20261225);
    this.sizes = [world.inputs].concat(this.cfg.hidden, [world.outputs]);
    this.nets = [];
    const from = start && start.sizes && start.sizes.join() === this.sizes.join() ? start : null;
    for (let i = 0; i < this.cfg.population; i++) {
      this.nets.push(from ? (i === 0 ? copyNet(from) : breed(from, null, this.rand, 0.3, 0.4))
        : makeNet(this.sizes, this.rand));
    }
    this.generation = 1;
    this.history = [];
    this.bestNet = from ? copyNet(from) : null;
    this.bestScore = -Infinity;
    this.bestExam = null;                                   // { score, solved, of, generation } of bestNet
    this.solvedAt = 0;
    this.begin();
  }
  Population.prototype.begin = function () {
    this.round = 0;
    this.agents = this.nets.map(function (net, i) { return { id: i, net: net, total: 0, wins: 0 }; });
    this.startRound();
  };
  /** Everyone back to a start -- the same one for all, a different one each round. */
  Population.prototype.startRound = function () {
    const seed = Math.floor(this.rand() * 1e9) + 1, world = this.world;
    for (let i = 0; i < this.agents.length; i++) {
      const agent = this.agents[i];
      agent.alive = true; agent.steps = 0;
      world.reset(agent, random(seed));                   // everyone faces the same start
    }
    this.step = 0;
  };
  /** One step for every agent still going. True when the generation (every round) is over. */
  Population.prototype.tick = function () {
    const world = this.world, dt = this.cfg.dt;
    let going = 0;
    for (let i = 0; i < this.agents.length; i++) {
      const agent = this.agents[i];
      if (!agent.alive) continue;
      world.act(agent, think(agent.net, world.sense(agent)), dt);
      agent.steps++;
      if (typeof world.done === 'function' && world.done(agent)) agent.alive = false;
      else going++;
    }
    this.step++;
    if (going > 0 && this.step < this.cfg.steps) return false;
    for (let i = 0; i < this.agents.length; i++) {          // the round is over: count it
      const agent = this.agents[i], s = Number(world.score(agent));
      agent.total += isFinite(s) ? s : -1e9;
      if (typeof world.solved === 'function' && world.solved(agent)) agent.wins++;
    }
    if (this.round + 1 < this.cfg.rounds) { this.round++; this.startRound(); return false; }
    return true;
  };
  /** One brain over the fixed test starts (never used for breeding): its average score and how often it did it. */
  Population.prototype.examine = function (net, count) {
    const world = this.world, cfg = this.cfg, n = count || cfg.exam || 1;
    let total = 0, solved = 0;
    for (let k = 0; k < n; k++) {
      const agent = { id: 0, net: net, alive: true, steps: 0, total: 0, wins: 0 };
      world.reset(agent, random(90210 + k * 7919));
      while (agent.alive && agent.steps < cfg.steps) {
        world.act(agent, think(net, world.sense(agent)), cfg.dt);
        agent.steps++;
        if (typeof world.done === 'function' && world.done(agent)) agent.alive = false;
      }
      const s = Number(world.score(agent));
      total += isFinite(s) ? s : -1e9;
      if (typeof world.solved === 'function' && world.solved(agent)) solved++;
    }
    return { score: total / n, solved: solved, of: n };
  };
  Population.prototype.leader = function () {
    let best = null, top = -Infinity;
    for (let i = 0; i < this.agents.length; i++) {
      const s = Number(this.world.score(this.agents[i]));
      if (s > top) { top = s; best = this.agents[i]; }
    }
    return best;
  };
  /** Score everyone, keep the best brain, and breed the next generation. */
  Population.prototype.finish = function () {
    const cfg = this.cfg, rounds = cfg.rounds;
    const scored = this.agents.map(function (agent) {
      return { agent: agent, score: agent.total / rounds, solved: agent.wins > 0, every: agent.wins === rounds,
               wins: agent.wins };
    });
    scored.sort(function (x, y) { return y.score - x.score; });
    const top = scored[0];
    let total = 0, solved = 0, every = 0, wins = 0;
    for (let i = 0; i < scored.length; i++) {
      total += scored[i].score; wins += scored[i].wins;
      if (scored[i].solved) solved++;
      if (scored[i].every) every++;
    }
    if (solved && !this.solvedAt) this.solvedAt = this.generation;
    const line = { generation: this.generation, best: top.score, average: total / scored.length, solved: solved,
                   every: every, exam: null, examScore: null };
    if (cfg.exam) {
      // The top agent sits the exam; the best result so far is the best brain (saved, shown, replayed).
      const result = this.examine(top.agent.net);
      line.exam = result.of ? result.solved / result.of : 0;
      line.examScore = result.score;
      if (!this.bestExam || result.score > this.bestExam.score) {
        this.bestExam = { score: result.score, solved: result.solved, of: result.of, generation: this.generation };
        this.bestScore = result.score; this.bestNet = copyNet(top.agent.net);
      }
    } else if (top.score > this.bestScore) {
      this.bestScore = top.score; this.bestNet = copyNet(top.agent.net);
    }
    this.history.push(line);
    // Calm: the more of them already do it, the smaller the mutations.
    const skill = wins / (rounds * scored.length);
    cfg.amount = (this.world.mutationSize || 0.5) * (1 - cfg.calm * skill);

    const n = cfg.population, parents = scored.map(function (x) { return x.agent.net; });
    const rand = this.rand;
    function pick() {                                       // the better of three, by rank
      let b = Math.floor(rand() * n);
      for (let t = 0; t < 2; t++) { const c = Math.floor(rand() * n); if (c < b) b = c; }
      return parents[b];
    }
    const next = parents.slice(0, cfg.keep).map(copyNet);
    while (next.length < n) next.push(breed(pick(), rand() < 0.7 ? pick() : null, rand, cfg.rate, cfg.amount));
    for (let i = 0; i < Math.floor(n * 0.05); i++) next[n - 1 - i] = makeNet(this.sizes, rand);   // fresh blood
    this.nets = next;
    this.generation++;
    this.begin();
    return line;
  };
  Population.prototype.runGeneration = function () {
    while (!this.tick()) { /* every agent, until all are done or time is up */ }
    return this.finish();
  };

  // -- shapes, collisions and sensors ----------------------------------------------------------------------------
  const geom = {
    /** The four corners of a rectangle centred at x, y, turned by angle (radians). */
    corners: function (x, y, angle, length, width) {
      const c = Math.cos(angle), s = Math.sin(angle), l = length / 2, w = width / 2;
      return [[x + c * l - s * w, y + s * l + c * w], [x + c * l + s * w, y + s * l - c * w],
              [x - c * l + s * w, y - s * l - c * w], [x - c * l - s * w, y - s * l + c * w]];
    },
    /** The sides of a shape, as [x1, y1, x2, y2] segments. */
    edges: function (poly) {
      const out = [];
      for (let i = 0; i < poly.length; i++) {
        const a = poly[i], b = poly[(i + 1) % poly.length];
        out.push([a[0], a[1], b[0], b[1]]);
      }
      return out;
    },
    /** Whether two convex shapes (lists of [x, y] points) overlap. */
    overlap: function (a, b) {
      const shapes = [a, b];
      for (let s = 0; s < 2; s++) {
        const poly = shapes[s];
        for (let i = 0; i < poly.length; i++) {
          const p = poly[i], q = poly[(i + 1) % poly.length];
          const nx = q[1] - p[1], ny = p[0] - q[0];
          let minA = Infinity, maxA = -Infinity, minB = Infinity, maxB = -Infinity;
          for (let k = 0; k < a.length; k++) { const d = a[k][0] * nx + a[k][1] * ny; if (d < minA) minA = d; if (d > maxA) maxA = d; }
          for (let k = 0; k < b.length; k++) { const d = b[k][0] * nx + b[k][1] * ny; if (d < minB) minB = d; if (d > maxB) maxB = d; }
          if (maxA < minB || maxB < minA) return false;
        }
      }
      return true;
    },
    /** How far a ray from x, y at angle travels before it meets one of the segments (at most max). */
    ray: function (x, y, angle, max, segments) {
      const dx = Math.cos(angle), dy = Math.sin(angle);
      let best = max;
      for (let i = 0; i < segments.length; i++) {
        const s = segments[i];
        const ex = s[2] - s[0], ey = s[3] - s[1];
        const den = dx * ey - dy * ex;
        if (Math.abs(den) < 1e-9) continue;
        const t = ((s[0] - x) * ey - (s[1] - y) * ex) / den;
        const u = ((s[0] - x) * dy - (s[1] - y) * dx) / den;
        if (t >= 0 && u >= 0 && u <= 1 && t < best) best = t;
      }
      return best;
    },
    /** The difference between two angles, between -pi and pi. */
    angleDiff: function (a, b) {
      let d = (a - b) % (2 * Math.PI);
      if (d > Math.PI) d -= 2 * Math.PI;
      if (d < -Math.PI) d += 2 * Math.PI;
      return d;
    },
    /** A point seen from an agent at x, y facing angle: [ahead, to the side]. */
    local: function (x, y, angle, px, py) {
      const c = Math.cos(-angle), s = Math.sin(-angle), rx = px - x, ry = py - y;
      return [rx * c - ry * s, rx * s + ry * c];
    },
    clamp: function (v, lo, hi) { return v < lo ? lo : v > hi ? hi : v; },
  };

  const draw = {
    poly: function (ctx, poly, fill, stroke) {
      ctx.beginPath();
      ctx.moveTo(poly[0][0], poly[0][1]);
      for (let i = 1; i < poly.length; i++) ctx.lineTo(poly[i][0], poly[i][1]);
      ctx.closePath();
      if (fill) { ctx.fillStyle = fill; ctx.fill(); }
      if (stroke) { ctx.strokeStyle = stroke; ctx.lineWidth = 1.5; ctx.stroke(); }
    },
    /** A car seen from above, its windscreen at the front. */
    car: function (ctx, x, y, angle, length, width, color, alpha) {
      ctx.save();
      ctx.globalAlpha = alpha == null ? 1 : alpha;
      ctx.translate(x, y);
      ctx.rotate(angle);
      ctx.fillStyle = color || '#5ad2ff';
      ctx.fillRect(-length / 2, -width / 2, length, width);
      ctx.fillStyle = 'rgba(10, 20, 30, 0.75)';
      ctx.fillRect(length * 0.12, -width * 0.38, length * 0.18, width * 0.76);   // windscreen
      ctx.fillRect(-length * 0.36, -width * 0.36, length * 0.12, width * 0.72);  // rear window
      ctx.restore();
    },
    rays: function (ctx, x, y, angles, lengths, color) {
      ctx.strokeStyle = color || 'rgba(90, 210, 255, 0.35)';
      ctx.lineWidth = 1;
      for (let i = 0; i < angles.length; i++) {
        ctx.beginPath();
        ctx.moveTo(x, y);
        ctx.lineTo(x + Math.cos(angles[i]) * lengths[i], y + Math.sin(angles[i]) * lengths[i]);
        ctx.stroke();
      }
    },
  };

  // -- the page ------------------------------------------------------------------------------------------------
  const SPEEDS = [1, 5, 20, 100];

  function start(world, options) {
    const doc = root.document;
    if (!doc) throw new Error('Lab.start needs a page; use new Lab.Population(world) elsewhere.');
    options = options || {};
    const width = world.width || 900, height = world.height || 450;
    const key = 'orion-lab:' + (world.title || 'simulation');
    const store = (function () { try { return root.localStorage; } catch (e) { return null; } })();

    doc.title = world.title || 'Learning simulation';
    const css = doc.createElement('style');
    css.textContent =
      'body{margin:0;background:#070b12;color:#cfe8ff;font:14px system-ui,sans-serif}' +
      '.lab{max-width:' + width + 'px;margin:0 auto;padding:12px}' +
      '.lab h1{font-size:18px;margin:4px 0 8px;color:#8fdcff;font-weight:600}' +
      '.lab canvas{width:100%;display:block;background:#0b1320;border:1px solid #1c3550;border-radius:6px}' +
      '.lab .stats{display:flex;flex-wrap:wrap;gap:6px 16px;margin:8px 0;font-variant-numeric:tabular-nums}' +
      '.lab .stats b{color:#fff}' +
      '.lab .controls{display:flex;flex-wrap:wrap;gap:8px;margin:8px 0}' +
      '.lab button{background:#10243a;color:#cfe8ff;border:1px solid #2a5680;border-radius:6px;padding:8px 12px;' +
      'font:inherit;cursor:pointer;min-height:40px}' +
      '.lab button:hover{border-color:#5ad2ff}' +
      '.lab .note{color:#86a7c4;font-size:12px;margin:6px 0}' +
      '.lab .error{color:#ffc46b;white-space:pre-wrap}';
    doc.head.appendChild(css);

    const box = doc.createElement('div');
    box.className = 'lab';
    box.innerHTML =
      '<h1></h1><canvas class="world"></canvas>' +
      '<div class="stats"></div>' +
      '<div class="controls">' +
      '<button data-do="run">Pause</button><button data-do="speed">Speed: 1×</button>' +
      '<button data-do="watch">Watch the best</button><button data-do="show">Show only the leader</button>' +
      '<button data-do="reset">Start over</button></div>' +
      '<canvas class="chart"></canvas>' +
      '<div class="note"></div><div class="error"></div>';
    (options.parent || doc.body).appendChild(box);
    box.querySelector('h1').textContent = world.title || 'Learning simulation';
    const canvas = box.querySelector('canvas.world'), chart = box.querySelector('canvas.chart');
    canvas.width = width; canvas.height = height;
    chart.width = width; chart.height = 150;
    const ctx = canvas.getContext('2d'), cctx = chart.getContext('2d');
    const stats = box.querySelector('.stats'), note = box.querySelector('.note'), errorBox = box.querySelector('.error');
    note.textContent = 'Each generation, every agent tries with its own small neural network. The best are ' +
      'bred into the next generation, so the score climbs as it learns. Nothing is scripted.';

    function saved() {
      try { const s = store && JSON.parse(store.getItem(key) || 'null'); return s && s.w ? { sizes: s.sizes, w: Float64Array.from(s.w), generation: s.generation, score: s.score, exam: s.exam || null, v: s.v || 1 } : null; }
      catch (e) { return null; }
    }
    let population = new Population(world, options.seed, saved());
    let running = true, speed = 0, watching = null, onlyLeader = false, failed = '', replays = 0;
    const state = { generation: function () { return population.generation; } };

    function fail(err) {
      failed = (err && err.message) || String(err);
      running = false;
      errorBox.textContent = 'The simulation stopped: ' + failed;
      if (root.console) root.console.error(err);
    }
    function keep() {
      if (!store || !population.bestNet) return;
      try {
        const old = saved(), exam = population.bestExam;
        // A brain kept by an older lab (no exam) gives way to an examined one.
        if (!old || old.v < 2 || population.bestScore >= (old.score == null ? -Infinity : old.score)) {
          store.setItem(key, JSON.stringify({ v: 2, sizes: population.bestNet.sizes, w: Array.from(population.bestNet.w),
            generation: exam ? exam.generation : population.generation - 1, score: population.bestScore,
            exam: exam ? { solved: exam.solved, of: exam.of } : null }));
        }
      } catch (e) { /* storage full or off: learning goes on */ }
    }
    function showStats() {
      const last = population.history[population.history.length - 1];
      const best = saved();
      stats.innerHTML =
        '<span>Generation <b>' + population.generation + '</b></span>' +
        '<span>Best score <b>' + (last ? last.best.toFixed(1) : '—') + '</b></span>' +
        '<span>Average <b>' + (last ? last.average.toFixed(1) : '—') + '</b></span>' +
        (population.cfg.rounds > 1 ? '<span>Start <b>' + (population.round + 1) + '</b> of ' + population.cfg.rounds + '</span>' : '') +
        (typeof world.solved === 'function'
          ? '<span>Did it <b>' + (last ? last.solved : 0) + '</b> of ' + population.cfg.population +
            (population.cfg.rounds > 1 ? ' (every time: <b>' + (last ? last.every : 0) + '</b>)' : '') + '</span>' +
            '<span>First did it in generation <b>' + (population.solvedAt || '—') + '</b></span>' : '') +
        (typeof world.solved === 'function' && best && best.exam
          ? '<span>Best brain: did it in <b>' + best.exam.solved + '</b> of ' + best.exam.of +
            ' test starts it never trained on (generation ' + best.generation + ')</span>'
          : best ? '<span>Best brain saved from generation <b>' + best.generation + '</b></span>' : '') +
        '<span>Speed <b>' + SPEEDS[speed] + '×</b></span>';
    }
    function plot() {
      const h = population.history, W = chart.width, H = chart.height;
      cctx.clearRect(0, 0, W, H);
      cctx.fillStyle = '#86a7c4';
      cctx.font = '12px system-ui, sans-serif';
      cctx.fillText('Score by generation (best: blue, average: grey)', 8, 16);
      if (h.length < 2) return;
      let lo = Infinity, hi = -Infinity;
      for (let i = 0; i < h.length; i++) { lo = Math.min(lo, h[i].average, h[i].best); hi = Math.max(hi, h[i].best); }
      if (hi - lo < 1e-6) hi = lo + 1;
      function line(field, color) {
        cctx.strokeStyle = color; cctx.lineWidth = 2; cctx.beginPath();
        for (let i = 0; i < h.length; i++) {
          const x = 8 + (W - 16) * i / (h.length - 1), y = H - 8 - (H - 32) * (h[i][field] - lo) / (hi - lo);
          if (i === 0) cctx.moveTo(x, y); else cctx.lineTo(x, y);
        }
        cctx.stroke();
      }
      line('average', '#4a6078');
      line('best', '#5ad2ff');
    }
    function startWatching() {
      const best = population.bestNet || (saved() && { sizes: saved().sizes, w: saved().w });
      if (!best) { note.textContent = 'No best brain yet: let a generation finish first.'; return; }
      watching = { net: best, alive: true, steps: 0, id: 0, total: 0, wins: 0 };
      replays = 0;
      world.reset(watching, random(5000 + replays));
      note.textContent = 'Watching the best brain so far, on new starts it has never seen. Press "Back to learning" to carry on.';
      box.querySelector('[data-do="watch"]').textContent = 'Back to learning';
    }
    function stopWatching() {
      watching = null;
      box.querySelector('[data-do="watch"]').textContent = 'Watch the best';
      note.textContent = 'Learning again.';
    }

    box.querySelector('.controls').addEventListener('click', function (event) {
      const what = event.target && event.target.getAttribute && event.target.getAttribute('data-do');
      if (!what) return;
      if (what === 'run') { running = !running && !failed; event.target.textContent = running ? 'Pause' : 'Start'; }
      if (what === 'speed') { speed = (speed + 1) % SPEEDS.length; event.target.textContent = 'Speed: ' + SPEEDS[speed] + '×'; }
      if (what === 'watch') { if (watching) stopWatching(); else startWatching(); }
      if (what === 'show') { onlyLeader = !onlyLeader; event.target.textContent = onlyLeader ? 'Show them all' : 'Show only the leader'; }
      if (what === 'reset') {
        try { if (store) store.removeItem(key); } catch (e) { /* nothing saved */ }
        population = new Population(world, Math.floor(Math.random() * 1e9) + 1, null);
        watching = null; failed = ''; errorBox.textContent = ''; running = true;
        box.querySelector('[data-do="run"]').textContent = 'Pause';
        box.querySelector('[data-do="watch"]').textContent = 'Watch the best';
        note.textContent = 'Started over with brand-new brains.';
        plot();
      }
      showStats();
    });

    function frame() {
      try {
        if (running && !failed) {
          for (let i = 0; i < SPEEDS[speed]; i++) {
            if (watching) {
              if (!watching.alive || watching.steps >= population.cfg.steps) {
                replays++;                                   // a new start each time: skill, not memory
                watching = { net: watching.net, alive: true, steps: 0, id: 0, total: 0, wins: 0 };
                world.reset(watching, random(5000 + replays));
              }
              world.act(watching, think(watching.net, world.sense(watching)), population.cfg.dt);
              watching.steps++;
              if (typeof world.done === 'function' && world.done(watching)) watching.alive = false;
            } else if (population.tick()) {
              population.finish();
              keep(); showStats(); plot();
            }
          }
        }
        ctx.clearRect(0, 0, width, height);
        const leader = watching || population.leader();
        const shown = watching ? [watching] : onlyLeader ? [leader] : population.agents;
        world.draw(ctx, shown, leader, { generation: population.generation, step: population.step,
          watching: !!watching, steps: population.cfg.steps });
      } catch (err) {
        fail(err);
      }
      root.requestAnimationFrame(frame);
    }

    // For checking it really learns: run whole generations at once, with nothing drawn.
    root.__lab = {
      title: world.title || '',
      get generation() { return population.generation; },
      get history() { return population.history.slice(); },
      get error() { return failed; },
      get solvedAt() { return population.solvedAt; },
      get best() { return population.bestExam; },
      fast: function (count) {
        const was = running;
        running = false;
        try {
          for (let i = 0; i < count && !failed; i++) population.runGeneration();
          keep();
        } catch (err) { fail(err); }
        showStats(); plot();
        running = was && !failed;
        return { history: population.history.slice(), error: failed, solvedAt: population.solvedAt };
      },
    };
    showStats(); plot();
    root.requestAnimationFrame(frame);
    return root.__lab;
  }

  const Lab = { Population: Population, start: start, think: think, random: random, geom: geom, draw: draw,
                version: 2 };
  root.Lab = Lab;
  if (typeof module !== 'undefined' && module.exports) module.exports = Lab;
})(typeof window !== 'undefined' ? window : globalThis);
