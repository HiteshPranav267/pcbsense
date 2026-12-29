import { call, local, readyMade, watched } from "./backend.js"
import { BoardView } from "./board.js"

const $ = (id) => document.getElementById(id)
const PRACTICE = "demo.kicad_pcb", REPAIRED = "demo-fixed.kicad_pcb"

// Builds an element: el("p", { class: "x", onclick }, "text", child)
function el(tag, attributes = {}, ...children) {
  const node = document.createElement(tag)
  for (const [key, value] of Object.entries(attributes)) {
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value)
    else if (value === true) node.setAttribute(key, "")
    else if (value !== false && value !== undefined) node.setAttribute(key, value)
  }
  node.append(...children.filter((c) => c !== null && c !== undefined))
  return node
}

const WORDS = {
  "return current": "Current always flows in a loop. What goes out along a track has to come back. For a fast signal it comes back through the ground copper right under the track.",
  "ground copper": "A layer of the board that is mostly solid copper and connected to ground. Engineers call it a ground plane.",
  "fast": "A signal that switches quickly, such as USB or a clock. What counts is how fast it switches, not how often.",
  "net": "All the copper that belongs to one connection. Every net has a name, such as GND.",
  "clearance": "The empty ring that is left around a pin or a track, so that the ground copper does not touch it.",
  "detour": "The extra distance the return current has to travel to get around a gap. PCBSense estimates it from the shape of the gap. It is not a field simulation.",
  "refill": "KiCad works out the ground copper again when you press B. Do this after every change, and then save.",
}
const word = (term, shown = term) => el("button", {
  type: "button", class: "term",
  onclick: () => { $("term").replaceChildren(el("strong", {}, term), el("p", {}, WORDS[term])); $("term").showPopover() },
}, shown)

const state = {
  data: null, original: null, open: 0, stamp: "0", text: null, name: "",
  layer: "", choices: null, mission: null, reading: false,
}
const freshChoices = () => ({ fast: [], ignore: [], limits: {}, whatif: { removed: [], clearance: null } })

const findings = (data = state.data) => data.results.flatMap((r) => r.findings)
const problems = (data = state.data) => findings(data).filter((f) => f.severity !== "info")
const label = (name) => state.data.scene.nets.find((n) => n.name === name)?.label ?? name
const plural = (n, one, many = one + "s") => `${n} ${n === 1 ? one : many}`

const view = new BoardView($("board"), {
  onPick: (hit) => pick(hit),
  onFinding: (i) => openFinding(i),
})

// ---------------------------------------------------------------- asking Python
let asked = 0
async function ask(action, body, text) {
  const mine = ++asked
  const timer = setTimeout(() => { $("busy").hidden = false; $("busy").firstElementChild.textContent = text }, 150)
  try {
    const data = await call(action, body)
    if (mine !== asked) return null // a newer question was asked meanwhile
    notice("")
    return data
  } catch (error) {
    if (mine === asked) notice(error.message)
    return null
  } finally {
    clearTimeout(timer)
    if (mine === asked) $("busy").hidden = true
  }
}

function notice(text) {
  $("notice").hidden = !text
  $("notice").textContent = text
}

async function openBoard(name, text, { keep = false } = {}) {
  const choices = keep ? state.choices : freshChoices()
  if (!keep) choices.whatif = freshChoices().whatif
  const loading = local || pythonReady ? "Checking the board" : "Starting the checker. The first time takes a few seconds"
  const data = await ask("open", { name, text, choices }, loading)
  pythonReady ||= !!data
  if (!data) return false
  Object.assign(state, { name, text, choices })
  show(data, { newBoard: !keep })
  return true
}
let pythonReady = false

// Ask again with the choices on the page: nets, limits and tried-out repairs.
async function recheck() {
  if (!pythonReady && !local) return openBoard(state.name, state.text, { keep: true })
  const data = await ask("check", state.choices, "Checking again")
  if (data) show(data)
}

const repairing = () => state.choices.whatif.removed.length > 0 || state.choices.whatif.clearance !== null

