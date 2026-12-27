/*
 * Markers for the Orbitarium card: directions from Home Assistant entities or fixed numbers,
 * for example where a telescope points.
 */

import { DEG, matVec, radecToVec, toEnu } from "./orbitarium-core.js?v=1.7.0b2";

const circle = (r, x = 0, y = 0) => `M${x + r} ${y}A${r} ${r} 0 1 1 ${x - r} ${y}A${r} ${r} 0 1 1 ${x + r} ${y}Z`;

// on a 24 x 24 grid, 0,0 is the marked position: lines, filled parts, default colour
// drawn four times as large in docs/orbitarium-markers.vectorcraft and .svg; a new entry here also shows up in the card editor
const SHAPES = {
  reticle: { color: "#ff5252", lines: `${circle(6.5)}M0 -11V-4M0 4V11M-11 0H-4M4 0H11` },
  target: { color: "#7fdcff", lines: circle(9.5) + circle(5), fill: circle(1.5) },
  frame: { color: "#ffd166", lines: "M-10 -3V-7H-6M6 -7H10V-3M10 3V7H6M-6 7H-10V3M-2.2 0H2.2M0 -2.2V2.2" },
  diamond: { color: "#b388ff", lines: "M0 -9.5L9.5 0L0 9.5L-9.5 0Z", fill: circle(1.8) },
  telescope: {
    color: "#ff9e80",
    lines: "M1.8 -1.2V11M1.8 2L-3.6 11M1.8 2L7.2 11",
    fill: "M-5.7 -1.9L4.2 -8.8L6.7 -5.1L-3.2 1.8ZM3.7 -9.4L6.6 -11.4L10 -6.5L7.1 -4.5ZM-5.1 -1L-7.6 0.8L-6.3 2.6L-3.8 0.9Z",
  },
  dish: {
    color: "#80cbc4",
    lines: "M-2 2L5 -5M6 -11A5.5 5.5 0 0 1 11 -6M-5 7.8L-7.5 11.3H0.5L-2 9",
    fill: `M-9 -5A11 11 0 0 0 5 9Z${circle(1.9, 5, -5)}`,
  },
  pin: { color: "#f48fb1", lines: "M0 0C-1.2 -3.2 -5 -5.4 -5 -9.5A5 5 0 1 1 5 -9.5C5 -5.4 1.2 -3.2 0 0Z", fill: circle(1.9, 0, -9.5) },
  park: {
    color: "#7dffb6",
    lines: "M-6 -9H6A3 3 0 0 1 9 -6V6A3 3 0 0 1 6 9H-6A3 3 0 0 1 -9 6V-6A3 3 0 0 1 -6 -9ZM-2.6 5V-5H0.8A3 3 0 0 1 0.8 1H-2.6",
  },
};
const HALO = "rgba(5,8,15,0.8)";

const entityField = (label) => ({ label, selector: { entity: { domain: ["sensor", "number", "input_number"] } } });

/** form field of the visual editor: a list with one dialog per marker */
export const MARKER_SELECTOR = {
  object: {
    multiple: true,
    label_field: "name",
    description_field: "shape",
    fields: {
      name: { label: "Name", required: true, selector: { text: {} } },
      azimuth: entityField("Azimuth"),
      altitude: entityField("Altitude"),
      ra: entityField("Right ascension (instead of azimuth and altitude)"),
      dec: entityField("Declination"),
      j2000: { label: "Right ascension and declination are J2000 (off: of date)", selector: { boolean: {} } },
      shape: { label: "Shape", selector: { select: { mode: "dropdown", options: Object.keys(SHAPES) } } },
      color: { label: "Colour (empty: colour of the shape)", selector: { color_rgb: {} } },
      size: { label: "Size in pixels (empty: 24)", selector: { number: { min: 12, max: 64, step: 2, mode: "box" } } },
    },
  },
};

