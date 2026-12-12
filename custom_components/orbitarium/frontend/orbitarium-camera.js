/*
 * Orbitarium camera overlay: projection model, star detection and calibration.
 *
 * The model matches capture.py in the integration: a camera looking at
 * azimuth/elevation, turned by roll, with a horizontal field of view and one
 * radial distortion term k1. The lens is either rectilinear (normal cameras,
 * pinhole projection) or fisheye (equidistant projection, door bells and
 * wide angle cameras up to 220 degrees). Picture coordinates are normalised
 * (0..1, origin top left).
 */

const DEG = Math.PI / 180;

export const CAL_LIMITS = {
  azimuth: [0, 360],
  elevation: [-30, 90],
  roll: [-180, 180],
  fov: [5, 220],
  k1: [-0.6, 0.6],
  aspect: [0.3, 4],
};

export const CAL_DEFAULTS = { azimuth: 180, elevation: 30, roll: 0, fov: 90, k1: 0, aspect: 16 / 9 };

export const LENSES = ["rectilinear", "fisheye"];

/** widest field of view a lens type can show */
export function fovMax(lens) {
  return lens === "fisheye" ? 220 : 175;
}

// beyond this angle from the optical axis a fisheye picture has nothing
const FISHEYE_MAX_ANGLE = 112 * DEG;

/** numbers only, within the allowed ranges */
export function cleanCalibration(raw) {
  const out = {};
  for (const [key, [lo, hi]] of Object.entries(CAL_LIMITS)) {
    let v = Number(raw && raw[key]);
    if (!Number.isFinite(v)) v = CAL_DEFAULTS[key];
    if (key === "azimuth") v = ((v % 360) + 360) % 360;
    out[key] = Math.min(hi, Math.max(lo, v));
  }
  out.lens = raw && raw.lens === "fisheye" ? "fisheye" : "rectilinear";
  out.fov = Math.min(out.fov, fovMax(out.lens));
  out.capture = raw && raw.capture !== undefined ? Boolean(raw.capture) : true;
  out.visible_only = raw && raw.visible_only !== undefined ? Boolean(raw.visible_only) : true;
  const ms = Number(raw && raw.matched_stars);
  out.matched_stars = Number.isFinite(ms) ? Math.round(ms) : null;
  const rms = Number(raw && raw.rms_px);
  out.rms_px = Number.isFinite(rms) ? rms : null;
  return out;
}

/** camera axes for a calibration */
export function pinholeFrame(cal) {
  const az = cal.azimuth * DEG;
  const el = cal.elevation * DEG;
  const roll = cal.roll * DEG;
  const f = [Math.sin(az) * Math.cos(el), Math.cos(az) * Math.cos(el), Math.sin(el)];
  const r = [Math.cos(az), -Math.sin(az), 0];
  const up = [r[1] * f[2] - r[2] * f[1], r[2] * f[0] - r[0] * f[2], r[0] * f[1] - r[1] * f[0]];
  const cr = Math.cos(roll);
  const sr = Math.sin(roll);
  const r2 = [r[0] * cr + up[0] * sr, r[1] * cr + up[1] * sr, r[2] * cr + up[2] * sr];
  const u2 = [-r[0] * sr + up[0] * cr, -r[1] * sr + up[1] * cr, -r[2] * sr + up[2] * cr];
  const half = (cal.fov * DEG) / 2;
  const fisheye = cal.lens === "fisheye";
  // F: picture half widths per unit of tan(angle) (rectilinear) or per radian (fisheye)
  return { f, r: r2, u: u2, F: fisheye ? 1 / half : 1 / Math.tan(half), half, fisheye, k1: cal.k1, aspect: cal.aspect };
}