// ---------------------------------------------------------------- showing an answer
function show(data, { newBoard = false } = {}) {
  state.data = data
  if (!repairing()) state.original = data
  const names = data.scene.layers.map((l) => l.name)
  if (newBoard) {
    state.open = 0
    state.reading = false
    state.layer = findings()[0]?.layer ?? names.find((n) => data.routes.some((r) => r.layer === n)) ?? names[0]
    $("layer").replaceChildren(...names.map((n) => el("option", { value: n }, n)))
    state.mission = data.file === PRACTICE && !(local && state.stamp !== "0") ? 0 : null
    tab("problems")
  }
  state.open = Math.min(state.open, Math.max(0, findings().length - 1))
  $("file-name").textContent = data.file
  $("layer").value = state.layer
  $("layer-pick").hidden = names.length < 2
  $("practice").hidden = data.file === PRACTICE
  closeCard()
  draw()
  if (newBoard) view.fit()
  verdict()
  renderProblems()
  renderRepair()
  renderSettings()
  renderChecklist()
  story()
  mission()
}

function draw() {
  view.draw(state.data, state.layer, below(state.layer))
  const key = (name, on) => { $("key").querySelector(`.k-${name}`).parentElement.hidden = !on }
  key("gap", problems().length)
  key("power", state.data.scene.layers.some((l) => below(state.layer).includes(l.name) && l.power.length))
}

// The planes next to this layer: named by a finding, or else the neighbour with most ground.
function below(layer) {
  const named = findings().find((f) => f.layer === layer && f.reference_layers.length)
  if (named) return named.reference_layers
  const { layers } = state.data.scene, i = layers.findIndex((l) => l.name === layer)
  const size = (l) => l.ground.reduce((sum, ring) => sum + ring.length, 0)
  const next = [layers[i + 1], layers[i - 1]].filter((l) => l && size(l))
  return next.length ? [next[0].name] : []
}

function verdict() {
  const status = state.data.results[0].status
  const now = problems().length
  const box = $("verdict")
  box.className = status !== "checked" ? "unsure" : now ? "bad" : "good"
  if (status === "not checked") {
    box.textContent = "Not checked. This is not a pass."
  } else if (repairing()) {
    const before = problems(state.original).length
    box.textContent = now < before
      ? now ? `With your repair: ${plural(now, "problem")} instead of ${before}.` : "Your repair works: no problems left."
      : `With your repair there ${now === 1 ? "is" : "are"} still ${plural(now, "problem")}.`
  } else {
    const nets = state.data.nets.filter((n) => n.fast).length
    box.textContent = now
      ? `${plural(now, "problem")} on this board.`
      : `No ground gaps under the ${plural(nets, "fast net")} that ${nets === 1 ? "was" : "were"} checked${status === "checked" ? "" : ", but the check is not complete"}.`
  }
}

// ---------------------------------------------------------------- problems
const LEVEL = { high: "serious", medium: "worth fixing", low: "probably fine", info: "good to know" }

function renderProblems() {
  const box = $("problems")
  const { results, warnings } = state.data
  const notes = [...warnings, ...results.flatMap((r) => (r.status === "not checked" ? [r.summary, ...r.notes] : r.notes))]
  box.replaceChildren(...notes.map((n) => el("p", { class: "note" }, n)))
  if (results[0].status === "not checked") {
    if (/fast nets/.test(results[0].summary)) box.append(el("button", { type: "button", onclick: () => tab("settings") }, "Choose the fast nets"))
    return
  }
  findings().forEach((f, i) => {
    const level = f.confidence === "high" ? "" : `, ${f.confidence} confidence that this net is fast`
    const item = el("details", { name: "finding", "data-finding": i, open: i === state.open && state.reading },
      el("summary", { onclick: (e) => { e.preventDefault(); item.open ? (item.open = false) : openFinding(i) } },
        el("b", { class: `no ${f.severity}` }, String(i + 1)), el("span", {}, f.title, el("small", {}, LEVEL[f.severity] + level))),
      el("div", { class: "actions" },
        f.gap_paths.length && f.severity !== "info" ? el("button", { type: "button", class: "strong", onclick: () => { openFinding(i); play() } }, "Show me") : null,
        f.rule_id === "GND-GAP" ? el("button", { type: "button", onclick: () => { state.open = i; tab("repair") } }, "Try a repair") : null),
      ...parts([["What is wrong", f.what], ["How to fix it", f.fix]]),
      el("details", { class: "more" }, el("summary", {}, "Why it matters, and how to test it"), ...parts([["Why it matters", f.why], ["How to test it", f.bench_test]])),
      el("p", { class: "small" }, `Measured: ${f.measured}. ${f.x === null ? f.layer : `In KiCad: ${f.layer}, x ${f.x.toFixed(2)} mm, y ${f.y.toFixed(2)} mm`}.`))
    box.append(item)
  })
  if (!findings().length) {
    box.append(el("p", {}, "Every fast signal that was checked has ", word("ground copper", "ground"), " under it all the way. Send a signal to see it."))
    box.append(el("p", {}, "PCBSense can only check nets it knows to be fast. Look through the list under ", el("button", { type: "button", class: "link", onclick: () => tab("settings") }, "Fast nets"), "."))
  }
}

