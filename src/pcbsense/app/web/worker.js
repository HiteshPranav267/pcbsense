// Runs PCBSense in the browser. Everything comes from this site, and nothing is sent anywhere.
import { loadPyodide } from "./pyodide/pyodide.mjs"

const start = (async () => {
  const python = await loadPyodide()
  await python.loadPackage("shapely")
  const source = await (await fetch("pcbsense.zip")).arrayBuffer()
  python.unpackArchive(source, "zip")
  python.runPython(`
import json
from pcbsense.app.session import Session, call
from pcbsense.config import ConfigError
from pcbsense.parser import BoardError

session = Session()

def answer(action, body):
    try:
        return json.dumps(call(session, action, json.loads(body)), ensure_ascii=False)
    except (BoardError, ConfigError) as error:
        return json.dumps({"error": str(error)})
`)
  return python.globals.get("answer")
})()

let queue = Promise.resolve()
onmessage = ({ data: { id, action, body } }) => {
  queue = queue.then(async () => {
    try {
      const answer = (await start)(action, body)
      const { error } = answer.startsWith('{"error"') ? JSON.parse(answer) : {}
      postMessage(error ? { id, error } : { id, answer })
    } catch (problem) {
      console.error(problem)
      postMessage({ id, error: "The checker could not finish. Please report this with the board, if you may share it." })
    }
  })
}