/** ENU direction -> normalised picture coordinates in out; false when not in front of the camera */
export function pinholeProject(fr, e, n, u, out) {
  const x = e * fr.r[0] + n * fr.r[1] + u * fr.r[2];
  const y = e * fr.u[0] + n * fr.u[1] + u * fr.u[2];
  const z = e * fr.f[0] + n * fr.f[1] + u * fr.f[2];
  if (fr.fisheye) {
    const s = Math.sqrt(x * x + y * y);
    const th = Math.atan2(s, z);
    if (th > FISHEYE_MAX_ANGLE) return false;
    const t = th / fr.half;
    const tt = t * t;
    if (fr.k1 < 0 && tt * 3 * -fr.k1 >= 1) return false;
    const rho = t * (1 + fr.k1 * tt);
    const cx = s > 1e-12 ? x / s : 0;
    const cy = s > 1e-12 ? y / s : 0;
    out[0] = 0.5 + (rho * cx) / 2;
    out[1] = 0.5 - (rho * cy * fr.aspect) / 2;
    return true;
  }
  if (z <= 1e-6 * Math.sqrt(e * e + n * n + u * u)) return false;
  const X = x / z;
  const Y = y / z;
  const rr = X * X + Y * Y;
  // barrel distortion folds back beyond this radius
  if (fr.k1 < 0 && rr * 3 * -fr.k1 >= 1) return false;
  const k = 1 + fr.k1 * rr;
  out[0] = 0.5 + (X * k * fr.F) / 2;
  out[1] = 0.5 - (Y * k * fr.F * fr.aspect) / 2;
  return true;
}

/**
 * Point-like light sources in a picture (stars, planets, satellites).
 * Returns up to `limit` blobs sorted by brightness, coordinates normalised.
 */
export function detectStars(data, w, h, limit = 90) {
  const n = w * h;
  const g = new Float32Array(n);
  for (let i = 0, j = 0; i < n; i++, j += 4) g[i] = (data[j] + data[j + 1] + data[j + 2]) / 3;
  // local background: box mean over a large window (integral image)
  const R = Math.max(6, Math.round(Math.min(w, h) / 40));
  const I = new Float64Array((w + 1) * (h + 1));
  for (let y = 0; y < h; y++) {
    let row = 0;
    for (let x = 0; x < w; x++) {
      row += g[y * w + x];
      I[(y + 1) * (w + 1) + x + 1] = I[y * (w + 1) + x + 1] + row;
    }
  }
  const res = new Float32Array(n);
  for (let y = 0; y < h; y++) {
    const y0 = Math.max(0, y - R);
    const y1 = Math.min(h, y + R + 1);
    for (let x = 0; x < w; x++) {
      const x0 = Math.max(0, x - R);
      const x1 = Math.min(w, x + R + 1);
      const sum = I[y1 * (w + 1) + x1] - I[y0 * (w + 1) + x1] - I[y1 * (w + 1) + x0] + I[y0 * (w + 1) + x0];
      res[y * w + x] = g[y * w + x] - sum / ((x1 - x0) * (y1 - y0));
    }
  }
  // noise from the median absolute residual of a sample
  const sample = [];
  for (let i = 0; i < n; i += Math.max(1, Math.floor(n / 4000))) sample.push(Math.abs(res[i]));
  sample.sort((a, b) => a - b);
  const sigma = Math.max(1, (sample[Math.floor(sample.length / 2)] || 1) * 1.4826);
  const thr = Math.max(10, 5 * sigma);
  const blobs = [];
  for (let y = 3; y < h - 3; y++) {
    for (let x = 3; x < w - 3; x++) {
      const v = res[y * w + x];
      if (v < thr) continue;
      let peak = true;
      for (let dy = -2; dy <= 2 && peak; dy++) {
        for (let dx = -2; dx <= 2; dx++) {
          if ((dx || dy) && res[(y + dy) * w + x + dx] > v) {
            peak = false;
            break;
          }
        }
      }
      if (!peak) continue;
      // reject extended lights (lamps, windows): too many bright pixels around
      let bright = 0;
      for (let dy = -4; dy <= 4; dy++) {
        const yy = y + dy;
        if (yy < 0 || yy >= h) continue;
        for (let dx = -4; dx <= 4; dx++) {
          const xx = x + dx;
          if (xx >= 0 && xx < w && res[yy * w + xx] > thr * 0.6) bright++;
        }
      }
      if (bright > 25) continue;
      let sx = 0;
      let sy = 0;
      let s = 0;
      for (let dy = -1; dy <= 1; dy++) {
        for (let dx = -1; dx <= 1; dx++) {
          const p = Math.max(0, res[(y + dy) * w + x + dx]);
          sx += p * (x + dx);
          sy += p * (y + dy);
          s += p;
        }
      }
      if (s <= 0) continue;
      blobs.push({ x: (sx / s + 0.5) / w, y: (sy / s + 0.5) / h, flux: s });
    }
  }
  blobs.sort((a, b) => b.flux - a.flux);
  return blobs.slice(0, limit);
}

