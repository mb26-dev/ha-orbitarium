/*
 * Local horizon for the Orbitarium card: trees, houses and hills around the observer.
 * The points come from the integration options, together with the satellite catalogue.
 */

const DEG = Math.PI / 180;
// outline between two points: at most this far apart, so it follows the curved projection
const STEP_AZ = 1;
const STEP_ALT = 2;
// coarse ring for the ground below the flat horizon
const GROUND_RING = Array.from({ length: 73 }, (_, i) => [Math.sin(i * 5 * DEG), Math.cos(i * 5 * DEG)]);

function clamp(v, a, b) {
  return v < a ? a : v > b ? b : v;
}

function smooth(e0, e1, x) {
  const t = clamp((x - e0) / (e1 - e0), 0, 1);
  return t * t * (3 - 2 * t);
}

/** [azimuth, altitude] points in degrees, sorted by azimuth -> { points, top, foot } or null without points */
export function buildHorizon(list) {
  if (!Array.isArray(list) || !list.length) return null;
  const points = list.map(([az, alt]) => [az, alt]);
  // close the circle
  points.push([points[0][0] + 360, points[0][1]]);

  // outline as ENU unit vectors, foot = sine and cosine of the azimuth below each of them
  const top = [];
  const foot = [];
  const add = (az, alt) => {
    const s = Math.sin(az * DEG);
    const c = Math.cos(az * DEG);
    const ca = Math.cos(alt * DEG);
    top.push([s * ca, c * ca, Math.sin(alt * DEG)]);
    foot.push([s, c]);
  };
  add(points[0][0], points[0][1]);
  for (let i = 1; i < points.length; i++) {
    const [a0, h0] = points[i - 1];
    const [a1, h1] = points[i];
    const n = Math.max(1, Math.ceil((a1 - a0) / STEP_AZ), Math.ceil(Math.abs(h1 - h0) / STEP_ALT));
    for (let k = 1; k <= n; k++) add(a0 + ((a1 - a0) * k) / n, h0 + ((h1 - h0) * k) / n);
  }
  return { points, top, foot };
}

/** altitude of the local horizon in degrees at an azimuth in degrees */
function horizonAltitude(horizon, azimuth) {
  const p = horizon.points;
  let az = ((azimuth % 360) + 360) % 360;
  if (az < p[0][0]) az += 360;
  for (let i = 1; i < p.length; i++) {
    if (az > p[i][0]) continue;
    const [a0, h0] = p[i - 1];
    const [a1, h1] = p[i];
    return a1 > a0 ? h0 + ((h1 - h0) * (az - a0)) / (a1 - a0) : Math.max(h0, h1);
  }
  return p[p.length - 1][1];
}

/** true if the screen position lies between the flat horizon and an opaque local one */
export function hiddenByHorizon(horizon, config, cam, x, y) {
  if (horizonOpacity(config) < 1) return false;
  const a = (x - cam.cx) / cam.scale;
  const b = (cam.cy - y) / cam.scale;
  const q = (a * a + b * b) / 4;
  const d = [0, 1, 2].map((i) => (a * cam.r[i] + b * cam.u[i] + (1 - q) * cam.f[i]) / (1 + q));
  if (d[2] < 0) return false;
  return Math.asin(clamp(d[2], -1, 1)) / DEG < horizonAltitude(horizon, Math.atan2(d[0], d[1]) / DEG);
}

/** card option horizon_opacity (percent) as 0..1; with show_ground: false only the outline is drawn */
function horizonOpacity(config) {
  if (config.show_ground === false) return 0;
  const v = Number(config.horizon_opacity ?? 100);
  return Number.isFinite(v) ? clamp(v, 0, 100) / 100 : 1;
}

/** colour of the flat ground at the horizon, the same as in the card background */
function groundColor(sunAlt) {
  const day = smooth(-10, 6, sunAlt);
  const twi = smooth(-18, -4, sunAlt) * (1 - smooth(2, 12, sunAlt));
  return `rgb(${Math.round(14 + day * 38 + twi * 10)},${Math.round(16 + day * 42 + twi * 5)},${Math.round(18 + day * 30)})`;
}

/** card option: "#rrggbb" or [r, g, b] (colour field of the visual editor), otherwise null */
function horizonColor(value) {
  if (Array.isArray(value) && value.length === 3 && value.every((v) => Number.isFinite(Number(v)))) {
    return `rgb(${value.map((v) => clamp(Math.round(Number(v)), 0, 255)).join(",")})`;
  }
  return /^#([0-9a-f]{3}|[0-9a-f]{6})$/i.test(String(value ?? "").trim()) ? String(value).trim() : null;
}

/** adds the band between two projected rings to the current path; parts behind the camera are left out */
function addBand(ctx, upper, lower) {
  let start = -1;
  for (let i = 0; i <= upper.length; i++) {
    if (i < upper.length && upper[i] && lower[i]) {
      if (start < 0) start = i;
      continue;
    }
    if (start >= 0 && i - start > 1) {
      ctx.moveTo(upper[start][0], upper[start][1]);
      for (let k = start + 1; k < i; k++) ctx.lineTo(upper[k][0], upper[k][1]);
      for (let k = i - 1; k >= start; k--) ctx.lineTo(lower[k][0], lower[k][1]);
      ctx.closePath();
    }
    start = -1;
  }
}

/**
 * Draws the local horizon over the sky: the area down to the flat horizon and the outline.
 * project(e, n, u, out) returns false for directions behind the camera. ground is the
 * background picture of the card (width x height): its part below the flat horizon covers
 * labels and icons that hang over the edge.
 */
export function drawLocalHorizon(ctx, horizon, project, { config, scale, sunAlt, ground, width, height }) {
  const opacity = horizonOpacity(config);
  const ring = (list) =>
    list.map(([e, n, u]) => {
      const p = [0, 0];
      return project(e, n, u, p) ? p : null;
    });
  const below = (alt, foot) => ring(foot.map(([s, c]) => [s * Math.cos(alt), c * Math.cos(alt), Math.sin(alt)]));
  const outline = ring(horizon.top);
  ctx.save();
  if (opacity > 0) {
    ctx.globalAlpha = opacity;
    ctx.save();
    ctx.beginPath();
    addBand(ctx, below(0, GROUND_RING), below(-20 * DEG, GROUND_RING));
    ctx.clip();
    ctx.drawImage(ground, 0, 0, width, height);
    ctx.restore();
    // reach a little below the flat horizon, whose edge in the background is soft
    ctx.fillStyle = horizonColor(config.horizon_color) || groundColor(sunAlt);
    ctx.beginPath();
    addBand(ctx, outline, below(-2 / scale, horizon.foot));
    ctx.fill();
    ctx.globalAlpha = 1;
  }
  ctx.strokeStyle = "rgba(212,175,55,0.75)";
  ctx.lineWidth = 1.2;
  ctx.lineJoin = "round";
  ctx.beginPath();
  let pen = false;
  for (const p of outline) {
    if (!p) pen = false;
    else if (pen) ctx.lineTo(p[0], p[1]);
    else {
      ctx.moveTo(p[0], p[1]);
      pen = true;
    }
  }
  ctx.stroke();
  ctx.restore();
}