const parts = (list) => list.flatMap(([title, text]) => [el("h3", {}, title), el("p", {}, text)])

function openFinding(i) {
  const f = findings()[i]
  if (!f) return
  state.open = i
  state.reading = true
  tab("problems")
  if (f.layer !== state.layer && state.data.scene.layers.some((l) => l.name === f.layer)) {
    state.layer = f.layer
    $("layer").value = f.layer
    draw()
  }
  for (const d of $("problems").querySelectorAll("[data-finding]")) d.open = +d.dataset.finding === i
  view.focus(f)
  closeCard()
  renderRepair()
  done("open")
}

// ---------------------------------------------------------------- the signal
function currentRoute(net) {
  const here = state.data.routes.filter((r) => r.layer === state.layer)
  if (net) return here.find((r) => r.net === net)
  return here.find((r) => r.findings.includes(state.open + 1)) ?? here[0] ?? state.data.routes[0]
}

function story(text) {
  $("send").disabled = !state.data.routes.length
  $("story").textContent = text ?? (state.data.routes.length ? "Watch where its current goes, and how it comes back." : "No fast net to send a signal on.")
}

async function play(net) {
  const route = currentRoute(net)
  if (!route) return
  if (route.layer !== state.layer) { state.layer = route.layer; $("layer").value = route.layer; draw() }
  const f = findings()[route.findings[0] - 1]
  if (f) view.focus(f); else view.fit()
  story(`The signal runs along ${label(route.net)}. Its return current walks back through the ground below.`)
  const finished = await view.send(route)
  if (!finished) return
  story(f
    ? `The signal did not notice the gap. Its return current had to walk around it: ${f.measured.split("detour ")[1] ?? "a long way"} extra. That big loop makes noise.`
    : "Solid ground all the way. The return current stayed right under the signal, and that is how it should be.")
  done("send")
}

// ---------------------------------------------------------------- a card for the picked track
function pick(hit) {
  if (!hit) return closeCard()
  view.stop()
  view.pick(hit.net, hit.layer)
  const net = state.data.nets.find((n) => n.name === hit.net)
  const plane = below(state.layer).includes(hit.layer)
  $("card").replaceChildren(
    el("button", { type: "button", class: "close", "aria-label": "Close", onclick: closeCard }, "×"),
    el("strong", {}, label(hit.net)),
    el("p", {}, plane ? `This track runs on ${hit.layer}, in the ground copper. It cuts a slot into it.`
      : net?.fast ? `On ${hit.layer}. It was checked as a fast net: ${net.reason}.`
      : `On ${hit.layer}. It was not checked, because it does not look fast.`),
    el("div", { class: "actions" },
      plane ? el("button", { type: "button", class: "strong", onclick: () => remove(hit.net, hit.layer) }, "Take it off this layer") : null,
      !plane && net?.fast ? el("button", { type: "button", class: "strong", onclick: () => { closeCard(); play(hit.net) } }, "Send a signal") : null,
      !plane && net ? el("button", { type: "button", onclick: () => setFast(hit.net, !net.fast) }, net.fast ? "It is not fast" : "It is fast, check it") : null))
  $("card").hidden = false
}

function closeCard() {
  $("card").hidden = true
  if (view.picked) view.pick(null)
}

// ---------------------------------------------------------------- repairs
function remove(net, layer) {
  const { removed } = state.choices.whatif
  if (!removed.some(([n, l]) => n === net && l === layer)) removed.push([net, layer])
  tab("repair")
  recheck()
}

