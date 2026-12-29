// The board in 3D, drawn with WebGL 2. The layers can be pulled apart to see what lies between.
//
// The layers are flat and parallel. So it is enough to draw them one after the other, the far
// ones first, and near ones simply cover them (the "painter's algorithm"). Numbers, names and the
// moving current lie on top as SVG, because text is hard to draw in WebGL.
import { areaAt, calm, make, nearestTrack, signalSpark, walkers } from "./board.js"
import { LENS, beneath, cameraMatrix, eyePoint, fitDistance, layerHeights, measured, onLayer, project } from "./camera.js"

const hex = (text) => [1, 3, 5].map((i) => parseInt(text.slice(i, i + 2), 16) / 255)
// The same colours as in the flat view. The number of a colour is its place in this list.
const NAMES = ["ground", "power", "other", "fast", "lead", "hole", "gap", "note", "picked", "edge"]
const COLOURS = new Float32Array(["#2a68a6", "#7a5b1d", "#aab3ba", "#f2b632", "#c5cccd", "#061a30", "#ff5a4a", "#8fd0ff", "#f6f5ee", "#4d7ba8"].flatMap(hex))
const colour = Object.fromEntries(NAMES.map((name, i) => [name, i]))
const MASK = hex("#0d3259"), PART = hex("#3a4653"), UNNAMED = hex("#5d7184")

// ---- small programs for the graphics chip
const HEAD = "#version 300 es\nprecision highp float; uniform mat4 view; uniform float z;"
const SHADERS = {
  // A flat shape on one layer.
  flat: ["in vec2 a; void main() { gl_Position = view * vec4(a, z, 1.); }",
    "uniform vec4 tint; out vec4 c; void main() { c = tint; }"],
  // A piece of track: one stencil shape, stretched from a to b, with round ends. `thin` is the
  // least width in pixels, so that nothing vanishes when you zoom out.
  track: [`in vec3 shape; in vec4 ends; in vec2 kind; uniform float pixel, thin; uniform vec3 paint[10]; out vec3 tint;
    void main() {
      vec2 a = ends.xy, b = ends.zw, along = b - a;
      float size = length(along); along = size > 0. ? along / size : vec2(1., 0.);
      vec2 at = mix(a, b, shape.x);
      float r = max(kind.x, thin * .5 * pixel * (view * vec4(at, z, 1.)).w);
      gl_Position = view * vec4(at + r * (shape.y * along + shape.z * vec2(-along.y, along.x)), z, 1.);
      tint = paint[int(kind.y)];
    }`, "in vec3 tint; uniform float shine; out vec4 c; void main() { c = vec4(tint, shine); }"],
  // The copper tube in a hole, from height z to height top.
  tube: [`in vec3 shape; in vec4 hole; uniform float top; uniform vec3 paint[10]; out vec3 tint;
    void main() {
      gl_Position = view * vec4(hole.xy + shape.xy * hole.z, mix(z, top, shape.z), 1.);
      tint = paint[int(hole.w)] * (.62 + .38 * dot(shape.xy, vec2(-.6, .8)));
    }`, "in vec3 tint; out vec4 c; void main() { c = vec4(tint, 1.); }"],
  // Walls and boxes: x, y, height, and which way the surface looks.
  block: [`in vec3 a; in vec3 face; uniform float tall; uniform vec3 light; out float bright;
    void main() { gl_Position = view * vec4(a.xy, z + a.z * tall, 1.); bright = .6 + .4 * dot(face, light); }`,
    "in float bright; uniform vec4 tint; out vec4 c; void main() { c = vec4(tint.rgb * bright, tint.a); }"],
}
const ROUND = 8 // corners of half a circle

