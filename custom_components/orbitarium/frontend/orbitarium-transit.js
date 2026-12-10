/*
 * Orbitarium transit map: a local map around home with the strip from which
 * a satellite is seen crossing the Sun or the Moon.
 */

const DEG = Math.PI / 180;
const KM_PER_DEG = 111.32;
const COLORS = { sun: "255,207,107", moon: "200,214,255" };
const GOLD = "#d4af37";

/** transits from the Orbitarium transit sensors in hass.states */
export function transitEvents(hass) {
  const out = [];
  if (!hass || !hass.states) return out;
  for (const st of Object.values(hass.states)) {
    const a = st && st.attributes;
    if (!a || a.norad_id === undefined || a.transit_radius_km === undefined || !a.transit_time) continue;
    const time = Date.parse(a.transit_time);
    const lat = Number(a.latitude);
    const lon = Number(a.longitude);
    if (!Number.isFinite(time) || !Number.isFinite(lat) || !Number.isFinite(lon)) continue;
    const track = Array.isArray(a.track)
      ? a.track.map((p) => (Array.isArray(p) ? p.map(Number) : null)).filter((p) => p && p.length === 3 && p.every(Number.isFinite))
      : [];
    out.push({
      norad: Number(a.norad_id),
      name: String(a.satellite || a.norad_id).replace(/\s*\(.*\)\s*$/, ""),
      body: a.body === "sun" ? "sun" : "moon",
      time,
      lat,
      lon,
      distance: Number(a.distance_km) || 0,
      direction: String(a.direction || ""),
      width: Number(a.path_width_km) || 0,
      inPath: a.in_path === true,
      duration: Number(a.duration_seconds) || 0,
      satEl: Number(a.satellite_elevation) || 0,
      bodyEl: Number(a.body_elevation) || 0,
      range: Number(a.range_km) || 0,
      illum: a.moon_illumination === null || a.moon_illumination === undefined ? null : Number(a.moon_illumination),
      track,
      upcoming: Array.isArray(a.upcoming) ? a.upcoming : [],
      radius: Number(a.transit_radius_km) || 0,
    });
  }
  out.sort((x, y) => x.time - y.time);
  return out;
}

/** view that shows home and the closest point of the strip */
export function transitView(ev, home) {
  const clat = (ev.lat + home.lat) / 2;
  const clon = (ev.lon + home.lon) / 2;
  const span = Math.max(30, ev.distance * 1.6 + ev.width * 3);
  return { mode: "transit", clat, clon, span, kmpp: null, event: ev.norad, eventTime: ev.time };
}

function niceStep(kmpp) {
  const steps = [0.5, 1, 2, 5, 10, 20, 50, 100, 200, 500];
  for (const s of steps) if (s / kmpp >= 70) return s;
  return 1000;
}