function renderRepair() {
  const box = $("repair"), { whatif } = state.choices, original = state.original
  // The gap that is being repaired may be gone now, so look for its neighbours on the real board.
  const gaps = findings(original).filter((f) => f.rule_id === "GND-GAP")
  if (!gaps.length) {
    box.replaceChildren(el("p", {}, "There is no gap to repair on this board."))
    return
  }
  const target = findings()[state.open]?.rule_id === "GND-GAP" ? findings()[state.open] : null
  const near = target ? view.blockers(target) : []
  box.replaceChildren(el("p", {}, "Try an idea here before you change the board in KiCad. Your file is not touched."))

  box.append(el("h3", {}, "Take a track out of the ground copper"))
  for (const [net, layer] of whatif.removed) {
    box.append(el("div", { class: "row" }, el("span", {}, `${label(net)} is off ${layer}`), el("button", {
      type: "button", onclick: () => { whatif.removed = whatif.removed.filter(([n, l]) => n !== net || l !== layer); recheck() },
    }, "Put it back")))
  }
  for (const [net, layer] of near) {
    box.append(el("div", { class: "row" }, el("span", {}, `${label(net)} on ${layer}`),
      el("button", { type: "button", class: "strong", onclick: () => remove(net, layer) }, "Take it off")))
  }
  if (whatif.removed.length) box.append(el("p", { class: "small" }, "The signal still has to get there. In KiCad, give it another way that does not cut the ground."))
  else if (!near.length) box.append(el("p", { class: "small" }, target ? "No track runs through this gap." : "Open a problem first, or tap a grey track on the board."))

  const normal = original.clearance ?? 0.5, now = whatif.clearance ?? normal
  const value = el("output", {}, `${now.toFixed(2)} mm`)
  const slider = el("input", {
    type: "range", id: "clearance", min: 0.1, max: Math.max(1, normal), step: 0.05, value: now,
    oninput: () => { value.textContent = `${(+slider.value).toFixed(2)} mm` },
    onchange: () => { whatif.clearance = Math.abs(slider.value - normal) < 0.01 ? null : +slider.value; recheck() },
  })
  box.append(
    el("h3", {}, "Change the empty ring around pins"),
    el("p", {}, "A smaller ", word("clearance"), " lets the ground copper flow between the pins."),
    el("div", { class: "row slider" }, el("label", { for: "clearance" }, "Clearance"), slider, value),
    el("p", { class: "small" }, `This board uses ${normal} mm. Check your board maker's minimum before you go lower.`))
  if (repairing()) {
    box.append(
      el("button", { type: "button", onclick: () => { state.choices.whatif = freshChoices().whatif; recheck() } }, "Undo all"),
      el("p", { class: "small" }, "This is a quick estimate of the new copper. To be sure, make the change in KiCad, ", word("refill"), ", save, and check the board again."))
  }
}

// ---------------------------------------------------------------- fast nets and limits
function setFast(name, fast) {
  const { choices } = state
  choices.fast = choices.fast.filter((n) => n !== name)
  choices.ignore = choices.ignore.filter((n) => n !== name)
  choices[fast ? "fast" : "ignore"].push(name)
  recheck()
}

const LIMITS = {
  min_detour_mm: ["Ignore detours shorter than", 0, 20],
  long_run_mm: ["Always report a run without ground of", 1, 30],
  high_severity_mm: ["Call it serious from", 1, 30],
}
let search = ""

function renderSettings() {
  const { nets, limits, normal_limits: normal } = state.data
  const list = el("ul", { class: "nets" })
  const fill = () => {
    const found = nets.filter((n) => n.label.toLowerCase().includes(search.toLowerCase()))
    list.replaceChildren(...found.slice(0, 80).map((n) => el("li", {}, el("label", {},
      el("input", { type: "checkbox", checked: n.fast, onchange: (e) => setFast(n.name, e.target.checked) }),
      el("span", {}, n.label, el("small", {}, n.fast ? n.reason : `${n.length} mm`))))))
    if (found.length > 80) list.append(el("li", { class: "small" }, `${found.length - 80} more. Type a part of the name to find them.`))
  }
  const box = $("settings"), hadFocus = document.activeElement?.id === "search"
  box.replaceChildren(
    el("p", {}, "Tick every ", word("net"), " that switches ", word("fast"), ". Only these are checked. PCBSense guesses from the names, and it can be wrong."),
    nets.length > 12 ? el("input", { type: "search", id: "search", placeholder: "Find a net", "aria-label": "Find a net", value: search, oninput: (e) => { search = e.target.value; fill() } }) : "",
    list,
    el("details", { open: Object.keys(state.choices.limits).length > 0 }, el("summary", {}, "Limits"),
      ...Object.entries(LIMITS).map(([key, [text, min, max]]) => {
        const value = el("output", {}, `${limits[key]} mm`)
        return el("div", { class: "row slider" }, el("label", { for: key }, text), el("input", {
          type: "range", id: key, min, max, step: 0.5, value: limits[key],
          oninput: (e) => { value.textContent = `${e.target.value} mm` },
          onchange: (e) => { state.choices.limits[key] = +e.target.value; recheck() },
        }), value)
      }),
      Object.keys(limits).some((k) => limits[k] !== normal[k]) ? el("button", { type: "button", onclick: () => { state.choices.limits = {}; recheck() } }, "Back to normal") : ""),
    el("button", { type: "button", onclick: () => save("settings", "pcbsense.toml", "text/plain") }, "Save these settings"),
    el("p", { class: "small" }, "They work with the command line too: --config pcbsense.toml"))
  fill()
  if (hadFocus) { $("search")?.focus(); $("search")?.setSelectionRange(search.length, search.length) }
}