export class SolidView {
  // box: the element that holds the canvas and the SVG.
  constructor(box, { onPick, onFinding, onLost }) {
    this.box = box
    this.canvas = box.querySelector("canvas")
    this.over = box.querySelector("svg")
    Object.assign(this, { onPick, onFinding })
    this.eye = { turn: -0.5, tilt: 0.85, far: 100, at: [0, 0, 0] }
    this.apart = 0
    this.parts = true
    this.all = true
    this.run = 0
    this.gl = this.canvas.getContext("webgl2", { antialias: true, stencil: true, alpha: false })
    if (!this.gl) return
    try { this.#start() } catch (error) { console.error(error); this.gl = null; return }
    this.canvas.addEventListener("webglcontextlost", (e) => { e.preventDefault(); this.lost = true; onLost?.() })
    this.canvas.addEventListener("webglcontextrestored", () => {
      this.lost = false
      this.old = this.arrays = null // they went with the old context
      this.#start()
      if (this.data) { this.#load(); this.#marks() }
    })
    this.#listen()
    new ResizeObserver(() => this.ask()).observe(box)
  }

  #start() {
    const { gl } = this
    this.programs = {}
    for (const [name, [corner, pixel]] of Object.entries(SHADERS)) {
      const program = gl.createProgram()
      for (const [kind, text] of [[gl.VERTEX_SHADER, HEAD + corner], [gl.FRAGMENT_SHADER, "#version 300 es\nprecision highp float;" + pixel]]) {
        const shader = gl.createShader(kind)
        gl.shaderSource(shader, text)
        gl.compileShader(shader)
        gl.attachShader(program, shader)
      }
      gl.linkProgram(program)
      if (!gl.getProgramParameter(program, gl.LINK_STATUS) && !gl.isContextLost()) throw new Error(gl.getProgramInfoLog(program))
      const places = {}
      for (let i = 0; i < gl.getProgramParameter(program, gl.ACTIVE_UNIFORMS); i++) {
        const { name: key } = gl.getActiveUniform(program, i)
        places[key.replace("[0]", "")] = gl.getUniformLocation(program, key)
      }
      this.programs[name] = { program, places }
    }
    // Half a circle around the start, half a circle around the end: a rounded bar.
    const bar = [], ring = []
    for (let i = 0; i <= ROUND; i++) {
      const t = (Math.PI * i) / ROUND
      bar.push(0, -Math.sin(t), Math.cos(t), 1, Math.sin(t), Math.cos(t))
    }
    for (let i = 0; i <= 2 * ROUND; i++) {
      const t = (Math.PI * i) / ROUND
      ring.push(Math.cos(t), Math.sin(t), 0, Math.cos(t), Math.sin(t), 1)
    }
    this.bar = this.#buffer(bar)
    this.ring = this.#buffer(ring)
    gl.enable(gl.BLEND)
    gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA)
    gl.depthFunc(gl.LEQUAL)
  }

