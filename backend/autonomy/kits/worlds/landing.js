// A rocket learns to land gently on a pad: gravity pulls it down, its engine and side jets push back.
const world = {
  title: 'AI learns to land a rocket',
  inputs: 7,           // where the pad is, height, sideways and falling speed, tilt, spin, fuel left
  outputs: 2,          // main engine, turning jets
  population: 80,
  steps: 600,          // 20 seconds at dt = 1/30
  dt: 1 / 30,
  hidden: [10],
  width: 900,
  height: 480,

  ground: 440,
  pad: { x: 600, half: 50 },
  gravity: 40,
  thrust: 90,
  turn: 2.5,

  reset(agent, random) {
    agent.x = 150 + random() * 250;
    agent.y = 60;
    agent.vx = (random() - 0.5) * 30;
    agent.vy = 0;
    agent.angle = 0;           // 0 = upright; positive leans right
    agent.spin = 0;
    agent.fuel = 1;
    agent.landed = false;
    agent.crashed = false;
    agent.burning = 0;
  },

  sense(agent) {
    return [(this.pad.x - agent.x) / this.width, (this.ground - agent.y) / this.height,
            agent.vx / 60, agent.vy / 60, agent.angle, agent.spin / 2, agent.fuel];
  },

  act(agent, [engine, jets], dt) {
    const power = agent.fuel > 0 ? Math.max(0, engine) : 0;       // the engine only pushes, never pulls
    agent.burning = power;
    agent.fuel = Math.max(0, agent.fuel - power * dt * 0.08);
    agent.spin += jets * this.turn * dt;
    agent.spin *= 0.98;
    agent.angle += agent.spin * dt;
    agent.vx += Math.sin(agent.angle) * power * this.thrust * dt;
    agent.vy += (this.gravity - Math.cos(agent.angle) * power * this.thrust) * dt;
    agent.x += agent.vx * dt;
    agent.y += agent.vy * dt;

    if (agent.y >= this.ground - 18) {                            // touched down
      agent.y = this.ground - 18;
      const gentle = Math.abs(agent.vy) < 25 && Math.abs(agent.vx) < 15 && Math.abs(agent.angle) < 0.25;
      if (gentle && this.onPad(agent)) agent.landed = true; else agent.crashed = true;
    }
    if (agent.x < 0 || agent.x > this.width || agent.y < -100) agent.crashed = true;
  },

  onPad(agent) {
    return Math.abs(agent.x - this.pad.x) < this.pad.half;
  },

  done(agent) {
    return agent.landed || agent.crashed;
  },

  solved(agent) {
    return agent.landed;
  },

  score(agent) {
    const away = Math.abs(agent.x - this.pad.x);
    let s = 100 - away * 0.3 - Math.abs(agent.angle) * 30;
    if (agent.crashed) s -= 40 + Math.hypot(agent.vx, agent.vy) * 0.5;
    if (agent.landed) s += 200 + agent.fuel * 50;                  // landed, with fuel to spare
    return s;
  },

  draw(ctx, agents, best, info) {
    ctx.fillStyle = '#16202c';
    ctx.fillRect(0, this.ground, this.width, this.height - this.ground);
    ctx.fillStyle = '#4fc27a';
    ctx.fillRect(this.pad.x - this.pad.half, this.ground - 4, this.pad.half * 2, 6);
    const rocket = (a, alpha) => {
      ctx.save();
      ctx.globalAlpha = alpha;
      ctx.translate(a.x, a.y);
      ctx.rotate(a.angle);
      if (a.burning > 0.05 && !a.landed && !a.crashed) {
        ctx.fillStyle = '#ffb347';
        ctx.beginPath(); ctx.moveTo(-5, 18); ctx.lineTo(5, 18); ctx.lineTo(0, 18 + a.burning * 22); ctx.fill();
      }
      ctx.fillStyle = a.crashed ? '#a87a3c' : a.landed ? '#4fc27a' : '#5ad2ff';
      ctx.beginPath(); ctx.moveTo(0, -18); ctx.lineTo(9, 14); ctx.lineTo(-9, 14); ctx.closePath(); ctx.fill();
      ctx.fillRect(-12, 14, 24, 4);
      ctx.restore();
    };
    for (const a of agents) if (a !== best) rocket(a, 0.3);
    if (best) rocket(best, 1);
    ctx.fillStyle = '#86a7c4'; ctx.font = '13px system-ui, sans-serif';
    ctx.fillText(info.watching ? 'Watching the best brain' : `Generation ${info.generation} · step ${info.step} of ${info.steps}`, 10, 20);
  },
};
