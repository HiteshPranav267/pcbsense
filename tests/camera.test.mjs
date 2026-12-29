// Values worked out by hand. pytest runs this file with Node (see test_app.py).
import assert from "node:assert/strict"
import { test } from "node:test"
import { LENS, beneath, cameraMatrix, eyePoint, fitDistance, layerHeights, measured, onLayer, project } from "../src/pcbsense/app/web/camera.js"

const near = (got, want, slack = 1e-6) => got.forEach((v, i) => assert.ok(Math.abs(v - want[i]) < slack, `${got} is not ${want}`))
const down = { turn: 0, tilt: Math.PI / 2, far: 40, at: [0, 0, 0] }

test("straight down: 10 mm to the right, 40 mm away", () => {
  // The lens is 1 / tan(16 degrees) = 3.4874. 3.4874 * 10 / 40 = 0.87185 of half the picture.
  near([LENS], [3.4874], 1e-4)
  const m = cameraMatrix(down, 1)
  const right = project(m, [10, 0, 0], 200, 200), up = project(m, [0, 10, 0], 200, 200)
  near([right.x, right.y, right.depth], [100 + 87.185, 100, 40], 1e-2)
  near([up.x, up.y], [100, 100 - 87.185], 1e-2)
})

test("twice as far is half as big", () => {
  near([project(cameraMatrix({ ...down, far: 80 }, 1), [10, 0, 0], 200, 200).x], [100 + 43.592], 1e-2)
})

test("a point 10 mm above the board is nearer", () => {
  near([project(cameraMatrix(down, 1), [0, 0, 10], 200, 200).depth], [30])
})

test("from the side, up is up", () => {
  const m = cameraMatrix({ ...down, tilt: 0 }, 1)
  const top = project(m, [0, 0, 10], 200, 200), behind = project(m, [0, 5, 0], 200, 200)
  near([top.x, top.y], [100, 100 - 87.185], 1e-2)
  near([behind.depth], [45])
})

test("turning walks around the board", () => {
  near(eyePoint({ ...down, tilt: 0 }), [0, -40, 0])
  near(eyePoint({ ...down, tilt: 0, turn: Math.PI / 2 }), [40, 0, 0])
  near(eyePoint(down), [0, 0, 40])
  // The eye must be where the matrix says that depth is 0.
  const eye = { turn: 0.7, tilt: 0.5, far: 60, at: [3, 4, 5] }
  near([project(cameraMatrix(eye, 1.5), eyePoint(eye), 300, 200).depth], [0])
})

test("from pixel to layer and back", () => {
  const m = cameraMatrix({ turn: 0.7, tilt: 0.5, far: 60, at: [3, 4, 5] }, 1.5)
  for (const point of [[0, 0, 0], [12, -7, 3], [-5, 9, -8]]) {
    const { x, y } = project(m, point, 300, 200)
    near(onLayer(m, x, y, point[2], 300, 200), point.slice(0, 2))
  }
})

test("no layer above the horizon", () => {
  const m = cameraMatrix({ ...down, tilt: 0.3 }, 1)
  // Looking 0.3 rad down with a lens of 0.279 rad up and down, the top edge still looks 0.02 rad
  // down. Tilted by 0.2 rad it looks up, and the layer below is not there.
  assert.notEqual(onLayer(m, 100, 0, -50, 200, 200), null)
  assert.equal(onLayer(cameraMatrix({ ...down, tilt: 0.2 }, 1), 100, 0, -50, 200, 200), null)
})

test("layers: real heights, pulled apart, and halfway", () => {
  const depths = [0, 0.2, 1.4, 1.6]
  near(layerHeights(depths, 0, 10), [0.8, 0.6, -0.6, -0.8])
  near(layerHeights(depths, 1, 10), [15, 5, -5, -15])
  near(layerHeights(depths, 0.5, 10), [7.9, 2.8, -2.8, -7.9])
  near(layerHeights([0], 1, 10), [0])
})

test("the whole board fits", () => {
  // Straight down on 60 x 40 mm in a square picture: 30 * 3.4874 / far = 0.82, so 127.6 mm.
  const corners = [[-30, -20, 0], [30, -20, 0], [30, 20, 0], [-30, 20, 0]]
  near([fitDistance(down, corners, 200, 200)], [127.59], 0.01)
})

test("points along a line", () => {
  const way = measured([0, 0, 3, 4, 3, 10]) // 5 mm, then 6 mm
  assert.equal(way.length, 11)
  near(way.point(2.5), [1.5, 2])
  near(way.point(7), [3, 6])
  near(way.point(99), [3, 10])
  near(way.part(2.5, 7).flat(), [1.5, 2, 3, 4, 3, 6])
})

test("the return current stays under the front of the signal", () => {
  // The signal goes 30 mm straight on. The return path leaves it from 10 to 20 mm: 5 mm down,
  // 10 mm across, 5 mm up. That is 20 instead of 10 mm.
  const under = beneath([0, 0, 30, 0], [0, 0, 10, 0, 10, 5, 20, 5, 20, 0, 30, 0])
  near([0, 5, 10, 15, 20, 25, 30].map(under), [0, 5, 10, 20, 30, 35, 40])
})