// ---------------------------------------------------------------- first power-on
function renderChecklist() {
  const key = `pcbsense:${state.data.file}`
  let ticked = []
  try { ticked = JSON.parse(localStorage.getItem(key)) ?? [] } catch { /* storage may be off */ }
  const items = state.data.checklist.flatMap((s) => s.items)
  const count = el("p", { class: "small" })
  const update = () => { count.textContent = `${items.filter((i) => ticked.includes(i)).length} of ${items.length} done. Your ticks are kept in this browser.` }
  $("checklist").replaceChildren(
    el("p", {}, "For the first time you switch this board on. The list uses the names on your own board."), count,
    ...state.data.checklist.flatMap((section) => [el("h3", {}, section.title), el("ul", { class: "ticks" }, ...section.items.map((item) =>
      el("li", {}, el("label", {}, el("input", {
        type: "checkbox", checked: ticked.includes(item),
        onchange: (e) => {
          ticked = e.target.checked ? [...ticked, item] : ticked.filter((i) => i !== item)
          try { localStorage.setItem(key, JSON.stringify(ticked)) } catch { /* storage may be off */ }
          update()
        },
      }), el("span", {}, item)))))]))
  update()
}

// ---------------------------------------------------------------- the guided start
const MISSIONS = [
  { on: "send", title: "Send a signal", text: () => ["This practice board has two mistakes. Press ", el("b", {}, "Send a signal"), " and watch how the ", word("return current"), " gets home."] },
  { on: "open", title: "Open the problem", text: () => ["It had to walk all the way around a slot. Tap the red ", el("b", {}, "1"), " on the board to read about it."] },
  { on: "repair-1", title: "Close the slot", text: () => ["The grey track /LED_EN cuts the ", word("ground copper"), " in two. Tap it on the board, or use ", el("b", {}, "Try a repair"), ", and take it off."] },
  { on: "repair-2", title: "Let copper between the pins", text: () => ["One left: a row of pins whose empty rings touch. In ", el("b", {}, "Try a repair"), ", make the clearance smaller until the problem is gone."] },
  { on: "repaired", title: "Check the real repair", text: () => ["Your ideas work. This board was really repaired that way. ", el("button", { type: "button", class: "strong", onclick: openRepaired }, "Open the repaired board")] },
]

function mission() {
  const box = $("guide")
  if (state.mission === null) return void (box.hidden = true)
  // Repairs count whenever they are made, in any order.
  if (state.mission >= 2 && state.mission <= 3 && repairing()) {
    const left = findings().map((f) => f.title).join()
    if (state.mission === 2 && !/USB/.test(left)) state.mission = 3
    if (state.mission === 3 && !left) state.mission = 4
  }
  const m = MISSIONS[state.mission]
  box.hidden = false
  box.replaceChildren(
    el("p", { class: "steps", "aria-label": `Step ${state.mission + 1} of ${MISSIONS.length}` },
      ...MISSIONS.map((_, i) => el("i", { class: i < state.mission ? "past" : i === state.mission ? "now" : "" }))),
    el("h2", {}, m.title), el("p", {}, ...m.text()),
    el("button", { type: "button", class: "link", onclick: () => { state.mission = null; mission() } }, "Skip the tour"))
}

function done(what) {
  if (state.mission === null || MISSIONS[state.mission].on !== what) return
  state.mission++
  mission()
}

