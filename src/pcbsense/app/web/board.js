// Draws the board, and lets you move it, zoom it and pick a track.
const NS = "http://www.w3.org/2000/svg"
export const calm = matchMedia("(prefers-reduced-motion: reduce)")

export const make = (tag, attributes, parent) => {
  const node = document.createElementNS(NS, tag)
  for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value)
  parent?.append(node)
  return node
}
const line = (p, from = 0) => {
  let text = `M${p[from]} ${p[from + 1]}`
  for (let i = from + 2; i < p.length; i += 2) text += `L${p[i]} ${p[i + 1]}`
  return text
}
const rings = (list, from = 0) => list.map((ring) => line(ring, from) + "Z").join("")

function distance(px, py, ax, ay, bx, by) {
  const dx = bx - ax, dy = by - ay
  const t = Math.max(0, Math.min(1, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy || 1)))
  return Math.hypot(px - ax - t * dx, py - ay - t * dy)
}

// The track of this layer that is closest to a point, if one is within reach.
export function nearestTrack(layer, nets, x, y, reach) {
  let best = null
  const middle = (t, i) => { // the place on the track's centre line that is next to x, y
    const dx = t[i + 2] - t[i], dy = t[i + 3] - t[i + 1]
    const s = Math.max(0, Math.min(1, ((x - t[i]) * dx + (y - t[i + 1]) * dy) / (dx * dx + dy * dy || 1)))
    return [t[i] + s * dx, t[i + 1] + s * dy]
  }
  for (const t of layer.tracks) {
    if (nets[t[0]].kind === "ground") continue
    for (let i = 2; i + 3 < t.length; i += 2) {
      const d = Math.max(0, distance(x, y, t[i], t[i + 1], t[i + 2], t[i + 3]) - t[1] / 2)
      if (d < reach) { reach = d || 1e-9; best = { net: nets[t[0]].name, distance: d, at: middle(t, i) } }
    }
  }
  return best
}

// Gerber files only: the copper area without a name at a point. Holes in it do not count.
export function areaAt(layer, nets, x, y) {
  for (const [net, place, rings] of layer.unnamed) {
    let inside = false
    for (const p of rings) {
      for (let i = 0, j = p.length - 2; i < p.length; j = i, i += 2) {
        if (p[i + 1] > y !== p[j + 1] > y && x < ((p[j] - p[i]) * (y - p[i + 1])) / (p[j + 1] - p[i + 1]) + p[i]) inside = !inside
      }
    }
    if (inside) return { net: nets[net].name, layer: layer.name, place, area: true }
  }
  return null
}

// Tracks on the planes that lie close to a gap or to the way around it.
export function blockers(scene, finding) {
  const near = new Map()
  const points = [...finding.gap_paths, ...finding.return_paths].flat()
  for (const layer of scene.layers) {
    if (!finding.reference_layers.includes(layer.name)) continue
    for (const t of layer.tracks) {
      const net = scene.nets[t[0]]
      if (net.kind === "ground") continue
      let d = Infinity
      for (const [x, y] of points) for (let i = 2; i + 3 < t.length; i += 2) d = Math.min(d, distance(x, y, t[i], t[i + 1], t[i + 2], t[i + 3]))
      const key = JSON.stringify([net.name, layer.name])
      if (d < 1.5 && d < (near.get(key) ?? Infinity)) near.set(key, d)
    }
  }
  return [...near].sort((a, b) => a[1] - b[1]).slice(0, 6).map(([key]) => JSON.parse(key))
}

// The dot for the signal, and three little feet for its return current.
export const signalSpark = (parent) => make("circle", { class: "spark", r: 1 }, parent)
export const walkers = (parent) => [0, 1, 2].map(() => {
  const g = make("g", { class: "walker" }, parent)
  make("path", { class: "legs", d: "M-3 6v6M3 6v6" }, g)
  make("circle", { r: 8 }, g)
  make("path", { class: "eyes", d: "M-3 -1.5v.01M3 -1.5v.01" }, g)
  return g
})