/** 38.9, "38.9", "38° 55' 17\"", "18h 59m 40.3s" or "-5:30:00" as a number, otherwise NaN */
function parseAngle(value) {
  const text = String(value ?? "").trim();
  if (text && Number.isFinite(Number(text))) return Number(text);
  const m = /^([+-]?)(\d+(?:\.\d+)?)(?:[\s:°hd]+(\d+(?:\.\d+)?))?(?:[\s:'′m]+(\d+(?:\.\d+)?))?[\s°hd'′m"″s]*$/.exec(text.replace("−", "-"));
  if (!m) return NaN;
  return (m[1] === "-" ? -1 : 1) * (Number(m[2]) + Number(m[3] || 0) / 60 + Number(m[4] || 0) / 3600);
}

/** position value of a marker in degrees, NaN without a usable number */
function readDegrees(source, states, hours = false) {
  const entity = states[source];
  const value = entity ? entity.state : source;
  // right ascension is in hours, unless a degree sign says otherwise
  const factor = hours && !`${value}${entity?.attributes?.unit_of_measurement}`.includes("°") ? 15 : 1;
  return parseAngle(value) * factor;
}

/** direction of a marker as ENU unit vector, null while a value is missing */
function markerDirection(marker, states, obs, precession) {
  const az = readDegrees(marker.azimuth, states) * DEG;
  const alt = readDegrees(marker.altitude, states);
  if (Number.isFinite(az) && Math.abs(alt) <= 90) {
    const c = Math.cos(alt * DEG);
    return [Math.sin(az) * c, Math.cos(az) * c, Math.sin(alt * DEG)];
  }
  const ra = readDegrees(marker.ra, states, true) * DEG;
  const dec = readDegrees(marker.dec, states);
  if (!Number.isFinite(ra) || !(Math.abs(dec) <= 90)) return null;
  const v = radecToVec(ra, dec * DEG);
  return toEnu(obs, marker.j2000 ? matVec(precession, v) : v);
}

function drawSymbol(ctx, shape, color, size, x, y) {
  shape.linePath ||= new Path2D(shape.lines);
  shape.fillPath ||= new Path2D(shape.fill || "");
  ctx.save();
  ctx.translate(x, y);
  ctx.scale(size / 24, size / 24);
  ctx.lineCap = "round";
  ctx.lineJoin = "round";
  // dark edge, for the bright sky
  ctx.strokeStyle = HALO;
  ctx.lineWidth = 4.2;
  ctx.stroke(shape.linePath);
  ctx.stroke(shape.fillPath);
  ctx.strokeStyle = ctx.fillStyle = color;
  ctx.lineWidth = 1.8;
  ctx.stroke(shape.linePath);
  ctx.fill(shape.fillPath);
  ctx.restore();
}

/** name beside the symbol: the first place that is on the card and free of other markers */
function drawName(ctx, name, color, size, x, y, width, boxes) {
  const tw = ctx.measureText(name).width;
  const gap = size / 2 + 4;
  const places = [[x + gap, y], [x - gap - tw, y], [x - tw / 2, y + gap + 6], [x - tw / 2, y - gap - 6]];
  const box = ([px, py]) => [px - 2, py - 7, px + tw + 2, py + 7];
  const free = (b) => b[0] >= 0 && b[2] <= width && !boxes.some((o) => b[0] < o[2] && b[2] > o[0] && b[1] < o[3] && b[3] > o[1]);
  const place = places.find((p) => free(box(p))) || places[0];
  boxes.push(box(place));
  ctx.strokeStyle = HALO;
  ctx.fillStyle = color;
  ctx.strokeText(name, place[0], place[1]);
  ctx.fillText(name, place[0], place[1]);
}

/**
 * Draws the card option markers over the sky. project(e, n, u, out) returns false for
 * directions behind the camera, precession is the matrix from J2000 to the date.
 */
export function drawMarkers(ctx, markers, { states, obs, precession, project, ground, labels, width }) {
  if (!Array.isArray(markers)) return;
  const names = [];
  const boxes = [];
  ctx.save();
  for (const marker of markers) {
    const dir = marker && markerDirection(marker, states, obs, precession);
    const p = [0, 0];
    if (!dir || (ground && dir[2] < -0.01) || !project(dir[0], dir[1], dir[2], p)) continue;
    const shape = Object.hasOwn(SHAPES, marker.shape) ? SHAPES[marker.shape] : SHAPES.reticle;
    const size = Math.min(Math.max(Number(marker.size) || 24, 8), 200);
    // the canvas ignores a colour it does not know, then the one of the shape stays
    ctx.fillStyle = shape.color;
    if (marker.color) ctx.fillStyle = Array.isArray(marker.color) ? `rgb(${marker.color.join(",")})` : marker.color;
    const color = ctx.fillStyle;
    drawSymbol(ctx, shape, color, size, p[0], p[1]);
    boxes.push([p[0] - size / 2, p[1] - size / 2, p[0] + size / 2, p[1] + size / 2]);
    // no name at the edge for a symbol outside the picture
    if (labels && marker.name && p[0] >= 0 && p[0] <= width) names.push([String(marker.name), color, size, p[0], p[1]]);
  }
  ctx.font = "600 11px Roboto, system-ui, sans-serif";
  ctx.textAlign = "left";
  ctx.textBaseline = "middle";
  ctx.lineWidth = 3;
  ctx.lineJoin = "round";
  for (const [name, color, size, x, y] of names) drawName(ctx, name, color, size, x, y, width, boxes);
  ctx.restore();
}
