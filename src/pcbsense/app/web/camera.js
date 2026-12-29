// The mathematics of the 3D view. No drawing here, so tests/camera.test.mjs can check it.
//
// World: millimetres. x points right and y points up as you look at the top of the board, and z
// points out of the board towards you. KiCad's y points down, so it is turned over once.
// A matrix is a list of 16 numbers, one column after the other, as WebGL wants it.

export const LENS = 1 / Math.tan((32 * Math.PI) / 360) // the picture is 32 degrees high

export function times(a, b) {
  const out = new Array(16).fill(0)
  for (let col = 0; col < 4; col++) for (let row = 0; row < 4; row++) for (let k = 0; k < 4; k++) out[col * 4 + row] += a[k * 4 + row] * b[col * 4 + k]
  return out
}

const turnX = (a) => { const c = Math.cos(a), s = Math.sin(a); return [1, 0, 0, 0, 0, c, s, 0, 0, -s, c, 0, 0, 0, 0, 1] }
const turnZ = (a) => { const c = Math.cos(a), s = Math.sin(a); return [c, s, 0, 0, -s, c, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1] }
const move = (x, y, z) => [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, x, y, z, 1]

// eye: { turn, tilt, far, at: [x, y, z] }. Tilt 90 degrees looks straight down on the board, 0
// looks along it, and below 0 you see it from underneath. `far` is the distance to `at`.
export function cameraMatrix(eye, aspect) {
  const near = eye.far * 0.02, far = eye.far * 20
  const lens = [
    LENS / aspect, 0, 0, 0, 0, LENS, 0, 0,
    0, 0, (far + near) / (near - far), -1, 0, 0, (2 * far * near) / (near - far), 0,
  ]
  const look = times(turnX(eye.tilt - Math.PI / 2), turnZ(-eye.turn))
  return times(lens, times(move(0, 0, -eye.far), times(look, move(...eye.at.map((v) => -v)))))
}

// Where the eye itself is.
export function eyePoint({ turn, tilt, far, at }) {
  const flat = Math.cos(tilt) * far
  return [at[0] + Math.sin(turn) * flat, at[1] - Math.cos(turn) * flat, at[2] + Math.sin(tilt) * far]
}

// A point of the world on the screen, in pixels. depth is its distance; not above 0: behind you.
export function project(m, [x, y, z], width, height) {
  const [cx, cy, , w] = [0, 1, 2, 3].map((r) => m[r] * x + m[4 + r] * y + m[8 + r] * z + m[12 + r])
  return { x: (cx / w + 1) * width / 2, y: (1 - cy / w) * height / 2, depth: w }
}

// The way back: which point of the flat layer at height z lies under this pixel? Two equations
// for x and y, solved by Cramer's rule. null if you look along the layer or away from it.
export function onLayer(m, px, py, z, width, height) {
  const sx = (2 * px) / width - 1, sy = 1 - (2 * py) / height
  const row = (r, s) => [m[r] - s * m[3], m[4 + r] - s * m[7], -(m[8 + r] - s * m[11]) * z - (m[12 + r] - s * m[15])]
  const [a, b, e] = row(0, sx), [c, d, f] = row(1, sy)
  const det = a * d - b * c
  if (Math.abs(det) < 1e-12) return null
  const x = (e * d - b * f) / det, y = (a * f - e * c) / det
  return project(m, [x, y, z], width, height).depth > 0 ? [x, y] : null
}

// Height of each layer. apart = 0: as they really are. apart = 1: `gap` millimetres between them.
export function layerHeights(depths, apart, gap) {
  const middle = (depths.length - 1) / 2, half = depths.at(-1) / 2
  return depths.map((depth, i) => (1 - apart) * (half - depth) + apart * (middle - i) * gap)
}

// Distance from which all these points fit on the screen, by halving the interval again and again.
export function fitDistance(eye, points, width, height, edge = 0.82) {
  let near = 0.1, far = 1e5
  for (let i = 0; i < 50; i++) {
    const middle = Math.sqrt(near * far), m = cameraMatrix({ ...eye, far: middle }, width / height)
    const fits = points.every((p) => {
      const q = project(m, p, width, height)
      return q.depth > middle * 0.02 && Math.abs(q.x / width - 0.5) < edge / 2 && Math.abs(q.y / height - 0.5) < edge / 2
    })
    if (fits) far = middle; else near = middle
  }
  return far
}

// A polyline as x, y, x, y ...: its length up to each point, and the point at any length.
export function measured(p) {
  const at = [0]
  for (let i = 2; i < p.length; i += 2) at.push(at.at(-1) + Math.hypot(p[i] - p[i - 2], p[i + 1] - p[i - 1]))
  const length = at.at(-1)
  const point = (d) => {
    d = Math.min(Math.max(d, 0), length)
    let i = at.findIndex((a, k) => k > 0 && a >= d)
    if (i < 1) i = 1
    const t = (d - at[i - 1]) / (at[i] - at[i - 1] || 1), k = 2 * i
    return [p[k - 2] + (p[k] - p[k - 2]) * t, p[k - 1] + (p[k + 1] - p[k - 1]) * t]
  }
  const part = (from, to) => [point(from), ...at.flatMap((a, i) => (a > from && a < to ? [[p[2 * i], p[2 * i + 1]]] : [])), point(to)]
  return { length, point, part }
}

// How far along the return path the current is, when the signal is `d` along its track. Both ways
// share their points, except where the return path goes around a gap.
export function beneath(signal, back) {
  const out = measured(signal), way = measured(back)
  const pairs = [[0, 0]]
  let from = 0
  for (let i = 0, gone = 0; i < back.length; i += 2) {
    const [x, y] = [back[i], back[i + 1]]
    if (i) gone += Math.hypot(x - back[i - 2], y - back[i - 1])
    for (let k = 2, at = 0; k < signal.length; k += 2) {
      const [ax, ay, bx, by] = [signal[k - 2], signal[k - 1], signal[k], signal[k + 1]]
      const size = Math.hypot(bx - ax, by - ay), t = ((x - ax) * (bx - ax) + (y - ay) * (by - ay)) / (size * size || 1)
      const on = t > -0.001 && t < 1.001 && Math.hypot(x - ax - t * (bx - ax), y - ay - t * (by - ay)) < 0.02
      if (on && at + t * size >= from - 0.02) { from = Math.max(from, at + t * size); pairs.push([from, gone]); break }
      at += size
    }
  }
  pairs.push([out.length, way.length])
  return (d) => {
    const i = Math.max(1, pairs.findIndex(([a]) => a >= d)), [a, p] = pairs[i - 1], [b, q] = pairs[i]
    return b - a < 1e-9 ? q : p + ((q - p) * (Math.min(d, b) - a)) / (b - a)
  }
}