  #buffer(numbers) {
    const { gl } = this, buffer = gl.createBuffer()
    gl.bindBuffer(gl.ARRAY_BUFFER, buffer)
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(numbers), gl.STATIC_DRAW)
    return buffer
  }

  // attributes: [name, size, buffer, stride, offset, once per shape?] with sizes in numbers
  #mesh(program, attributes, count, copies = 0) {
    const { gl } = this, array = gl.createVertexArray()
    gl.bindVertexArray(array)
    for (const [name, size, buffer, stride, offset, once] of attributes) {
      const place = gl.getAttribLocation(this.programs[program].program, name)
      gl.bindBuffer(gl.ARRAY_BUFFER, buffer)
      gl.enableVertexAttribArray(place)
      gl.vertexAttribPointer(place, size, gl.FLOAT, false, stride * 4, offset * 4)
      if (once) gl.vertexAttribDivisor(place, 1)
      if (!this.shared.has(buffer)) this.old.add(buffer)
    }
    gl.bindVertexArray(null)
    this.arrays.push(array)
    return { array, count, copies }
  }

  // ---- a new board, or new answers about it
  draw(data, layer, below) {
    const fresh = data !== this.data
    this.stop()
    Object.assign(this, { data, layer, below })
    this.findings = data.results.flatMap((r) => r.findings)
    if (!this.gl || this.lost) return
    if (fresh) this.#load()
    this.#marks()
    this.pick(null)
    this.ask()
  }

  #load() {
    const { gl } = this, { scene } = this.data
    for (const buffer of this.old ?? []) gl.deleteBuffer(buffer)
    for (const array of this.arrays ?? []) gl.deleteVertexArray(array)
    this.old = new Set()
    this.arrays = []
    this.shared = new Set([this.bar, this.ring])
    const [x1, y1, x2, y2] = scene.bounds ?? this.#extent(scene)
    this.middle = [(x1 + x2) / 2, (y1 + y2) / 2]
    this.half = [(x2 - x1) / 2, (y2 - y1) / 2]
    const [mx, my] = this.middle
    const fast = new Set(this.data.nets.filter((n) => n.fast).map((n) => n.name))
    const paint = scene.nets.map((net) => (net.kind === "ground" ? colour.ground : fast.has(net.name) ? colour.fast : colour.other))
    this.depths = scene.layers.map((l) => l.depth)
    this.gap = Math.max(...this.half) * 2 * Math.min(0.26, 0.75 / Math.max(1, this.depths.length - 1))

    this.sheet = this.#area(scene.outline, 1)
    this.wall = this.#walls(scene.outline)
    this.edge = this.#bars(scene.outline.flatMap((p) => p.flatMap((_, i) => {
      if (i % 2) return []
      const j = (i + 2) % p.length
      return [[p[i] - mx, my - p[i + 1], p[j] - mx, my - p[j + 1], 0, colour.edge]]
    })))
    this.layers = scene.layers.map((l, i) => {
      const tracks = []
      for (const t of l.tracks) for (let i = 2; i + 3 < t.length; i += 2) tracks.push([t[i] - mx, my - t[i + 1], t[i + 2] - mx, my - t[i + 3], t[1] / 2, paint[t[0]]])
      tracks.sort((a, b) => (a[5] === colour.fast) - (b[5] === colour.fast)) // fast ones on top
      const dots = []
      for (const [, x, y, size] of l.vias) dots.push([x - mx, my - y, x - mx, my - y, size / 2, colour.lead])
            const holes = scene.holes.filter((h) => h[4] <= i && i <= h[5]).map(([, x, y, drill]) => [x - mx, my - y, x - mx, my - y, drill / 2, colour.hole])
      const corners = l.pads.flatMap((p) => this.#fan(p, 1))
      return {
        name: l.name, ground: this.#area(l.ground), power: this.#area(l.power),
        unnamed: this.#area(l.unnamed.flatMap(([, , rings]) => rings)),
        pads: corners.length ? this.#mesh("flat", [["a", 2, this.#buffer(corners), 2, 0]], corners.length / 2) : null,
        tracks: this.#bars(tracks), dots: this.#bars(dots), holes: this.#bars(holes), marks: null,
      }
    })
    this.tubes = scene.layers.slice(1).map((_, i) => {
      const list = scene.holes.filter((h) => h[4] <= i && h[5] > i).flatMap(([net, x, y, drill]) => [x - mx, my - y, drill / 2 + 0.03, scene.nets[net].kind === "ground" ? colour.ground : colour.lead])
      return list.length ? this.#mesh("tube", [["shape", 3, this.ring, 3, 0], ["hole", 4, this.#buffer(list), 4, 0, true]], (2 * ROUND + 1) * 2, list.length / 4) : null
    })
    this.blocks = [false, true].map((back) => this.#boxes(scene.parts.filter((p) => p.back === back), back))
  }

  #extent(scene) {
    const box = [Infinity, Infinity, -Infinity, -Infinity]
    for (const l of scene.layers) for (const t of [...l.tracks.map((t) => t.slice(2)), ...l.pads.map((p) => p.slice(1))]) {
      for (let i = 0; i < t.length; i += 2) {
        box[0] = Math.min(box[0], t[i]); box[2] = Math.max(box[2], t[i])
        box[1] = Math.min(box[1], t[i + 1]); box[3] = Math.max(box[3], t[i + 1])
      }
    }
    return Number.isFinite(box[0]) ? box : [0, 0, 100, 100]
  }

  // Triangles from the first corner of a ring to each of its edges, turned into world coordinates.
  #fan(p, from = 0) {
    const [mx, my] = this.middle, out = []
    for (let i = from + 2; i + 3 < p.length; i += 2) out.push(p[from] - mx, my - p[from + 1], p[i] - mx, my - p[i + 1], p[i + 2] - mx, my - p[i + 3])
    return out
  }

  // A shape with holes. How it is filled: see #fill.
  #area(rings) {
    const { gl } = this
    let size = 0
    for (const ring of rings) size += Math.max(0, ring.length / 2 - 2) * 6
    if (!size) return null
    const all = new Float32Array(size)
    let at = 0
    for (const ring of rings) { const fan = this.#fan(ring); all.set(fan, at); at += fan.length }
    const buffer = gl.createBuffer()
    gl.bindBuffer(gl.ARRAY_BUFFER, buffer)
    gl.bufferData(gl.ARRAY_BUFFER, all, gl.STATIC_DRAW)
    const [w, h] = this.half
    return {
      ...this.#mesh("flat", [["a", 2, buffer, 2, 0]], size / 2),
      cover: this.#mesh("flat", [["a", 2, this.#buffer([-w - 9, -h - 9, w + 9, -h - 9, -w - 9, h + 9, w + 9, h + 9]), 2, 0]], 4),
    }
  }

  #bars(list) {
    if (!list.length) return null
    const buffer = this.#buffer(list.flat())
    return this.#mesh("track", [["shape", 3, this.bar, 3, 0], ["ends", 4, buffer, 6, 0, true], ["kind", 2, buffer, 6, 4, true]], (ROUND + 1) * 2, list.length)
  }

  #walls(rings) {
    const [mx, my] = this.middle, out = []
    for (const p of rings) {
      for (let i = 0; i < p.length; i += 2) {
        const j = (i + 2) % p.length
        const [ax, ay, bx, by] = [p[i] - mx, my - p[i + 1], p[j] - mx, my - p[j + 1]]
        const size = Math.hypot(bx - ax, by - ay) || 1, face = [(by - ay) / size, (ax - bx) / size, 0]
        for (const [x, y, k] of [[ax, ay, 0], [bx, by, 0], [bx, by, 1], [ax, ay, 0], [bx, by, 1], [ax, ay, 1]]) out.push(x, y, k, ...face)
      }
    }
    return this.#blockMesh(out)
  }

  #boxes(parts, back) {
    const [mx, my] = this.middle, out = [], sign = back ? -1 : 1
    for (const { ring } of parts) {
      const at = [0, 2, 4, 6].map((i) => [ring[i] - mx, my - ring[i + 1]])
      const sides = [Math.hypot(at[1][0] - at[0][0], at[1][1] - at[0][1]), Math.hypot(at[2][0] - at[1][0], at[2][1] - at[1][1])]
      // The file does not say how high a part is. This is only a height that looks right.
      const tall = sign * Math.min(3, Math.max(0.3, 0.4 * Math.min(...sides)))
      const centre = [(at[0][0] + at[2][0]) / 2, (at[0][1] + at[2][1]) / 2]
      for (let i = 0; i < 4; i++) {
        const a = at[i], b = at[(i + 1) % 4], size = Math.hypot(b[0] - a[0], b[1] - a[1]) || 1
        let face = [(b[1] - a[1]) / size, (a[0] - b[0]) / size, 0]
        if (face[0] * (a[0] - centre[0]) + face[1] * (a[1] - centre[1]) < 0) face = face.map((v) => -v)
        for (const [p, k] of [[a, 0], [b, 0], [b, 1], [a, 0], [b, 1], [a, 1]]) out.push(...p, k * tall, ...face)
      }
      for (const p of [at[0], at[1], at[2], at[0], at[2], at[3]]) out.push(...p, tall, 0, 0, sign)
    }
    return this.#blockMesh(out)
  }

  #blockMesh(numbers) {
    if (!numbers.length) return null
    const buffer = this.#buffer(numbers)
    return this.#mesh("block", [["a", 3, buffer, 6, 0], ["face", 3, buffer, 6, 3]], numbers.length / 6)
  }

  // Red pieces and the picked net lie on their layers.
  #extra(layer, key, list) {
    const mesh = this.#bars(list)
    this.layers[layer][key] = mesh
  }

  #marks() {
    const names = this.data.scene.layers.map((l) => l.name), [mx, my] = this.middle
    this.layers.forEach((layer, i) => {
      const list = this.findings.filter((f) => f.layer === names[i]).flatMap((f) => f.gap_paths.flatMap((path) =>
        path.slice(1).map((p, k) => [path[k][0] - mx, my - path[k][1], p[0] - mx, my - p[1], 0, f.severity === "info" ? colour.note : colour.gap])))
      this.#extra(i, "marks", list)
    })
    this.over.replaceChildren()
    this.lines = make("g", {}, this.over)
    this.names = make("g", { class: "names" }, this.over)
    this.moving = make("g", { class: "moving" }, this.over)
    const numbers = make("g", {}, this.over)
    this.labels = names.map((name) => { const text = make("text", {}, this.names); text.textContent = name; return text })
    this.refs = this.data.scene.parts.slice(0, 400).map((part) => {
      const text = make("text", { class: "ref" }, this.names)
      text.textContent = part.ref
      return { part, text }
    })
    this.pins = this.findings.flatMap((f, i) => {
      if (f.x === null || !names.includes(f.layer)) return []
      const mark = make("g", { class: `mark ${f.severity}`, "data-finding": i }, numbers)
      make("circle", { r: 13 }, mark)
      make("text", { dy: ".35em" }, mark).textContent = i + 1
      return [{ mark, at: [f.x, f.y], layer: names.indexOf(f.layer) }]
    })
  }

  // ---- one picture
  ask() { this.waiting ||= requestAnimationFrame(() => { this.waiting = 0; this.#picture() }) }

  get size() { return [this.box.clientWidth || 1, this.box.clientHeight || 1] }
  get heights() { return layerHeights(this.depths, this.apart, this.gap) }
  #world([x, y], z) { return [x - this.middle[0], this.middle[1] - y, z] }
  #shown(i) { return this.all || this.layers[i].name === this.layer || this.below.includes(this.layers[i].name) }

  #use(name) {
    const { gl } = this, { program, places } = this.programs[name]
    gl.useProgram(program)
    gl.uniformMatrix4fv(places.view, false, this.matrix)
    if (places.paint) gl.uniform3fv(places.paint, COLOURS)
    return places
  }

  #show(mesh, kind) {
    const { gl } = this
    gl.bindVertexArray(mesh.array)
    if (mesh.copies) gl.drawArraysInstanced(kind, 0, mesh.count, mesh.copies)
    else gl.drawArrays(kind, 0, mesh.count)
  }

  // A shape with holes, without cutting it into neat triangles first. The triangles of all rings
  // are drawn into the stencil, an invisible picture, where each one flips a bit. A pixel inside
  // the shape is flipped an odd number of times, one in a hole an even number. Then a rectangle
  // is painted wherever the bit is on.
  #fill(area, z, tint) {
    if (!area) return
    const { gl } = this, places = this.#use("flat")
    gl.uniform1f(places.z, z)
    gl.uniform4fv(places.tint, tint)
    gl.enable(gl.STENCIL_TEST)
    gl.colorMask(false, false, false, false)
    gl.stencilFunc(gl.ALWAYS, 0, 1)
    gl.stencilOp(gl.KEEP, gl.KEEP, gl.INVERT)
    this.#show(area, gl.TRIANGLES)
    gl.colorMask(true, true, true, true)
    gl.stencilFunc(gl.NOTEQUAL, 0, 1)
    gl.stencilOp(gl.ZERO, gl.ZERO, gl.ZERO)
    this.#show(area.cover, gl.TRIANGLE_STRIP)
    gl.disable(gl.STENCIL_TEST)
  }

  #tracks(mesh, z, thin, shine = 1) {
    if (!mesh) return
    const { gl } = this, places = this.#use("track")
    gl.uniform1f(places.z, z)
    gl.uniform1f(places.thin, thin)
    gl.uniform1f(places.shine, shine)
    gl.uniform1f(places.pixel, 2 / LENS / this.size[1])
    this.#show(mesh, gl.TRIANGLE_STRIP)
  }

  #block(mesh, z, tall, tint) {
    if (!mesh) return
    const { gl } = this, places = this.#use("block")
    gl.uniform1f(places.z, z)
    gl.uniform1f(places.tall, tall)
    gl.uniform3f(places.light, -0.35, 0.45, 0.82)
    gl.uniform4fv(places.tint, tint)
    this.#show(mesh, gl.TRIANGLES)
  }

  #picture() {
    const { gl } = this
    if (!this.data || this.lost || this.box.hidden) return
    const [width, height] = this.size, scale = Math.min(devicePixelRatio || 1, 2)
    const w = Math.round(width * scale), h = Math.round(height * scale)
    if (this.canvas.width !== w || this.canvas.height !== h) Object.assign(this.canvas, { width: w, height: h })
    gl.viewport(0, 0, w, h)
    gl.clearColor(6 / 255, 26 / 255, 48 / 255, 1)
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT | gl.STENCIL_BUFFER_BIT)
    this.matrix = cameraMatrix(this.eye, width / height)
    const heights = this.heights, eyeZ = eyePoint(this.eye)[2], last = heights.length - 1

    // Everything with its height. What the eye looks down on: lowest first. What it looks up at:
    // highest first.
    const things = heights.map((z, i) => ({ z, draw: () => this.#shown(i) && this.#oneLayer(this.layers[i], z, i) }))
    for (let i = 0; i < last; i++) things.push({ z: (heights[i] + heights[i + 1]) / 2, draw: () => this.#between(i, heights[i + 1], heights[i]) })
    if (this.parts && this.#shown(0)) {
      things.push({ z: heights[0] + 1e-3, draw: () => this.#solid(() => this.#block(this.blocks[0], heights[0], 1, [...PART, 1])) })
    }
    if (this.parts && this.#shown(last)) {
      things.push({ z: heights[last] - 1e-3, draw: () => this.#solid(() => this.#block(this.blocks[1], heights[last], 1, [...PART, 1])) })
    }
    things.filter((t) => t.z <= eyeZ).sort((a, b) => a.z - b.z).forEach((t) => t.draw())
    things.filter((t) => t.z > eyeZ).sort((a, b) => b.z - a.z).forEach((t) => t.draw())
    // What you tapped, and what is wrong, shines through the layers above it.
    this.layers.forEach((layer, i) => {
      if (!this.#shown(i)) return
      this.#tracks(layer.chosen, heights[i], 6, 0.5)
      this.#tracks(layer.marks, heights[i], 5, 0.5)
    })
    gl.bindVertexArray(null)
    this.#overlay(width, height, heights)
  }

  // Parts and tubes have a front and a back, so here the chip has to compare distances.
  #solid(draw) {
    const { gl } = this
    gl.clear(gl.DEPTH_BUFFER_BIT)
    gl.enable(gl.DEPTH_TEST)
    draw()
    gl.disable(gl.DEPTH_TEST)
  }

  #oneLayer(layer, z, i) {
    const { gl } = this
    const deepest = i === (this.eye.tilt > 0 ? this.layers.length - 1 : 0)
    this.#fill(this.sheet, z, [...MASK, deepest ? 0.96 : 0.55])
    this.#tracks(this.edge, z, 1.5)
    this.#fill(layer.unnamed, z, [...UNNAMED, 0.9])
    this.#fill(layer.ground, z, [...COLOURS.slice(0, 3), 0.9])
    this.#fill(layer.power, z, [...COLOURS.slice(3, 6), 0.9])
    this.#tracks(layer.tracks, z, 0.8)
    if (layer.pads) {
      const places = this.#use("flat")
      gl.uniform1f(places.z, z)
      gl.uniform4f(places.tint, ...COLOURS.slice(12, 15), 1)
      this.#show(layer.pads, gl.TRIANGLES)
    }
    this.#tracks(layer.dots, z, 0)
    this.#tracks(layer.holes, z, 0)
    this.#tracks(layer.chosen, z, 6, 0.75)
    this.#tracks(layer.marks, z, 5)
  }

  #between(i, low, high) {
    if (this.wall && this.apart < 0.5) this.#block(this.wall, low, high - low, [...MASK, 0.95 * (1 - 2 * this.apart)])
    const mesh = this.tubes[i]
    if (!mesh || (!this.all && !(this.#shown(i) && this.#shown(i + 1)))) return
    this.#solid(() => {
      const { gl } = this, places = this.#use("tube")
      gl.uniform1f(places.z, low)
      gl.uniform1f(places.top, high)
      this.#show(mesh, gl.TRIANGLE_STRIP)
    })
  }

  // Numbers, names and the moving current: they keep their size on the screen.
  #overlay(width, height, heights) {
    const at = (point, z) => project(this.matrix, this.#world(point, z), width, height)
    for (const { mark, at: point, layer } of this.pins) {
      const p = at(point, heights[layer])
      mark.style.display = p.depth > 0 && this.#shown(layer) ? "" : "none"
      mark.setAttribute("transform", `translate(${p.x + 20} ${p.y - 20})`)
    }
    const [w, h] = this.half, [mx, my] = this.middle
    this.labels.forEach((text, i) => {
      const left = [[-w, -h], [w, -h], [w, h], [-w, h]].map(([x, y]) => at([mx + x, my + y], heights[i])).sort((a, b) => a.x - b.x)[0]
      text.style.display = this.#shown(i) && this.apart > 0.25 && left.depth > 0 ? "" : "none"
      text.setAttribute("x", Math.max(left.x - 8, 60))
      text.setAttribute("y", left.y + 5)
    })
    let room = 60
    for (const { part, text } of this.refs) {
      const z = heights.at(part.back ? -1 : 0), r = part.ring
      const p = at([(r[0] + r[4]) / 2, (r[1] + r[5]) / 2], z)
      const wide = (Math.hypot(r[4] - r[0], r[5] - r[1]) * LENS * height) / 2 / p.depth
      const seen = this.parts && this.#shown(part.back ? heights.length - 1 : 0) && part.back === this.eye.tilt < 0 && p.depth > 0 && wide > 14 + 9 * part.ref.length && p.x > 0 && p.x < width && p.y > 0 && p.y < height && room-- > 0
      text.style.display = seen ? "" : "none"
      if (seen) { text.setAttribute("x", p.x); text.setAttribute("y", p.y + 4) }
    }
    this.frame?.(at, heights)
  }

  // ---- where we are looking
  #corners(points, zs) { return zs.flatMap((z) => points.map((p) => this.#world(p, z))) }

  #goal(eye, points, zs) {
    const [width, height] = this.size
    return { ...eye, far: Math.max(3, fitDistance(eye, this.#corners(points, zs), width, height)) }
  }

  fit() {
    const [mx, my] = this.middle, [w, h] = this.half, zs = layerHeights(this.depths, this.goalApart ?? this.apart, this.gap)
    const points = [[mx - w, my - h], [mx + w, my - h], [mx + w, my + h], [mx - w, my + h]]
    this.#glide(this.#goal({ ...this.eye, at: [0, 0, 0] }, points, [zs[0], zs.at(-1)]))
  }

  focus(finding) {
    const points = [...finding.gap_paths, ...finding.return_paths].flat()
    if (!points.length && finding.x !== null) points.push([finding.x, finding.y])
    const layer = this.layers.findIndex((l) => l.name === finding.layer)
    if (!points.length || layer < 0) return this.fit()
    const xs = points.map((p) => p[0]), ys = points.map((p) => p[1]), edge = 6
    const [x1, y1, x2, y2] = [Math.min(...xs) - edge, Math.min(...ys) - edge, Math.max(...xs) + edge, Math.max(...ys) + edge]
    const heights = layerHeights(this.depths, this.goalApart ?? this.apart, this.gap)
    const other = this.layers.findIndex((l) => this.below.includes(l.name)), z = heights[layer]
    const zs = [z, other < 0 || !finding.return_paths.length ? z : heights[other]]
    const [cx, cy] = this.#world([(x1 + x2) / 2, (y1 + y2) / 2], 0)
    // Look from the side where the finding's layer is in front.
    const tilt = Math.abs(this.eye.tilt) * (layer > (this.layers.length - 1) / 2 && zs[1] >= z ? -1 : 1)
    const eye = { ...this.eye, tilt, at: [cx, cy, (zs[0] + zs[1]) / 2] }
    this.#glide(this.#goal(eye, [[x1, y1], [x2, y1], [x2, y2], [x1, y2]], zs))
  }

  zoom(factor, px, py) {
    if (!factor) return this.fit()
    cancelAnimationFrame(this.gliding)
    const [width, height] = this.size, far = Math.min(Math.max(this.eye.far / factor, 1), 5000)
    // Keep the place under the mouse where it is.
    if (px !== undefined) {
      const matrix = cameraMatrix(this.eye, width / height), under = onLayer(matrix, px, py, this.eye.at[2], width, height)
      if (under && Math.hypot(under[0] - this.eye.at[0], under[1] - this.eye.at[1]) < this.eye.far) {
        const k = 1 - far / this.eye.far
        this.eye.at = [this.eye.at[0] + (under[0] - this.eye.at[0]) * k, this.eye.at[1] + (under[1] - this.eye.at[1]) * k, this.eye.at[2]]
      }
    }
    this.eye.far = far
    this.ask()
  }

  // Goes smoothly to a new place, and pulls the layers apart on the way if asked to.
  #glide(goal, apart = this.goalApart ?? this.apart) {
    cancelAnimationFrame(this.gliding)
    this.goalApart = apart
    if (calm.matches) { Object.assign(this, { eye: goal, apart, goalApart: undefined }); return this.ask() }
    const from = structuredClone(this.eye), first = this.apart, start = performance.now()
    const step = (now) => {
      const t = Math.min(1, Math.max(0, (now - start) / 700)), s = t * t * (3 - 2 * t), mix = (a, b) => a + (b - a) * s
      this.eye = { turn: mix(from.turn, goal.turn), tilt: mix(from.tilt, goal.tilt), far: from.far * (goal.far / from.far) ** s, at: from.at.map((v, i) => mix(v, goal.at[i])) }
      this.apart = mix(first, apart)
      this.ask()
      if (t < 1) this.gliding = requestAnimationFrame(step)
      else this.goalApart = undefined
    }
    this.gliding = requestAnimationFrame(step)
  }

  // The first look: from straight above, like the flat view, and then the board opens.
  enter(apart) {
    const { turn, tilt } = { turn: -0.45, tilt: 0.75 }
    this.eye = { turn: 0, tilt: Math.PI / 2, far: 100, at: [0, 0, 0] }
    this.apart = 0
    const [mx, my] = this.middle, [w, h] = this.half
    const points = [[mx - w, my - h], [mx + w, my - h], [mx + w, my + h], [mx - w, my + h]]
    this.eye = this.#goal(this.eye, points, [0])
    const zs = layerHeights(this.depths, apart, this.gap)
    this.#glide(this.#goal({ turn, tilt, far: 1, at: [0, 0, 0] }, points, [zs[0], zs.at(-1)]), apart)
  }

  pull(apart) {
    cancelAnimationFrame(this.gliding)
    this.goalApart = undefined
    // Stay with the layer you look at, if you look at one place closely.
    const before = this.heights, i = before.reduce((best, z, k) => (Math.abs(z - this.eye.at[2]) < Math.abs(before[best] - this.eye.at[2]) ? k : best), 0)
    this.apart = apart
    if (this.eye.at[2] !== 0) this.eye.at[2] += this.heights[i] - before[i]
    this.ask()
  }

  // ---- mouse, fingers, keys
  #listen() {
    const { box } = this, fingers = new Map()
    let moved = 0
    const place = (e) => { const b = box.getBoundingClientRect(); return [e.clientX - b.left, e.clientY - b.top] }
    box.addEventListener("wheel", (e) => { e.preventDefault(); this.zoom(Math.exp(-e.deltaY * 0.0015), ...place(e)) }, { passive: false })
    box.addEventListener("contextmenu", (e) => e.preventDefault())
    box.addEventListener("pointerdown", (e) => {
      if (!fingers.size) moved = 0
      fingers.set(e.pointerId, e)
      cancelAnimationFrame(this.gliding)
      this.goalApart = undefined
    })
    box.addEventListener("pointermove", (e) => {
      const before = fingers.get(e.pointerId)
      if (!before) return
      const dx = e.clientX - before.clientX, dy = e.clientY - before.clientY
      const other = [...fingers.values()].find((f) => f.pointerId !== e.pointerId)
      moved += Math.hypot(dx, dy)
      if (moved > 5 && !box.hasPointerCapture(e.pointerId)) box.setPointerCapture(e.pointerId)
      if (other) {
        const wide = (f) => Math.hypot(f.clientX - other.clientX, f.clientY - other.clientY)
        this.zoom(wide(e) / (wide(before) || 1))
        this.#shift(dx / 2, dy / 2)
      } else if (moved > 5) {
        if (e.shiftKey || before.button === 2 || e.buttons & 6) this.#shift(dx, dy)
        else this.#turn(-dx * 0.008, dy * 0.008)
      }
      fingers.set(e.pointerId, e)
    })
    const up = (e) => {
      const tapped = fingers.delete(e.pointerId) && !fingers.size && moved <= 5 && e.type === "pointerup" && e.button === 0
      if (!tapped) return
      const mark = e.target.closest(".mark")
      if (mark) return this.onFinding(+mark.dataset.finding)
      this.onPick(this.#nearest(...place(e)))
    }
    box.addEventListener("pointerup", up)
    box.addEventListener("pointercancel", up)
    box.addEventListener("keydown", (e) => {
      const by = { ArrowLeft: [0.15, 0], ArrowRight: [-0.15, 0], ArrowUp: [0, 0.12], ArrowDown: [0, -0.12] }[e.key]
      if (by && e.shiftKey) this.#shift(by[0] * 300, by[1] * 300)
      else if (by) this.#turn(...by)
      else if (e.key === "+" || e.key === "=") this.zoom(1.4)
      else if (e.key === "-") this.zoom(1 / 1.4)
      else if (e.key === "0") this.fit()
      else return
      e.preventDefault()
    })
  }

  #turn(by, up) {
    const most = Math.PI / 2
    this.eye.turn += by
    this.eye.tilt = Math.min(most, Math.max(-most, this.eye.tilt + up))
    this.ask()
  }

  // Moves the board with the mouse, along the plane of the screen.
  #shift(dx, dy) {
    const { turn, tilt, far, at } = this.eye, mm = (2 * far) / LENS / this.size[1]
    const [r, u] = [-dx * mm, dy * mm], s = Math.sin(tilt)
    this.eye.at = [at[0] + r * Math.cos(turn) - u * s * Math.sin(turn), at[1] + r * Math.sin(turn) + u * s * Math.cos(turn), at[2] + u * Math.cos(tilt)]
    this.ask()
  }

  // ---- picking a track: look through the pixel on every layer, and take the best one
  #nearest(px, py) {
    const [width, height] = this.size, heights = this.heights, { scene } = this.data
    const eyeZ = eyePoint(this.eye)[2]
    let best = null, least = 14, area = null, nearest = Infinity
    scene.layers.forEach((layer, i) => {
      const point = this.#shown(i) && onLayer(this.matrix, px, py, heights[i], width, height)
      if (!point) return
      const mm = (2 * project(this.matrix, [...point, heights[i]], width, height).depth) / LENS / height
      const x = point[0] + this.middle[0], y = this.middle[1] - point[1]
      const hit = nearestTrack(layer, scene.nets, x, y, 14 * mm)
      if (!hit) {
        const under = areaAt(layer, scene.nets, x, y), depth = Math.abs(eyeZ - heights[i])
        if (under && depth < nearest) { nearest = depth; area = under }
        return
      }
      const pixels = hit.distance / mm + 0.001 * Math.abs(eyeZ - heights[i]) // the nearer layer wins a tie
      if (pixels < least) { least = pixels; best = { net: hit.net, layer: layer.name, at: hit.at } }
    })
    return best ?? area
  }

  pick(net, layerName) {
    this.picked = net
    const [mx, my] = this.middle
    this.data.scene.layers.forEach((l, i) => {
      if (!net && !this.layers[i].chosen) return
      const list = net && l.name === layerName ? l.tracks.filter((t) => this.data.scene.nets[t[0]].name === net) : []
      this.#extra(i, "chosen", list.flatMap((t) => {
        const out = []
        for (let k = 2; k + 3 < t.length; k += 2) out.push([t[k] - mx, my - t[k + 1], t[k + 2] - mx, my - t[k + 3], t[1] / 2, colour.picked])
        return out
      }))
    })
    this.ask()
  }

  // ---- the signal goes out on its layer, and the return current comes back on the layer below
  stop() {
    this.run++
    this.frame = null
    this.moving?.replaceChildren()
    this.over.classList.remove("playing")
  }

  async send(route) {
    this.stop()
    const run = this.run, names = this.layers.map((l) => l.name)
    const top = names.indexOf(route.layer), low = this.below.length ? names.indexOf(this.below[0]) : top
    const out = measured(route.signal), back = measured(route.return), under = beneath(route.signal, route.return)
    this.over.classList.add("playing")
    const loop = make("path", { class: "loop", "fill-rule": "evenodd" }, this.moving)
    const ends = make("path", { class: "ends" }, this.moving)
    const wayBack = make("path", { class: "way-back" }, this.moving), wayOut = make("path", { class: "way-out" }, this.moving)
    const spark = signalSpark(this.moving), feet = walkers(this.moving)
    const draw = (points) => points.map((p, i) => `${i ? "L" : "M"}${p.x.toFixed(1)} ${p.y.toFixed(1)}`).join("")
    let head = 0, walked = 0, finished = false
    // Called for every picture, so you can turn the board while the current flows, and afterwards.
    // The return current does not wait until the signal has arrived. It flows below it all the
    // time, and the loop is closed at the front of the signal.
    this.frame = (at, heights) => {
      const reach = under(head)
      const above = out.part(0, head).map((p) => at(p, heights[top])), beneathIt = back.part(0, reach).map((p) => at(p, heights[low]))
      const hidden = [...above, ...beneathIt].some((p) => p.depth <= 0)
      this.moving.setAttribute("visibility", hidden ? "hidden" : "visible")
      if (hidden) return
      wayOut.setAttribute("d", draw(above))
      wayBack.setAttribute("d", draw(beneathIt))
      ends.setAttribute("d", draw([above[0], beneathIt[0]]) + draw([above.at(-1), beneathIt.at(-1)]))
      loop.setAttribute("d", `${draw([...above, ...beneathIt.toReversed()])}Z`)
      const p = above.at(-1)
      spark.setAttribute("transform", `translate(${p.x} ${p.y}) scale(9)`)
      spark.style.visibility = finished ? "hidden" : ""
      feet.forEach((walker, i) => {
        const along = reach - ((walked + (i * back.length) / 3) % back.length)
        const q = at(back.point(along), heights[low])
        walker.setAttribute("transform", `translate(${q.x} ${q.y - Math.abs(Math.sin(walked + i)) * 3})`)
        walker.style.visibility = finished || along < 0 ? "hidden" : ""
      })
    }
    const finish = () => { head = out.length; finished = true; this.ask() }
    if (calm.matches) { finish(); return true }
    const speed = out.length / 2600, start = performance.now()
    return new Promise((done) => {
      const step = (time) => {
        if (run !== this.run) return done(false)
        const gone = Math.max(0, time - start) * speed
        head = Math.min(gone, out.length)
        walked = gone
        this.ask()
        if (gone < out.length * 1.4) requestAnimationFrame(step) // let the feet walk a little longer
        else { finish(); done(true) }
      }
      requestAnimationFrame(step)
    })
  }
}