/** draw the map; returns the km-per-pixel used */
export function drawTransitMap(ctx, w, h, view, ev, home, land, label) {
  if (!view.kmpp) view.kmpp = view.span / Math.min(w, h);
  const kmpp = view.kmpp;
  const cosc = Math.cos(view.clat * DEG);
  const X = (lon) => w / 2 + (((lon - view.clon + 540) % 360) - 180) * cosc * KM_PER_DEG / kmpp;
  const Y = (lat) => h / 2 - (lat - view.clat) * KM_PER_DEG / kmpp;
  const rgb = COLORS[ev.body];

  ctx.fillStyle = "#060a14";
  ctx.fillRect(0, 0, w, h);

  // land outlines (Natural Earth 1:110m) are only accurate to several km:
  // drawn when zoomed out far enough that this does not mislead
  if (land && land.length && kmpp >= 1.5) {
    ctx.fillStyle = "rgba(70,105,80,0.32)";
    ctx.strokeStyle = "rgba(150,200,160,0.45)";
    ctx.lineWidth = 1;
    for (const rings of land) {
      ctx.beginPath();
      for (const v of rings) {
        const n = v.length / 3;
        for (let k = 0; k < n; k++) {
          const lat = Math.asin(Math.max(-1, Math.min(1, v[k * 3 + 2]))) / DEG;
          const lon = Math.atan2(v[k * 3 + 1], v[k * 3]) / DEG;
          if (k === 0) ctx.moveTo(X(lon), Y(lat));
          else ctx.lineTo(X(lon), Y(lat));
        }
        ctx.closePath();
      }
      ctx.fill("evenodd");
      ctx.stroke();
    }
  }

  // grid
  const step = niceStep(kmpp);
  ctx.strokeStyle = "rgba(160,190,230,0.08)";
  ctx.lineWidth = 1;
  ctx.beginPath();
  const pxStep = step / kmpp;
  for (let x = (w / 2) % pxStep; x < w; x += pxStep) {
    ctx.moveTo(x, 0);
    ctx.lineTo(x, h);
  }
  for (let y = (h / 2) % pxStep; y < h; y += pxStep) {
    ctx.moveTo(0, y);
    ctx.lineTo(w, y);
  }
  ctx.stroke();

  // visibility strip and centreline
  const pts = ev.track.length ? ev.track : [[0, ev.lat, ev.lon]];
  ctx.save();
  ctx.lineJoin = "round";
  ctx.lineCap = "butt";
  ctx.strokeStyle = `rgba(${rgb},0.22)`;
  ctx.lineWidth = Math.max(3, ev.width / kmpp);
  ctx.beginPath();
  pts.forEach((p, i) => (i ? ctx.lineTo(X(p[2]), Y(p[1])) : ctx.moveTo(X(p[2]), Y(p[1]))));
  ctx.stroke();
  ctx.strokeStyle = `rgba(${rgb},0.95)`;
  ctx.lineWidth = 1.6;
  ctx.beginPath();
  pts.forEach((p, i) => (i ? ctx.lineTo(X(p[2]), Y(p[1])) : ctx.moveTo(X(p[2]), Y(p[1]))));
  ctx.stroke();
  // direction of travel
  if (pts.length >= 2) {
    const a = pts[pts.length - 2];
    const b = pts[pts.length - 1];
    const ang = Math.atan2(Y(b[1]) - Y(a[1]), X(b[2]) - X(a[2]));
    const bx = X(b[2]);
    const by = Y(b[1]);
    ctx.fillStyle = `rgba(${rgb},0.95)`;
    ctx.beginPath();
    ctx.moveTo(bx + Math.cos(ang) * 9, by + Math.sin(ang) * 9);
    ctx.lineTo(bx + Math.cos(ang + 2.5) * 9, by + Math.sin(ang + 2.5) * 9);
    ctx.lineTo(bx + Math.cos(ang - 2.5) * 9, by + Math.sin(ang - 2.5) * 9);
    ctx.closePath();
    ctx.fill();
  }
  ctx.restore();

  // closest point, distance line and home
  const cx = X(ev.lon);
  const cy = Y(ev.lat);
  const hx = X(home.lon);
  const hy = Y(home.lat);
  ctx.save();
  ctx.setLineDash([4, 5]);
  ctx.strokeStyle = "rgba(236,228,200,0.6)";
  ctx.lineWidth = 1.2;
  ctx.beginPath();
  ctx.moveTo(hx, hy);
  ctx.lineTo(cx, cy);
  ctx.stroke();
  ctx.restore();

  ctx.fillStyle = `rgb(${rgb})`;
  ctx.beginPath();
  ctx.arc(cx, cy, 4.5, 0, Math.PI * 2);
  ctx.fill();

  ctx.strokeStyle = GOLD;
  ctx.lineWidth = 1.6;
  ctx.beginPath();
  ctx.arc(hx, hy, 7, 0, Math.PI * 2);
  ctx.stroke();
  ctx.fillStyle = GOLD;
  ctx.beginPath();
  ctx.arc(hx, hy, 2.6, 0, Math.PI * 2);
  ctx.fill();

  const text = (s, x, y, align, color) => {
    ctx.font = "600 11px Roboto, system-ui, sans-serif";
    ctx.textAlign = align;
    ctx.textBaseline = "middle";
    ctx.lineWidth = 3;
    ctx.strokeStyle = "rgba(5,8,16,0.9)";
    ctx.strokeText(s, x, y);
    ctx.fillStyle = color;
    ctx.fillText(s, x, y);
  };
  text("Home", hx + 11, hy, "left", "#ffe9a8");
  const mx = (hx + cx) / 2;
  const my = (hy + cy) / 2;
  if (Math.hypot(cx - hx, cy - hy) > 60) text(label.distance, mx + 8, my - 10, "left", "#ece4c8");
  text(label.closest, cx + 10, cy - 12, cx > w * 0.7 ? "right" : "left", `rgb(${rgb})`);

  // scale bar (top right, below the north arrow) and north
  const barPx = step / kmpp;
  const bx1 = w - 14;
  const bx0 = bx1 - barPx;
  const by = 86;
  ctx.strokeStyle = "#ece4c8";
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.moveTo(bx0, by);
  ctx.lineTo(bx1, by);
  ctx.moveTo(bx0, by - 4);
  ctx.lineTo(bx0, by + 4);
  ctx.moveTo(bx1, by - 4);
  ctx.lineTo(bx1, by + 4);
  ctx.stroke();
  text(`${step} km`, (bx0 + bx1) / 2, by + 13, "center", "#ece4c8");
  ctx.fillStyle = GOLD;
  ctx.beginPath();
  ctx.moveTo(w - 22, 46);
  ctx.lineTo(w - 28, 62);
  ctx.lineTo(w - 22, 58);
  ctx.lineTo(w - 16, 62);
  ctx.closePath();
  ctx.fill();
  text("N", w - 22, 36, "center", GOLD);
  return kmpp;
}
