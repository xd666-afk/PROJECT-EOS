// Render-only state. Positions are in map space, independent of pan and zoom.
function createMapMotion() {
  let formations = new Map(), snapshot = null;
  const same = (a,b) => a[0] === b[0] && a[1] === b[1];
  const point = tile => ({x:cx(tile), y:cy(tile)});
  const unitKey = (cid,army) => cid + '/' + army.army_id;

  // A route is listed at both of its endpoints. Draw only one cart per route.
  function reconcile(previous, candidates) {
    const existing = new Map(previous.map(m => [m.id,m]));
    const next = new Map();
    for (const m of candidates) {
      if (next.has(m.id)) continue;
      const old = existing.get(m.id);
      const path = m.path || [m.from,m.to];
      if (old && same(old.path[0],path[0])) {
        // Finish this round trip before switching destinations at home.
        old.color = m.color;
        old.pending = m;
        next.set(m.id,old);
      } else {
        m.path = path;
        next.set(m.id,m);
      }
    }
    return [...next.values()];
  }

  function advanceAmbient(m,dt) {
    // Normalized progress alone makes long trade routes cross many cells per frame.
    const speed = Math.min(m.speed, (m.isRail ? 1.8 : .85)/(m.path.length-1));
    m.t += m.dir*speed*dt;
    if (m.t >= 1) {
      m.t = 2-m.t;
      m.dir = -1;
    } else if (m.t <= 0) {
      m.t = -m.t;
      m.dir = 1;
      if (m.pending) {
        const next = m.pending;
        m.path = next.path || [next.from,next.to];
        m.to = next.to;
        m.isRail = next.isRail;
        m.speed = next.speed;
        m.pending = null;
        m.t = 0;
      }
    }
  }

  function steps(from,to,routes) {
    for (const route of routes) {
      if (!route?.length) continue;
      const start = route.findIndex(p => same(p,from));
      const end = route.findIndex(p => same(p,to));
      if (start >= 0 && end > start) return route.slice(start+1,end+1);
    }
    // A whole move may finish inside one monthly tick. Approximate its visual path
    // on land when no snapshot captured the route. Never write it to the simulation.
    const path = hexDistance(from,to)>1 && shortestLandPath(from,to);
    return path ? path.slice(1) : [to];
  }

  function sync(state) {
    if (!state || snapshot === state) return;
    snapshot = state;
    const next = new Map();
    for (const [cid,c] of Object.entries(state.countries)) {
      for (const army of c.armies || []) {
        if (!army.tile || army.strength <= 0) continue;
        const key = unitKey(cid,army);
        const m = formations.get(key) || {...point(army.tile),tile:army.tile,facing:1,queue:[],distance:0};
        const route = army.march?.route;
        if (!same(m.tile,army.tile)) {
          // Append to the current on-screen motion even if a second update arrived early.
          let last = point(m.tile);
          for (const tile of steps(m.tile,army.tile,[m.route,route])) {
            const p = point(tile);
            m.distance += Math.hypot(p.x-last.x,p.y-last.y);
            m.queue.push(p);
            last = p;
          }
          m.speed = Math.max(3,m.distance/.65);
          m.tile = army.tile;
        }
        m.route = route;
        next.set(key,m);
      }
    }
    formations = next;
  }

  function advance(dt) {
    let dirty = false;
    for (const m of formations.values()) {
      if (!m.queue.length) continue;
      dirty = true;
      let budget = Math.min(m.speed*dt,.55);
      while (m.queue.length && budget > 0) {
        const p = m.queue[0], dx = p.x-m.x, dy = p.y-m.y, length = Math.hypot(dx,dy);
        if (dx) m.facing = Math.sign(dx);
        if (budget < length) {
          m.x += dx*budget/length;
          m.y += dy*budget/length;
          m.distance -= budget;
          break;
        }
        m.x = p.x;
        m.y = p.y;
        budget -= length;
        m.distance -= length;
        m.queue.shift();
      }
      if (!m.queue.length) m.distance = 0;
    }
    return dirty;
  }

  function position(cid,army) {
    return formations.get(unitKey(cid,army)) || {...point(army.tile),facing:1};
  }
  function reset() {
    formations.clear();
    snapshot = null;
  }
  return {reset, sync, position, advance, reconcile, advanceAmbient};
}
const mapMotion = createMapMotion();