function projectAll(cal, stars) {
  const fr = pinholeFrame(cal);
  const out = [];
  const P = [0, 0];
  for (const s of stars) {
    if (pinholeProject(fr, s[0], s[1], s[2], P) && P[0] > -0.02 && P[0] < 1.02 && P[1] > -0.02 && P[1] < 1.02) {
      out.push([P[0], P[1], s[3], s]);
    }
  }
  return out;
}

/** blob -> nearest projected star within radius (in units of picture width) */
function matchPairs(cal, blobs, stars, radius) {
  const proj = projectAll(cal, stars);
  const a = cal.aspect;
  const pairs = [];
  const used = new Set();
  for (const b of blobs) {
    let best = -1;
    let bd = radius * radius;
    for (let k = 0; k < proj.length; k++) {
      const dx = proj[k][0] - b.x;
      const dy = (proj[k][1] - b.y) / a;
      const d = dx * dx + dy * dy;
      if (d < bd) {
        bd = d;
        best = k;
      }
    }
    if (best >= 0 && !used.has(best)) {
      used.add(best);
      pairs.push([b, proj[best][3]]);
    }
  }
  return pairs;
}

const PARAMS = ["azimuth", "elevation", "roll", "fov", "k1"];
const STEPS = { azimuth: 0.01, elevation: 0.01, roll: 0.01, fov: 0.01, k1: 0.0005 };

function residuals(cal, pairs) {
  const fr = pinholeFrame(cal);
  const P = [0, 0];
  const r = [];
  for (const [b, s] of pairs) {
    if (pinholeProject(fr, s[0], s[1], s[2], P)) {
      r.push(P[0] - b.x, (P[1] - b.y) / cal.aspect);
    } else {
      r.push(1, 1);
    }
  }
  return r;
}

function solve(A, b) {
  const n = b.length;
  const M = A.map((row, i) => [...row, b[i]]);
  for (let c = 0; c < n; c++) {
    let p = c;
    for (let r = c + 1; r < n; r++) if (Math.abs(M[r][c]) > Math.abs(M[p][c])) p = r;
    if (Math.abs(M[p][c]) < 1e-18) return null;
    [M[c], M[p]] = [M[p], M[c]];
    for (let r = 0; r < n; r++) {
      if (r === c) continue;
      const f = M[r][c] / M[c][c];
      for (let k = c; k <= n; k++) M[r][k] -= f * M[c][k];
    }
  }
  return M.map((row, i) => row[n] / row[i]);
}

/** Levenberg-Marquardt over the chosen parameters for fixed (blob, star) pairs */
function refine(cal, pairs, names, iterations = 8) {
  let cur = { ...cal };
  const mapped = pairs;
  let lambda = 1e-3;
  let r0 = residuals(cur, mapped);
  let cost = r0.reduce((s, v) => s + v * v, 0);
  for (let it = 0; it < iterations; it++) {
    const J = names.map((name) => {
      const c2 = { ...cur, [name]: cur[name] + STEPS[name] };
      const r1 = residuals(c2, mapped);
      return r1.map((v, i) => (v - r0[i]) / STEPS[name]);
    });
    const m = names.length;
    const A = Array.from({ length: m }, (_, i) => Array.from({ length: m }, (_, j) => {
      let s = 0;
      for (let k = 0; k < r0.length; k++) s += J[i][k] * J[j][k];
      return s;
    }));
    const g = Array.from({ length: m }, (_, i) => {
      let s = 0;
      for (let k = 0; k < r0.length; k++) s -= J[i][k] * r0[k];
      return s;
    });
    let improved = false;
    for (let tries = 0; tries < 6 && !improved; tries++) {
      const Ad = A.map((row, i) => row.map((v, j) => (i === j ? v * (1 + lambda) : v)));
      const d = solve(Ad, g);
      if (!d) break;
      const cand = { ...cur };
      names.forEach((name, i) => {
        const [lo, hi] = CAL_LIMITS[name];
        cand[name] = Math.min(name === "fov" ? fovMax(cur.lens) : hi, Math.max(lo, cur[name] + d[i]));
      });
      const r1 = residuals(cand, mapped);
      const c1 = r1.reduce((s, v) => s + v * v, 0);
      if (c1 < cost) {
        cur = cand;
        r0 = r1;
        cost = c1;
        lambda = Math.max(1e-7, lambda / 4);
        improved = true;
      } else {
        lambda *= 8;
      }
    }
    if (!improved) break;
  }
  cur.azimuth = ((cur.azimuth % 360) + 360) % 360;
  return { cal: cur, cost, n: mapped.length };
}

