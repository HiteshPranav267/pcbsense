import { call, local, readyMade, watched } from "./backend.js"
import { BoardView, blockers } from "./board.js"
import { SolidView } from "./solid.js"

const $ = (id) => document.getElementById(id)
const PRACTICE = "demo.kicad_pcb", REPAIRED = "demo-fixed.kicad_pcb", POWER = "demo-power.kicad_pcb"
const POWER_RAILS = {
  "+5V": { source: "J1", loads: { J2: 2, U1: 0.5 } },
  "+3V3": { source: "U1", loads: { U2: 0.5 } },
}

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
  "voltage drop": "A track is a small resistor. Current through it uses up a bit of voltage (Ohm's law), and that bit is missing at the chip.",
  "supply net": "The copper that brings power to the chips, such as +5V or +3V3.",
  "capacitor": "A small store of charge. Next to a chip's supply pin, it delivers the short bursts of current that a long track is too slow for. Engineers call this decoupling.",
  "refill": "KiCad works out the ground copper again when you press B. Do this after every change, and then save.",
}
const word = (term, shown = term) => el("button", {
  type: "button", class: "term",
  onclick: () => { $("term").replaceChildren(el("strong", {}, term), el("p", {}, WORDS[term])); $("term").showPopover() },
}, shown)

const state = {
  data: null, original: null, open: 0, stamp: "0", source: null, name: "",
  layer: "", choices: null, mission: null, reading: false,
}
const freshChoices = () => ({ fast: [], ignore: [], limits: {}, rails: {}, gerber: { names: {}, layers: {} }, whatif: { removed: [], clearance: null, widths: {} } })

const findings = (data = state.data) => data.results.flatMap((r) => r.findings)
const problems = (data = state.data) => findings(data).filter((f) => f.severity !== "info")
const label = (name) => state.data.scene.nets.find((n) => n.name === name)?.label ?? name
const plural = (n, one, many = one + "s") => `${n} ${n === 1 ? one : many}`

const touch = { onPick: (hit) => pick(hit), onFinding: (i) => openFinding(i) }
const flat = new BoardView($("board"), touch)
const solid = new SolidView($("space"), { ...touch, onLost: () => look("flat") })
let view = flat // the one that is on the screen
if (!solid.gl) $("look").hidden = true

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

// source: the text of a .kicad_pcb file, or the files of a Gerber set: { name: base64 }
async function openBoard(name, source, { keep = false, rails = {}, layers = null } = {}) {
  const choices = keep ? state.choices : { ...freshChoices(), rails }
  if (layers) choices.gerber.layers = layers
  const loading = local || pythonReady ? "Checking the board" : "Starting the checker. The first time takes a few seconds"
  const data = typeof source === "string"
    ? await ask("open", { name, text: source, choices }, loading)
    : await ask("open_files", { name, files: source, choices }, loading)
  pythonReady ||= !!data
  if (!data) return false
  if (data.question) {
    askLayers(data, (given) => openBoard(name, source, { keep, rails, layers: given }))
    return false
  }
  Object.assign(state, { name, source, choices })
  show(data, { newBoard: !keep })
  return true
}
let pythonReady = false

// Ask again with the choices on the page: nets, limits and tried-out repairs.
async function recheck() {
  if (!pythonReady && !local) return openBoard(state.name, state.source, { keep: true })
  const data = await ask("check", state.choices, "Checking again")
  if (data) show(data)
}

const repairing = () => {
  const { removed, clearance, widths } = state.choices.whatif
  return removed.length > 0 || clearance !== null || Object.keys(widths).length > 0
}

