// A car learns to parallel park between two parked cars. Units are pixels (20 px = 1 metre).
const world = {
  title: 'AI learns to parallel park',
  inputs: 12,          // where the spot is (ahead, to the side), angle to it, speed, 8 distance sensors
  outputs: 2,          // steering, accelerator (backwards when negative)
  population: 100,
  steps: 500,          // 25 seconds at dt = 0.05
  dt: 0.05,
  hidden: [14],
  width: 900,
  height: 420,

  curb: 60,
  car: { length: 90, width: 36, wheelbase: 54, maxSteer: 0.6, maxSpeed: 60, accel: 70 },
  parked: [{ x: 265, y: 82 }, { x: 505, y: 82 }],
  spot: { x: 385, y: 82, angle: 0 },
  rays: [0, Math.PI / 4, Math.PI / 2, (3 * Math.PI) / 4, Math.PI, (-3 * Math.PI) / 4, -Math.PI / 2, -Math.PI / 4],
  range: 160,

  reset(agent, random) {
    agent.x = 500 + (random() - 0.5) * 40;      // alongside the front car, the way people start
    agent.y = 150 + (random() - 0.5) * 10;
    agent.angle = 0;
    agent.speed = 0;
    agent.crashed = false;
    agent.still = 0;                            // steps spent stopped in the spot
    agent.closest = Infinity;
  },

  shape(agent) {
    return Lab.geom.corners(agent.x, agent.y, agent.angle, this.car.length, this.car.width);
  },

  walls() {
    const out = [[0, this.curb, this.width, this.curb], [0, this.height - 4, this.width, this.height - 4],
                 [4, 0, 4, this.height], [this.width - 4, 0, this.width - 4, this.height]];
    for (const p of this.parked) out.push(...Lab.geom.edges(Lab.geom.corners(p.x, p.y, 0, this.car.length, this.car.width)));
    return out;
  },

  sense(agent) {
    const [ahead, side] = Lab.geom.local(agent.x, agent.y, agent.angle, this.spot.x, this.spot.y);
    const walls = this.walls();
    agent.seen = this.rays.map((r) => Lab.geom.ray(agent.x, agent.y, agent.angle + r, this.range, walls));
    return [ahead / 200, side / 100, Lab.geom.angleDiff(agent.angle, this.spot.angle), agent.speed / this.car.maxSpeed]
      .concat(agent.seen.map((d) => d / this.range));
  },

  act(agent, [steer, pedal], dt) {
    const c = this.car;
    agent.speed += pedal * c.accel * dt;
    agent.speed *= 0.97;                                         // rolling resistance
    agent.speed = Lab.geom.clamp(agent.speed, -c.maxSpeed, c.maxSpeed);
    agent.angle += (agent.speed / c.wheelbase) * Math.tan(steer * c.maxSteer) * dt;
    agent.x += Math.cos(agent.angle) * agent.speed * dt;
    agent.y += Math.sin(agent.angle) * agent.speed * dt;

    const body = this.shape(agent);
    const hitCar = this.parked.some((p) => Lab.geom.overlap(body, Lab.geom.corners(p.x, p.y, 0, c.length, c.width)));
    const offRoad = body.some(([x, y]) => y < this.curb || y > this.height - 4 || x < 4 || x > this.width - 4);
    if (hitCar || offRoad) agent.crashed = true;

    const off = this.offBy(agent);
    agent.closest = Math.min(agent.closest, off);
    agent.still = this.inSpot(agent) && Math.abs(agent.speed) < 4 ? agent.still + 1 : 0;
  },

  offBy(agent) {             // how far from parked: distance plus how crooked it is
    const dist = Math.hypot(agent.x - this.spot.x, agent.y - this.spot.y);
    return dist + Math.abs(Lab.geom.angleDiff(agent.angle, this.spot.angle)) * 60;
  },

  inSpot(agent) {
    return Math.abs(agent.x - this.spot.x) < 22 && Math.abs(agent.y - this.spot.y) < 9
      && Math.abs(Lab.geom.angleDiff(agent.angle, this.spot.angle)) < 0.15;
  },

  done(agent) {
    return agent.crashed || agent.still >= 20;
  },

  solved(agent) {
    return !agent.crashed && agent.still >= 20;
  },

  score(agent) {
    let s = 200 - this.offBy(agent) - agent.closest * 0.5;      // ends near the spot, and got close on the way
    if (this.inSpot(agent)) s += 60;
    if (this.solved(agent)) s += 120 + (this.steps - agent.steps) * 0.1;   // parked, and sooner is better
    if (agent.crashed) s -= 60;
    return s;
  },

  draw(ctx, agents, best, info) {
    const c = this.car;
    ctx.fillStyle = '#1a2430';                                  // the pavement above the curb
    ctx.fillRect(0, 0, this.width, this.curb);
    ctx.strokeStyle = '#8aa0b5'; ctx.lineWidth = 3;
    ctx.beginPath(); ctx.moveTo(0, this.curb); ctx.lineTo(this.width, this.curb); ctx.stroke();
    ctx.setLineDash([18, 14]); ctx.strokeStyle = '#3c4f63'; ctx.lineWidth = 2;   // the lane line
    ctx.beginPath(); ctx.moveTo(0, 210); ctx.lineTo(this.width, 210); ctx.stroke(); ctx.setLineDash([]);
    Lab.draw.poly(ctx, Lab.geom.corners(this.spot.x, this.spot.y, 0, c.length + 8, c.width + 6), 'rgba(90,210,120,0.12)', '#4fc27a');
    for (const p of this.parked) Lab.draw.car(ctx, p.x, p.y, 0, c.length, c.width, '#6b7a8c');
    for (const a of agents) {
      if (a === best) continue;
      Lab.draw.car(ctx, a.x, a.y, a.angle, c.length, c.width, a.crashed ? '#a87a3c' : '#3d8fb8', 0.35);
    }
    if (best) {
      if (best.seen) Lab.draw.rays(ctx, best.x, best.y, this.rays.map((r) => best.angle + r), best.seen);
      Lab.draw.car(ctx, best.x, best.y, best.angle, c.length, c.width, this.solved(best) ? '#4fc27a' : '#5ad2ff', 1);
    }
    ctx.fillStyle = '#86a7c4'; ctx.font = '13px system-ui, sans-serif';
    ctx.fillText(info.watching ? 'Watching the best brain' : `Generation ${info.generation} · step ${info.step} of ${info.steps}`, 10, this.height - 12);
  },
};