function score(cal, blobs, stars, radius) {
  return matchPairs(cal, blobs, stars, radius).length;
}

/**
 * Fit a calibration to detected blobs.
 * stars: [[e, n, u, mag], ...] unit ENU vectors of catalogue stars and planets above the horizon.
 * Returns { ok, cal, matched, rms } with rms in units of picture width.
 */
export function fitCalibration(start, blobs, stars) {
  if (blobs.length < 5) return { ok: false, reason: "few_blobs", matched: 0 };
  let cal = { ...start };
  // coarse search around the start, the rough setting by hand is enough
  let best = { s: score(cal, blobs, stars, 0.03), s2: -1, cal };
  // a fisheye shifts the stars at the picture edge a lot with the field of view
  const fish = cal.lens === "fisheye";
  const scales = fish ? [0.9, 0.95, 1, 1.05, 1.1] : [0.92, 1, 1.08];
  const curves = fish ? [...new Set([cal.k1, -0.12, 0])] : [cal.k1];
  for (const k1 of curves) {
    for (const fs of scales) {
      for (let da = -6; da <= 6; da += 1.5) {
        for (let de = -6; de <= 6; de += 1.5) {
          for (const dr of [-4, 0, 4]) {
            const c = { ...cal, azimuth: cal.azimuth + da, elevation: cal.elevation + de, roll: cal.roll + dr, fov: Math.min(fovMax(cal.lens), cal.fov * fs), k1 };
            const s = score(c, blobs, stars, 0.03);
            if (s > best.s) best = { ...best, s, cal: c };
          }
        }
      }
    }
  }
  cal = best.cal;
  if (cal.lens === "fisheye") {
    // field of view and lens curve trade off against each other at the edge
    for (let fs = 0.9; fs <= 1.101; fs += 0.025) {
      for (let k1 = -0.2; k1 <= 0.151; k1 += 0.05) {
        for (let de = -1.5; de <= 1.5; de += 1.5) {
          const c = { ...cal, elevation: cal.elevation + de, fov: Math.min(fovMax(cal.lens), cal.fov * fs), k1 };
          const s = score(c, blobs, stars, 0.02);
          if (s > best.s2) best = { ...best, s2: s, cal: c };
        }
      }
    }
    cal = best.cal;
  }
  const schedule = [0.04, 0.03, 0.02, 0.014, 0.01, 0.007, 0.005];
  let last = null;
  for (let k = 0; k < schedule.length; k++) {
    const pairs = matchPairs(cal, blobs, stars, schedule[k]);
    if (pairs.length < 5) break;
    const names = pairs.length >= 14 && k >= 2 ? PARAMS : PARAMS.slice(0, 4);
    const res = refine(cal, pairs, names);
    cal = res.cal;
    last = res;
  }
  const finalPairs = matchPairs(cal, blobs, stars, 0.006);
  if (!last || finalPairs.length < 6) {
    return { ok: false, reason: "no_match", matched: finalPairs.length, cal };
  }
  const fr = pinholeFrame(cal);
  const P = [0, 0];
  let ss = 0;
  for (const [b, s] of finalPairs) {
    pinholeProject(fr, s[0], s[1], s[2], P);
    ss += (P[0] - b.x) ** 2 + ((P[1] - b.y) / cal.aspect) ** 2;
  }
  return { ok: true, cal, matched: finalPairs.length, rms: Math.sqrt(ss / finalPairs.length) };
}