// ---------------------------------------------------------------- showing an answer
function show(data, { newBoard = false } = {}) {
  state.data = data
  if (!repairing()) state.original = data
  const names = data.scene.layers.map((l) => l.name)
  if (newBoard) {
    state.open = 0
    state.reading = false
    state.drafts = {}
    state.added = []
    state.layer = findings()[0]?.layer ?? names.find((n) => data.routes.some((r) => r.layer === n)) ?? names[0]
    // Many layers at once are hard to read, so a board with more than four starts with two.
    solid.all = $("show-all").checked = names.length <= 4
    $("all-layers").hidden = names.length < 3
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
  if (newBoard) view === solid ? solid.enter(+$("apart").value) : view.fit()
  verdict()
  renderProblems()
  renderRepair()
  renderSettings()
  renderCurrents(newBoard)
  renderChecklist()
  story()
  mission()
}

function draw() {
  view.draw(state.data, state.layer, below(state.layer))
  $("depth").hidden = view !== solid
  const key = (name, on) => { $("key").querySelector(`.k-${name}`).parentElement.hidden = !on }
  key("gap", problems().length)
  key("unnamed", shownLayers().some((l) => l.unnamed.length))
  key("power", state.data.scene.layers.some((l) => below(state.layer).includes(l.name) && l.power.length))
}

const shownLayers = () => {
  const names = below(state.layer)
  return state.data.scene.layers.filter((l) => names.length ? names.includes(l.name) : l.name === state.layer)
}

// The planes next to this layer: named by a finding, or else the neighbour with most ground.
function below(layer) {
  const named = findings().find((f) => f.layer === layer && f.reference_layers.length)
  if (named) return named.reference_layers
  const { layers } = state.data.scene, i = layers.findIndex((l) => l.name === layer)
  const size = (l) => [...l.ground, ...l.unnamed.flatMap(([, , rings]) => rings)].reduce((sum, ring) => sum + ring.length, 0)
  const next = [layers[i + 1], layers[i - 1]].filter((l) => l && size(l))
  return next.length ? [next[0].name] : []
}

// ---------------------------------------------------------------- flat or 3D
function look(name) {
  const next = name === "solid" ? solid : flat
  if (next === view) return
  view.stop()
  view = next
  $("board").toggleAttribute("hidden", view === solid)
  $("space").hidden = view === flat
  for (const b of $("look").children) b.setAttribute("aria-pressed", b.dataset.look === name)
  closeCard()
  draw()
  if (view === solid) solid.enter(+$("apart").value)
  story(view === solid ? "Drag to turn the board, or use the right mouse button or two fingers to move it. How high the parts are is only sketched, because the board file does not say it." : undefined)
}
$("look").addEventListener("click", (e) => { if (e.target.dataset.look) look(e.target.dataset.look) })
$("apart").value = 0.6
$("apart").addEventListener("input", (e) => solid.pull(+e.target.value))
$("show-parts").addEventListener("change", (e) => { solid.parts = e.target.checked; solid.ask() })
$("show-all").addEventListener("change", (e) => { solid.all = e.target.checked; solid.ask() })

function verdict() {
  const [ground, power, caps] = state.data.results
  const now = problems().length
  const box = $("verdict")
  const nothing = state.data.results.every((r) => r.status === "not checked")
  const complete = ground.status === "checked" && caps.status === "checked" && (power.status === "checked" || !given().length)
  box.className = nothing ? "unsure" : now ? "bad" : complete ? "good" : "unsure"
  if (nothing) {
    box.textContent = "Not checked. This is not a pass."
  } else if (repairing()) {
    const before = problems(state.original).length
    box.textContent = now < before
      ? now ? `With your repair: ${plural(now, "problem")} instead of ${before}.` : "Your repair works: no problems left."
      : `With your repair there ${now === 1 ? "is" : "are"} still ${plural(now, "problem")}.`
  } else if (now) {
    box.textContent = `${plural(now, "problem")} on this board.`
  } else {
    const nets = state.data.nets.filter((n) => n.fast).length, said = []
    if (ground.status !== "not checked") said.push(`No ground gaps under the ${plural(nets, "fast net")} that ${nets === 1 ? "was" : "were"} checked${ground.status === "checked" ? "" : ", but the check is not complete"}.`)
    if (power.status !== "not checked") said.push("The supply tracks can carry the currents you gave.")
    said.push({ "not checked": "The capacitors were not checked.", checked: "Every supply pin has a capacitor close by." }[caps.status] ?? "Some supply pins could not be checked for a capacitor.")
    box.textContent = said.join(" ")
  }
}

const given = () => state.data.rails.filter((r) => r.given)

// ---------------------------------------------------------------- problems
const LEVEL = { high: "serious", medium: "worth fixing", low: "probably fine", info: "good to know" }

function renderProblems() {
  const box = $("problems")
  const { results, warnings } = state.data
  const [ground, power, caps] = results
  // Without currents the power check has nothing to say yet. That is an invitation, not a warning.
  const said = [ground, ...(given().length ? [power] : []), ...(caps.status === "not checked" ? [] : [caps])]
  // How to name copper is asked at the top of this page, so the hints for the command line can go.
  const forFile = (text) => state.data.unnamed.length && /^These files do not say|\[gerber\.names\]/.test(text)
  const notes = [...warnings, ...said.flatMap((r) => (r.status === "not checked" ? [r.summary, ...r.notes] : r.notes))]
  box.replaceChildren(...notes.filter((n) => !forFile(n)).map((n) => el("p", { class: "note" }, n)))
  if (ground.status === "not checked" && /fast net/.test(ground.summary)) box.append(el("button", { type: "button", onclick: () => tab("settings") }, "Choose the fast nets"))
  findings().forEach((f, i) => {
    const supply = f.rule_id.startsWith("PWR")
    const level = f.confidence === "high" ? "" : `, ${f.confidence} confidence${f.rule_id.startsWith("GND") ? " that this net is fast" : ""}`
    const item = el("details", { name: "finding", "data-finding": i, open: i === state.open && state.reading },
      el("summary", { onclick: (e) => { e.preventDefault(); item.open ? (item.open = false) : openFinding(i) } },
        el("b", { class: `no ${f.severity}` }, String(i + 1)), el("span", {}, f.title, el("small", {}, LEVEL[f.severity] + level))),
      el("div", { class: "actions" },
        f.return_paths.length && f.severity !== "info" ? el("button", { type: "button", class: "strong", onclick: () => { openFinding(i); play() } }, "Show me") : null,
        f.rule_id === "GND-GAP" && !state.data.gerber ? el("button", { type: "button", onclick: () => { state.open = i; tab("repair") } }, "Try a repair") : null,
        supply ? el("button", { type: "button", class: "strong", onclick: () => tab("repair") }, "Try a wider track") : null),
      ...parts([["What is wrong", f.what], ["How to fix it", f.fix]]),
      el("details", { class: "more" }, el("summary", {}, "Why it matters, and how to test it"), ...parts([["Why it matters", f.why], ["How to test it", f.bench_test]])),
      el("p", { class: "small" }, `Measured: ${f.measured}. ${f.x === null ? f.layer : `${state.data.gerber ? "In your Gerber viewer" : "In KiCad"}: ${f.layer}, x ${f.x.toFixed(2)} mm, y ${(state.data.gerber ? -f.y : f.y).toFixed(2)} mm`}.`))
    box.append(item)
  })
  if (!ground.findings.length && ground.status !== "not checked") {
    box.append(el("p", {}, "Every fast signal that was checked has ", word("ground copper", "ground"), " under it all the way. Send a signal to see it."))
    box.append(el("p", {}, "PCBSense can only check nets it knows to be fast. Look through the list under ", el("button", { type: "button", class: "link", onclick: () => tab("settings") }, "Fast nets"), "."))
  }
  if (power.status === "not checked" && !given().length) {
    box.append(
      el("h3", {}, "Supply tracks: not checked yet"),
      el("p", {}, "Say how much current each part takes, and PCBSense finds supply tracks that get hot or lose too much voltage."),
      el("button", { type: "button", onclick: () => tab("currents") }, "Enter the currents"))
  }
  if (caps.status === "not checked") {
    box.append(
      el("h3", {}, "Capacitors: not checked"),
      el("p", {}, "Every chip needs a ", word("capacitor"), ` next to its supply pins. ${caps.summary}`),
      ...caps.notes.map((n) => el("p", {}, n)))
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
  const rail = state.data.rails.find((r) => r.name === hit.net && (r.power || r.given))
  if (state.data.unnamed.includes(hit.net) || mine(hit.net)) return nameCard(hit, net)
  $("card").replaceChildren(
    el("button", { type: "button", class: "close", "aria-label": "Close", onclick: closeCard }, "×"),
    el("strong", {}, label(hit.net)),
    el("p", {}, plane ? `This track runs on ${hit.layer}, in the ground copper. It cuts a slot into it.`
      : rail && !net?.fast ? `On ${hit.layer}. It is a supply net. ${rail.given ? "You gave its currents." : "Its currents are not known yet."}`
      : net?.fast ? `On ${hit.layer}. It was checked as a fast net: ${net.reason}.`
      : `On ${hit.layer}. It was not checked, because it does not look fast.`),
    el("div", { class: "actions" },
      plane && !state.data.gerber ? el("button", { type: "button", class: "strong", onclick: () => remove(hit.net, hit.layer) }, "Take it off this layer") : null,
      !plane && net?.fast ? el("button", { type: "button", class: "strong", onclick: () => { closeCard(); play(hit.net) } }, "Send a signal") : null,
      rail ? el("button", { type: "button", class: plane ? "" : "strong", onclick: () => { closeCard(); showRail(rail.name) } }, rail.given ? "See its currents" : "Enter its currents") : null,
      !plane && net && !rail ? el("button", { type: "button", onclick: () => setFast(hit.net, !net.fast) }, net.fast ? "It is not fast" : "It is fast, check it") : null))
  $("card").hidden = false
}

// ---------------------------------------------------------------- Gerber files: names and layers
const mine = (net) => Object.hasOwn(state.choices.gerber.names, net)
const placeOf = (hit) => hit.place ?? `${hit.layer} ${hit.at[0].toFixed(3)} ${(-hit.at[1]).toFixed(3)}`

// Everything that was said about the old name now belongs to the new one.
function rename(from, to, place) {
  const { choices } = state, { names } = choices.gerber
  if (place) names[to] = [...(names[to] ?? []), place]
  for (const list of ["fast", "ignore"]) choices[list] = choices[list].map((n) => (n === from ? to : n))
  if (choices.rails[from]) { choices.rails[to] = choices.rails[from]; delete choices.rails[from] }
  recheck()
}

function nameCard(hit, net) {
  const old = hit.net, given = mine(old)
  const input = el("input", { type: "text", "aria-label": "Name of this copper", placeholder: "Name, e.g. USB_D+", maxlength: 60 })
  const isGround = () => rename(old, "GND", placeOf(hit))
  $("card").replaceChildren(
    el("button", { type: "button", class: "close", "aria-label": "Close", onclick: closeCard }, "×"),
    el("strong", {}, label(old)),
    el("p", {}, given ? `You gave this copper its name. It is on ${hit.layer}.`
      : `This ${hit.area ? "copper area" : "track"} is on ${hit.layer}. The Gerber files do not say its name, so PCBSense gave it a number.`),
    el("div", { class: "actions" },
      given ? el("button", { type: "button", onclick: () => { delete state.choices.gerber.names[old]; recheck() } }, "Take the name away")
        : el("button", { type: "button", class: hit.area ? "strong" : "", onclick: isGround }, "This is ground"),
      net ? el("button", { type: "button", class: hit.area || net.fast ? "" : "strong", onclick: () => setFast(old, !net.fast) }, net.fast ? "It is not fast" : "It is fast, check it") : null),
    given ? "" : el("form", { onsubmit: (e) => { e.preventDefault(); const name = input.value.trim(); if (name) rename(old, name, placeOf(hit)) } },
      input, el("button", { type: "submit" }, "Name it")))
  $("card").hidden = false
}

// Without names nothing can be checked, so ask for the two that matter: ground and a fast signal.
function askNames() {
  const { gerber, unnamed, largest, scene, nets } = state.data
  if (!gerber || !unnamed.length || state.mission !== null) return
  const box = $("guide"), hasGround = scene.nets.some((n) => n.kind === "ground")
  const why = "Gerber files show the copper, but these do not say what each piece is called. "
  if (!hasGround) {
    const names = scene.layers.map((l) => l.name), at = largest ? names.indexOf(largest.layer) : -1
    box.replaceChildren(el("h2", {}, "Which copper is ground?"),
      el("p", {}, why, largest ? `The largest piece is on ${largest.layer}, ${largest.area} mm². It is often ground, but only you can say so.` : "Tap a ground track or pad on the board."),
      largest ? el("div", { class: "actions" },
        el("button", { type: "button", onclick: () => {
          state.layer = $("layer").value = names[at + 1] ?? names[at - 1] ?? names[at]
          closeCard(); draw(); view.fit()
          pick({ net: largest.net, layer: largest.layer, place: largest.place, area: true })
        } }, "Show it to me"),
        el("button", { type: "button", class: "strong", onclick: () => rename(largest.net, "GND", largest.place) }, "Yes, it is ground")) : "",
      el("p", { class: "small" }, "If it is not, tap the right copper on the board."))
  } else if (!nets.some((n) => n.fast)) {
    box.replaceChildren(el("h2", {}, "Which tracks are fast?"),
      el("p", {}, "Now tap a track that carries a ", word("fast"), " signal, such as USB or a clock, and press ", el("b", {}, "It is fast, check it"), "."))
  } else return void (box.hidden = true)
  box.hidden = false
  box.append(el("p", { class: "small" }, "Less work: export again as Gerber X2, or add an IPC-D-356 netlist. Then all names are in the files."))
}

function askLayers({ question, files }, answer) {
  const box = $("guide")
  const count = files.filter((f) => !["skip", "drill", "outline"].includes(f.layer)).length
  const choice = [["", "Choose"], ["F.Cu", "Top copper"], ...Array.from({ length: Math.max(count, 4) }, (_, i) => [`In${i + 1}.Cu`, `Inner copper ${i + 1}`]),
    ["B.Cu", "Bottom copper"], ["outline", "Edge of the board"], ["drill", "Holes"], ["skip", "Not needed"]]
  const selects = files.map((f, i) => el("select", { id: `file-${i}` }, ...choice.map(([value, text]) => el("option", { value, selected: value === f.layer }, text))))
  const go = el("button", { type: "button", class: "strong", onclick: () => {
    if (selects.some((s) => !s.value)) return notice("Choose something for every file. Files that are not copper, edge or holes are not needed.")
    box.hidden = true
    answer(Object.fromEntries(files.map((f, i) => [f.name, selects[i].value])))
  } }, "Check the board")
  // The unclear ones first. Most of the others are already right.
  const order = files.map((_, i) => i).sort((a, b) => !!files[a].layer - !!files[b].layer)
  box.replaceChildren(el("h2", {}, "Which file is which layer?"), el("p", {}, `${question.replace(/\.$/, "")}. Inner copper 1 is the one next to the top.`),
    el("div", { class: "files" }, ...order.map((i) => el("div", { class: "row" }, el("label", { for: `file-${i}` }, files[i].name), selects[i]))), go)
  box.hidden = false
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

const NOT_HERE = "This page cannot move or add parts. Do that in KiCad, save, and check the board again."

function renderRepair() {
  const box = $("repair"), original = state.original
  // The gap that is being repaired may be gone now, so look for its neighbours on the real board.
  const gaps = findings(original).filter((f) => f.rule_id === "GND-GAP")
  const rails = given().filter((r) => r.width !== null && state.data.results[1].loads.some((l) => l.net === r.name))
  if (state.data.gerber) gaps.length = 0
  if (state.data.gerber && !rails.length) {
    box.replaceChildren(el("p", {}, "Gerber files hold the finished copper, so a repair cannot be tried on them. Make the change in your board program, export again, and drop the new files here. Your names are kept if you open them with pcbsense open."))
    return
  }
  if (!gaps.length && !rails.length) {
    box.replaceChildren(el("p", {}, findings(original).length ? NOT_HERE : "There is nothing to repair on this board."))
    return
  }
  const target = findings()[state.open]?.rule_id === "GND-GAP" ? findings()[state.open] : null
  const near = target ? blockers(state.data.scene, target) : []
  box.replaceChildren(el("p", {}, "Try an idea here before you change the board in KiCad. Your file is not touched."))
  const widthFirst = findings()[state.open]?.rule_id.startsWith("PWR")
  if (widthFirst) repairWidths(box, rails)
  if (gaps.length) repairGaps(box, original, near, target)
  if (!widthFirst) repairWidths(box, rails)
  if (findings(original).some((f) => f.rule_id.startsWith("CAP"))) box.append(el("p", { class: "small" }, NOT_HERE))
  if (repairing()) {
    box.append(
      el("button", { type: "button", onclick: () => { state.choices.whatif = freshChoices().whatif; recheck() } }, "Undo all"),
      el("p", { class: "small" }, "This is a quick estimate of the new copper. To be sure, make the change in KiCad, ", word("refill"), ", save, and check the board again."))
  }
}

function repairWidths(box, rails) {
  if (!rails.length) return
  const { widths } = state.choices.whatif
  box.append(el("h3", {}, "Make a supply track wider"))
  for (const rail of rails) {
    const now = widths[rail.name] ?? rail.width
    const value = el("output", {}, `${now.toFixed(2)} mm`)
    const slider = el("input", {
      type: "range", id: `width-${rail.name}`, min: rail.width, max: Math.max(3, rail.width * 2), step: 0.05, value: now,
      oninput: () => { value.textContent = `${(+slider.value).toFixed(2)} mm` },
      onchange: () => {
        if (slider.value - rail.width < 0.01) delete widths[rail.name]
        else widths[rail.name] = +slider.value
        recheck()
      },
    })
    const close = state.data.too_close.find((c) => c.net === rail.name)
    box.append(
      el("div", { class: "row slider" }, el("label", { for: `width-${rail.name}` }, `${rail.label}, at least`), slider, value),
      ...lost(rail.name),
      close ? el("p", { class: "note" }, `No room: at this width it comes closer than 0.2 mm to ${close.others.slice(0, 4).map(label).join(", ")}${close.others.length > 4 ? ` and ${close.others.length - 4} more` : ""}.`)
        : widths[rail.name] ? el("p", { class: "small" }, "It does not come too close to other tracks and pins.") : "")
  }
}

function repairGaps(box, original, near, target) {
  const { whatif } = state.choices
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

// ---------------------------------------------------------------- currents
const millivolts = (v) => { const mv = v * 1000; return mv < 1 ? mv.toFixed(1) : String(+mv.toPrecision(2)) }

// One line for each part that takes current from this net.
function lost(net) {
  return state.data.results[1].loads.filter((l) => l.net === net).map((l) => el("p", { class: "small" },
    `${l.part} gets ${millivolts(l.drop_low)} to ${millivolts(l.drop_high)} mV less than ${l.source}`,
    l.volts ? ` (${((100 * l.drop_low) / l.volts).toFixed(1)} to ${((100 * l.drop_high) / l.volts).toFixed(1)} %).` : "."))
}

function draft(rail) {
  return state.drafts[rail.name] ??= {
    source: rail.given?.source ?? "", volts: rail.given?.volts ?? "",
    loads: Object.fromEntries(Object.entries(rail.given?.loads ?? {}).map(([part, amps]) => [part, +(amps * 1000).toPrecision(6)])),
  }
}

// Only a net with a source and at least one current is sent to the checker.
function applyDraft(rail) {
  const { source, volts, loads } = draft(rail)
  const amps = Object.fromEntries(Object.entries(loads).filter(([part, mA]) => part !== source && +mA > 0).map(([part, mA]) => [part, mA / 1000]))
  const ready = source && Object.keys(amps).length
  if (!ready && !rail.given) return
  state.choices.rails[rail.name] = ready ? { source, loads: amps, volts: +volts > 0 ? +volts : null } : null
  recheck()
}

function renderCurrents(fresh) {
  const box = $("currents"), { rails, file } = state.data
  const fill = () => {
    for (const p of box.querySelectorAll("[data-net]")) {
      const rail = rails.find((r) => r.name === p.dataset.net)
      p.replaceChildren(...(rail?.given ? lost(rail.name) : []))
    }
  }
  // Do not rebuild a form while someone types in it.
  if (!fresh && box.contains(document.activeElement)) return fill()
  const shown = rails.filter((r) => r.power || r.given || state.added.includes(r.name))
  const others = rails.filter((r) => !shown.includes(r))
  if (state.data.gerber && !rails.length) {
    box.replaceChildren(el("p", {}, "These Gerber files do not say which pad belongs to which part, so there is nothing to fill in here. Export them as Gerber X2, or add an IPC-D-356 netlist."))
    return
  }
  box.replaceChildren(
    el("p", {}, "The board file does not say how much current flows. You know it, or the datasheets do. Fill in one ", word("supply net"), " and PCBSense works out how much goes through each track, how warm it gets, and the ", word("voltage drop"), "."),
    file === POWER ? "" : el("button", { type: "button", onclick: openPower }, "Show me on a practice board"),
    ...shown.map(railForm),
    others.length ? el("select", {
      "aria-label": "Add another net",
      onchange: (e) => { state.added.push(e.target.value); state.openRail = e.target.value; e.target.blur(); renderCurrents(true) },
    }, el("option", { value: "" }, "Add another net"), ...others.map((r) => el("option", { value: r.name }, r.label))) : "",
    given().length ? el("button", { type: "button", onclick: () => save("settings", "pcbsense.toml", "text/plain") }, "Save these settings") : "",
    el("p", { class: "small" }, "Only the supply side is worked out. The way back through ground loses a little more."))
  fill()
}

function railForm(rail) {
  const mine = draft(rail)
  // A capacitor takes no steady current, so it is not asked about.
  const parts = rail.parts.filter((p) => !/^C\d/.test(p.ref))
  const loads = el("ul", { class: "nets amps" })
  const list = () => loads.replaceChildren(...parts.filter((p) => p.ref !== mine.source).map((p) => el("li", {}, el("label", {},
    el("span", {}, p.ref, el("small", {}, p.value)),
    el("input", {
      type: "number", min: 0, step: "any", inputmode: "decimal", placeholder: "0", value: mine.loads[p.ref] ?? "",
      oninput: (e) => { mine.loads[p.ref] = e.target.value },
      onchange: () => applyDraft(rail),
    }), "mA"))))
  list()
  const id = `rail-${rail.name}`
  const item = el("details", { "data-rail": rail.name, open: state.openRail === rail.name || (!!rail.given && given().length < 4) },
    el("summary", {}, el("span", {}, rail.label, el("small", {}, rail.given ? `from ${rail.given.source}` : `${plural(rail.parts.length, "part")}, no current given`))),
    el("div", { class: "row" }, el("label", { for: id }, "The power comes from"),
      el("select", { id, onchange: (e) => { mine.source = e.target.value; list(); applyDraft(rail) } },
        el("option", { value: "" }, "Choose a part"),
        ...parts.map((p) => el("option", { value: p.ref, selected: p.ref === mine.source }, p.value ? `${p.ref} (${p.value})` : p.ref)))),
    rail.volts === null ? el("div", { class: "row" }, el("label", { for: `${id}-volts` }, "Its voltage"), el("span", {}, el("input", {
      type: "number", id: `${id}-volts`, min: 0, step: "any", inputmode: "decimal", value: mine.volts,
      oninput: (e) => { mine.volts = e.target.value }, onchange: () => applyDraft(rail),
    }), " V")) : "",
    el("p", {}, "How much does each part take at most?"), loads,
    el("div", { "data-net": rail.name }))
  return item
}

function showRail(name) {
  state.openRail = name
  if (!state.data.rails.find((r) => r.name === name).power) state.added.push(name)
  tab("currents")
  renderCurrents(true)
  $("currents").querySelector(`[data-rail="${CSS.escape(name)}"]`)?.scrollIntoView({ block: "nearest" })
}

async function openPower() {
  const text = await (await fetch(POWER)).text()
  if (!(await openBoard(POWER, text, { rails: structuredClone(POWER_RAILS) }))) return
  $("guide").hidden = false
  $("guide").replaceChildren(el("h2", {}, "A lamp, a radio and four mistakes"),
    el("p", {}, "An LED strip on J2 takes 2 A, and the radio U2 takes 0.5 A. Open a problem to see which track is too thin, then press ", el("b", {}, "Try a wider track"), ". Problem 4 is of another kind: the ", word("capacitor"), " for the radio sits at the wrong end of the board."))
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
  { on: "open", title: "Open the problem", text: () => ["It had to walk all the way around a slot. Tap the red ", el("b", {}, "1"), " on the board to read about it.", view === flat && solid.gl ? " Press 3D above the board to see the loop it makes." : ""] },
  { on: "repair-1", title: "Close the slot", text: () => ["The grey track /LED_EN cuts the ", word("ground copper"), " in two. Tap it on the board, or use ", el("b", {}, "Try a repair"), ", and take it off."] },
  { on: "repair-2", title: "Let copper between the pins", text: () => ["One left: a row of pins whose empty rings touch. In ", el("b", {}, "Try a repair"), ", make the clearance smaller until the problem is gone."] },
  { on: "repaired", title: "Check the real repair", text: () => ["Your ideas work. This board was really repaired that way. ", el("button", { type: "button", class: "strong", onclick: openRepaired }, "Open the repaired board")] },
]

function mission() {
  const box = $("guide")
  if (state.mission === null) {
    box.hidden = true
    return askNames()
  }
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
    el("p", {}, "Check, repair, check again. Now try it with a board of your own: in KiCad press B, save, and drop the file here. Gerber files work too, as a .zip or a folder."),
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
  if (!pythonReady && !local && !(await openBoard(state.name, state.source, { keep: true }))) return
  const answer = await ask(action, {}, "Writing the file")
  if (!answer) return
  const link = el("a", { href: URL.createObjectURL(new Blob([answer.text], { type })), download: name })
  link.click()
  setTimeout(() => URL.revokeObjectURL(link.href), 10000)
}

const MOST_BYTES = 200e6
const base64 = (file) => new Promise((done, failed) => {
  const reader = new FileReader()
  reader.onload = () => done(reader.result.slice(reader.result.indexOf(",") + 1))
  reader.onerror = () => failed(reader.error)
  reader.readAsDataURL(file)
})

// list: [name, file] pairs. One KiCad board, or everything that belongs to a set of Gerber files.
async function openFiles(list, folder = "") {
  if (!list.length) return
  if (list.length === 1 && /\.kicad_pcb$/i.test(list[0][0])) return openBoard(list[0][1].name, await list[0][1].text())
  if (list.reduce((sum, [, file]) => sum + file.size, 0) > MOST_BYTES) return notice("This is too much. Give only the folder or .zip with the Gerber files.")
  try {
    const files = Object.fromEntries(await Promise.all(list.map(async ([name, file]) => [name, await base64(file)])))
    await openBoard(folder || (list.length === 1 ? list[0][1].name : "Gerber files"), files)
  } catch {
    notice("The files could not be read. Try again.")
  }
}

// What was dropped. Folders are opened too, two levels deep.
async function dropped(transfer) {
  const entries = [...transfer.items].map((i) => i.webkitGetAsEntry?.()).filter(Boolean)
  if (!entries.length) return openFiles([...transfer.files].map((f) => [f.name, f]))
  const list = []
  const walk = async (entry, path, depth) => {
    if (entry.isFile) return void list.push([path + entry.name, await new Promise((done, failed) => entry.file(done, failed))])
    if (depth > 2 || list.length > 500) return
    const reader = entry.createReader()
    for (;;) { // it hands out at most 100 at a time
      const some = await new Promise((done, failed) => reader.readEntries(done, failed))
      if (!some.length) return
      for (const inner of some) await walk(inner, depth ? `${path}${entry.name}/` : path, depth + 1)
    }
  }
  try {
    for (const entry of entries) await walk(entry, "", 0)
  } catch {
    return notice("The folder could not be read. Try the files as a .zip.")
  }
  const [only] = entries
  await openFiles(list, entries.length === 1 && only.isDirectory ? only.name : "")
}

$("send").addEventListener("click", () => play())
$("layer").addEventListener("change", (e) => { state.layer = e.target.value; closeCard(); draw(); story() })
$("zoom").addEventListener("click", (e) => { if (e.target.dataset.zoom) view.zoom(+e.target.dataset.zoom) })
$("open").addEventListener("click", () => $("file").click())
$("file").addEventListener("change", (e) => { openFiles([...e.target.files].map((f) => [f.name, f])).finally(() => { e.target.value = "" }) })
$("practice").addEventListener("click", () => openPractice())
$("save-report").addEventListener("click", () => save("report", `${state.data.file.replace(/\.(kicad_pcb|zip)$/i, "")}-report.html`, "text/html"))

let over = 0
addEventListener("dragenter", (e) => { e.preventDefault(); over++; $("drop").hidden = false })
addEventListener("dragleave", () => { if (--over <= 0) { over = 0; $("drop").hidden = true } })
addEventListener("dragover", (e) => e.preventDefault())
addEventListener("drop", (e) => { e.preventDefault(); over = 0; $("drop").hidden = true; dropped(e.dataTransfer) })

const openPractice = async () => openBoard(PRACTICE, await (await fetch(PRACTICE)).text())

// With `pcbsense open board.kicad_pcb`, look every second and a half whether KiCad saved it again.
async function follow() {
  try {
    const answer = await watched(state.stamp)
    if (!answer.watching) return
    if (answer.text || answer.files) {
      const first = state.stamp === "0"
      state.stamp = answer.stamp
      const same = state.name === answer.name
      if (first || same) {
        await openBoard(answer.name, answer.text ?? answer.files, { keep: same && !!state.choices })
        if (!first) story(answer.text ? "KiCad saved the board. It has been checked again." : "The files have changed. The board has been checked again.")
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
    Object.assign(state, { name: PRACTICE, source: text, choices: freshChoices() })
    show(ready, { newBoard: true })
    // Load Python quietly now, so that the first repair does not have to wait.
    call("open", { name: PRACTICE, text }).then(() => { if (state.name === PRACTICE) pythonReady = true }, () => {})
  } else await openPractice()
}
document.documentElement.dataset.ready = "yes"