async function openRepaired() {
  if (!(await openBoard(REPAIRED, await (await fetch(REPAIRED)).text()))) return
  $("guide").hidden = false
  $("guide").replaceChildren(el("h2", {}, "That is the whole idea"),
    el("p", {}, "Check, repair, check again. Now try it with a board of your own: in KiCad press B, save, and drop the file here."),
    el("button", { type: "button", class: "strong", onclick: () => $("file").click() }, "Open your board"))
}

// ---------------------------------------------------------------- tabs, files, start
function tab(name) {
  for (const button of document.querySelectorAll("[role=tab]")) {
    const on = button.id === `tab-${name}`
    button.setAttribute("aria-selected", on)
    button.tabIndex = on ? 0 : -1
    $(button.getAttribute("aria-controls")).hidden = !on
  }
  if (name === "repair") renderRepair()
}
document.querySelector("[role=tablist]").addEventListener("click", (e) => {
  if (e.target.role === "tab") tab(e.target.id.slice(4))
})
document.querySelector("[role=tablist]").addEventListener("keydown", (e) => {
  const step = { ArrowRight: 1, ArrowLeft: -1 }[e.key]
  if (!step) return
  const all = [...document.querySelectorAll("[role=tab]")]
  const next = all[(all.indexOf(document.activeElement) + step + all.length) % all.length]
  tab(next.id.slice(4))
  next.focus()
})

async function save(action, name, type) {
  if (!pythonReady && !local && !(await openBoard(state.name, state.text, { keep: true }))) return
  const answer = await ask(action, {}, "Writing the file")
  if (!answer) return
  const link = el("a", { href: URL.createObjectURL(new Blob([answer.text], { type })), download: name })
  link.click()
  setTimeout(() => URL.revokeObjectURL(link.href), 10000)
}

async function openFile(file) {
  if (!file) return
  if (!/\.kicad_pcb$/i.test(file.name)) return notice("This is not a KiCad board. Choose a file that ends in .kicad_pcb.")
  await openBoard(file.name, await file.text())
}

$("send").addEventListener("click", () => play())
$("layer").addEventListener("change", (e) => { state.layer = e.target.value; closeCard(); draw(); story() })
$("zoom").addEventListener("click", (e) => { if (e.target.dataset.zoom) view.zoom(+e.target.dataset.zoom) })
$("open").addEventListener("click", () => $("file").click())
$("file").addEventListener("change", (e) => { openFile(e.target.files[0]); e.target.value = "" })
$("practice").addEventListener("click", () => openPractice())
$("save-report").addEventListener("click", () => save("report", `${state.data.file.replace(/\.kicad_pcb$/i, "")}-report.html`, "text/html"))

let over = 0
addEventListener("dragenter", (e) => { e.preventDefault(); over++; $("drop").hidden = false })
addEventListener("dragleave", () => { if (--over <= 0) { over = 0; $("drop").hidden = true } })
addEventListener("dragover", (e) => e.preventDefault())
addEventListener("drop", (e) => { e.preventDefault(); over = 0; $("drop").hidden = true; openFile(e.dataTransfer.files[0]) })

const openPractice = async () => openBoard(PRACTICE, await (await fetch(PRACTICE)).text())

// With `pcbsense open board.kicad_pcb`, look every second and a half whether KiCad saved it again.
async function follow() {
  try {
    const answer = await watched(state.stamp)
    if (!answer.watching) return
    if (answer.text) {
      const first = state.stamp === "0"
      state.stamp = answer.stamp
      const same = state.name === answer.name
      if (first || same) {
        await openBoard(answer.name, answer.text, { keep: same })
        if (!first) story("KiCad saved the board. It has been checked again.")
      }
    }
  } catch (error) {
    notice(error.message)
  }
  setTimeout(follow, 1500)
}

$("private").textContent = local
  ? "Your board stays on this computer. Nothing is uploaded."
  : "Your board stays in this browser. Nothing is uploaded."

if (local) {
  const { watching } = await watched("none").catch((error) => { notice(error.message); return {} })
  if (watching) await follow()
  else await openPractice()
} else {
  const ready = await readyMade().catch(() => null)
  const text = await (await fetch(PRACTICE)).text()
  if (ready) {
    Object.assign(state, { name: PRACTICE, text, choices: freshChoices() })
    show(ready, { newBoard: true })
    // Load Python quietly now, so that the first repair does not have to wait.
    call("open", { name: PRACTICE, text }).then(() => { if (state.name === PRACTICE) pythonReady = true }, () => {})
  } else await openPractice()
}
document.documentElement.dataset.ready = "yes"
