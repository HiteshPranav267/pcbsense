// Talks to the Python code. There are two ways, and the page works the same with both:
//   server  `pcbsense open` runs on this computer and answers requests
//   worker  on the web, the same Python code runs inside the browser (Pyodide)
const secret = document.querySelector('meta[name="pcbsense-secret"]').content
export const local = !secret.startsWith("{{")

async function fromServer(path, body) {
  let answer
  try {
    answer = await fetch(path, {
      method: body === undefined ? "GET" : "POST",
      headers: { "X-PCBSense": secret },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
  } catch {
    throw new Error("PCBSense has stopped. Start it again in the terminal, then reload this page.")
  }
  const data = await answer.json()
  if (data.error) throw new Error(data.error)
  return data
}

let worker
let count = 0
const waiting = new Map()

function startWorker() {
  worker = new Worker("worker.js", { type: "module" })
  worker.onmessage = ({ data }) => {
    const [resolve, reject] = waiting.get(data.id)
    waiting.delete(data.id)
    if (data.error) reject(new Error(data.error))
    else resolve(JSON.parse(data.answer))
  }
  worker.onerror = () => {
    for (const [, reject] of waiting.values()) {
      reject(new Error("The checker could not start in this browser. A current Chrome, Edge, Firefox or Safari should work."))
    }
    waiting.clear()
  }
}

export function call(action, body) {
  if (local) return fromServer(`call/${action}`, body)
  if (!worker) startWorker()
  return new Promise((resolve, reject) => {
    waiting.set(++count, [resolve, reject])
    worker.postMessage({ id: count, action, body: JSON.stringify(body) })
  })
}

export const watched = (since) => fromServer(`watched?since=${since}`)

// On the web the practice board's result is ready made, so the page is useful at once
// while Python is still loading. It was written by the same code when the page was built.
export async function readyMade() {
  if (local) return null
  const answer = await fetch("demo.json")
  return answer.ok ? answer.json() : null
}