export class BoardView {
  constructor(svg, { onPick, onFinding }) {
    this.svg = svg
    this.onPick = onPick
    this.onFinding = onFinding
    this.view = [0, 0, 100, 100]
    this.run = 0
    this.#listen()
    new ResizeObserver(() => this.#place()).observe(svg)
  }

  // scene: drawing data. layer: the signal layer. below: names of the planes under or over it.
  draw(data, layer, below) {
    this.stop()
    this.data = data
    this.layer = layer
    this.below = below
    const { scene } = data
    const at = Object.fromEntries(scene.layers.map((l) => [l.name, l]))
    const fast = new Set(data.nets.filter((n) => n.fast).map((n) => n.name))
    this.svg.replaceChildren()
    const root = this.root = make("g", {}, this.svg)
    make("path", { class: "outline", d: rings(scene.outline), "fill-rule": "evenodd" }, root)
    for (const name of below) {
      this.#unnamed(at[name], root)
      make("path", { class: "ground", d: rings(at[name].ground), "fill-rule": "evenodd" }, root)
      make("path", { class: "power", d: rings(at[name].power), "fill-rule": "evenodd" }, root)
      this.#tracks(at[name], (net) => net.kind !== "ground", "other", root)
    }
    const top = at[layer]
    if (!below.length) {
      this.#unnamed(top, root)
      make("path", { class: "ground", d: rings(top.ground), "fill-rule": "evenodd" }, root)
    }
    this.#tracks(top, (net) => !fast.has(net.name), "slow", root)
    const pads = [top, ...below.map((name) => at[name])].flatMap((l) => l.pads)
    make("path", { class: "pad", d: rings(pads, 1) }, root)
    let vias = ""
    for (const [, x, y, size] of top.vias) vias += `M${x - size / 2} ${y}a${size / 2} ${size / 2} 0 1 0 ${size} 0a${size / 2} ${size / 2} 0 1 0 ${-size} 0`
    if (vias) make("path", { class: "pad", d: vias }, root)
    this.#tracks(top, (net) => fast.has(net.name), "fast", root)
    this.picked = make("g", { class: "picked" }, root)
    this.marks = make("g", {}, root)
    this.moving = make("g", { class: "moving" }, root)
    this.findings = data.results.flatMap((r) => r.findings)
    this.findings.forEach((f, i) => {
      if (f.layer !== layer) return
      for (const path of f.gap_paths) make("path", { class: f.severity === "info" ? "note" : "gap", d: line(path.flat()) }, this.marks)
      if (f.x === null) return
      const mark = make("g", { class: `mark ${f.severity}`, "data-finding": i, "data-x": f.x, "data-y": f.y }, this.marks)
      make("circle", { r: 13 }, mark)
      make("text", { dy: ".35em" }, mark).textContent = i + 1
    })
    this.#place()
  }

  #unnamed(layer, parent) {
    for (const [, , area] of layer.unnamed) make("path", { class: "unnamed", d: rings(area), "fill-rule": "evenodd" }, parent)
  }

  #tracks(layer, wanted, css, parent) {
    const byWidth = new Map()
    for (const track of layer.tracks) {
      if (wanted(this.data.scene.nets[track[0]])) byWidth.set(track[1], (byWidth.get(track[1]) ?? "") + line(track, 2))
    }
    for (const [width, d] of byWidth) make("path", { class: css, d, "stroke-width": width }, parent)
  }

  // ---- where we are looking
  fit() {
    const [x1, y1, x2, y2] = this.data.scene.bounds ?? [0, 0, 100, 100]
    const edge = Math.max(x2 - x1, y2 - y1) * 0.05
    this.show(x1 - edge, y1 - edge, x2 + edge, y2 + edge)
  }

  show(x1, y1, x2, y2) {
    const w = x2 - x1, h = y2 - y1
    this.#moveTo([x1, y1 - h * 0.1, w, h * 1.1]) // room for the name at the top
  }

  focus(finding) {
    const points = [...finding.gap_paths, ...finding.return_paths].flat()
    if (!points.length) return this.fit()
    const xs = points.map((p) => p[0]), ys = points.map((p) => p[1])
    const edge = 5
    this.show(Math.min(...xs) - edge, Math.min(...ys) - edge, Math.max(...xs) + edge, Math.max(...ys) + edge)
  }

  zoom(factor, x = 0.5, y = 0.5) {
    if (!factor) return this.fit()
    const [vx, vy, vw, vh] = this.#shown()
    const w = Math.min(Math.max(vw / factor, 1), 3000), h = (w * vh) / vw
    this.#set([vx + (vw - w) * x, vy + (vh - h) * y, w, h])
  }

  #moveTo(goal) {
    cancelAnimationFrame(this.gliding)
    if (calm.matches || !this.ready) { this.ready = true; return this.#set(goal) }
    const from = this.#shown(), start = performance.now()
    const box = this.svg.getBoundingClientRect(), wide = box.width / box.height
    if (goal[2] / goal[3] < wide) { const w = goal[3] * wide; goal = [goal[0] - (w - goal[2]) / 2, goal[1], w, goal[3]] }
    else { const h = goal[2] / wide; goal = [goal[0], goal[1] - (h - goal[3]) / 2, goal[2], h] }
    const step = (now) => {
      const t = Math.min(1, (now - start) / 450), s = t * t * (3 - 2 * t)
      this.#set(from.map((v, i) => v + (goal[i] - v) * s))
      if (t < 1) this.gliding = requestAnimationFrame(step)
    }
    this.gliding = requestAnimationFrame(step)
  }

  #set(view) {
    this.view = view
    this.svg.setAttribute("viewBox", view.map((v) => v.toFixed(3)).join(" "))
    this.#place()
  }

  // The part of the board that is really on screen: the window is wider or taller than viewBox.
  #shown() {
    const box = this.svg.getBoundingClientRect(), [x, y, w, h] = this.view
    const scale = Math.max(w / box.width, h / box.height)
    return [x - (box.width * scale - w) / 2, y - (box.height * scale - h) / 2, box.width * scale, box.height * scale]
  }

  get #mmPerPixel() { return this.#shown()[2] / this.svg.getBoundingClientRect().width }

  // Numbers and little feet keep their size on screen, however far you zoom.
  #place() {
    if (!this.marks) return
    const s = this.#mmPerPixel
    if (!Number.isFinite(s) || s <= 0) return
    this.svg.style.setProperty("--px", `${s}px`)
    for (const mark of this.marks.querySelectorAll(".mark")) {
      const { x, y } = mark.dataset
      mark.setAttribute("transform", `translate(${+x + 20 * s} ${+y - 20 * s}) scale(${s})`)
    }
  }

  // ---- mouse, fingers, keys
  #listen() {
    const { svg } = this
    const fingers = new Map()
    let moved = 0
    const place = (e) => { const b = svg.getBoundingClientRect(); return [(e.clientX - b.left) / b.width, (e.clientY - b.top) / b.height] }
    svg.addEventListener("wheel", (e) => { e.preventDefault(); this.zoom(Math.exp(-e.deltaY * 0.0015), ...place(e)) }, { passive: false })
    svg.addEventListener("pointerdown", (e) => {
      if (!fingers.size) moved = 0
      fingers.set(e.pointerId, e)
      cancelAnimationFrame(this.gliding)
    })
    svg.addEventListener("pointermove", (e) => {
      const before = fingers.get(e.pointerId)
      if (!before) return
      const others = [...fingers.values()].filter((f) => f.pointerId !== e.pointerId)
      moved += Math.hypot(e.clientX - before.clientX, e.clientY - before.clientY)
      if (moved > 5 && !svg.hasPointerCapture(e.pointerId)) svg.setPointerCapture(e.pointerId)
      if (others.length) {
        const [o] = others
        const gap = (f) => Math.hypot(f.clientX - o.clientX, f.clientY - o.clientY)
        this.zoom(gap(e) / (gap(before) || 1), ...place({ clientX: (e.clientX + o.clientX) / 2, clientY: (e.clientY + o.clientY) / 2 }))
      } else if (moved > 5) {
        const s = this.#mmPerPixel, [x, y, w, h] = this.view
        this.#set([x - (e.clientX - before.clientX) * s, y - (e.clientY - before.clientY) * s, w, h])
      }
      fingers.set(e.pointerId, e)
    })
    const up = (e) => {
      const tapped = fingers.delete(e.pointerId) && !fingers.size && moved <= 5 && e.type === "pointerup"
      if (!tapped) return
      const mark = e.target.closest(".mark")
      if (mark) return this.onFinding(+mark.dataset.finding)
      const [px, py] = place(e), [x, y, w, h] = this.#shown()
      this.onPick(this.#nearest(x + px * w, y + py * h, 14 * this.#mmPerPixel))
    }
    svg.addEventListener("pointerup", up)
    svg.addEventListener("pointercancel", up)
    svg.addEventListener("keydown", (e) => {
      const [x, y, w, h] = this.view, by = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key]
      if (by) this.#set([x + by[0] * w * 0.12, y + by[1] * h * 0.12, w, h])
      else if (e.key === "+" || e.key === "=") this.zoom(1.4)
      else if (e.key === "-") this.zoom(1 / 1.4)
      else if (e.key === "0") this.fit()
      else return
      e.preventDefault()
    })
  }

  #nearest(x, y, reach) {
    const { scene } = this.data
    let best = null, least = reach
    for (const layer of scene.layers) {
      if (layer.name !== this.layer && !this.below.includes(layer.name)) continue
      const hit = nearestTrack(layer, scene.nets, x, y, reach)
      if (!hit) continue
      const d = hit.distance + (layer.name === this.layer ? 0 : reach * 0.15) // the upper track wins a tie
      if (d < least) { least = d; best = { net: hit.net, layer: layer.name, at: hit.at } }
    }
    for (const name of this.below.length ? this.below : [this.layer]) {
      best ??= areaAt(scene.layers.find((l) => l.name === name), scene.nets, x, y)
    }
    return best
  }

  pick(net, layerName) {
    this.picked.replaceChildren()
    if (!net) return
    const layer = this.data.scene.layers.find((l) => l.name === layerName)
    const d = layer.tracks.filter((t) => this.data.scene.nets[t[0]].name === net).map((t) => line(t, 2)).join("")
      + layer.unnamed.filter(([n]) => this.data.scene.nets[n].name === net).map(([, , area]) => rings(area)).join("")
    if (d) make("path", { d }, this.picked)
  }

  // ---- the signal goes out, its return current comes back
  stop() {
    this.run++
    this.moving?.replaceChildren()
    this.svg.classList.remove("playing")
  }

  async send(route) {
    this.stop()
    const run = this.run
    this.svg.classList.add("playing")
    const out = make("path", { class: "way-out", d: line(route.signal) }, this.moving)
    const back = make("path", { class: "way-back", d: line(route.return) }, this.moving)
    const outLength = out.getTotalLength(), backLength = back.getTotalLength()
    if (calm.matches) return true
    const spark = signalSpark(this.moving), feet = walkers(this.moving)
    const speed = outLength / 2600 // mm per ms
    const start = performance.now()
    return new Promise((done) => {
      const step = (now) => {
        if (run !== this.run) return done(false)
        const s = this.#mmPerPixel, gone = (now - start) * speed
        const head = Math.min(gone, outLength), p = out.getPointAtLength(head)
        spark.setAttribute("transform", `translate(${p.x} ${p.y}) scale(${9 * s})`)
        out.style.strokeDasharray = `${head} ${outLength}`
        // The return current flows the other way, close under the signal.
        const total = backLength + 60 * s, far = Math.min(gone * 0.9, total)
        back.style.strokeDasharray = `0 ${Math.max(0, backLength - far)} ${backLength}`
        feet.forEach((walker, i) => {
          const along = far - i * 26 * s
          const q = back.getPointAtLength(Math.max(0, backLength - Math.max(0, along)))
          const hop = Math.abs(Math.sin(now / 90 + i)) * 3
          walker.setAttribute("transform", `translate(${q.x} ${q.y}) scale(${s}) translate(0 ${-hop})`)
          walker.style.visibility = along < 0 || along > backLength ? "hidden" : "visible"
        })
        if (gone >= outLength) spark.style.visibility = "hidden"
        if (far < total) requestAnimationFrame(step)
        else { back.style.strokeDasharray = ""; done(true) }
      }
      requestAnimationFrame(step)
    })
  }
}
