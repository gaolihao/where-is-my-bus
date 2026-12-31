// The live map. Everything on it is drawn here, from the TTC's own lines and stops.
//
// Places are kept in metres from the middle of the city, so one number (`zoom`, pixels for each
// metre) turns them into the screen.

const MIDDLE = [43.715, -79.385]
const ACROSS = 111320 * Math.cos(MIDDLE[0] * Math.PI / 180)
const metres = (lat, lon) => [(lon - MIDDLE[1]) * ACROSS, (MIDDLE[0] - lat) * 111320]
const calm = matchMedia("(prefers-reduced-motion: reduce)")

const COLOURS = {
  water: "#cddbe1", land: "#f3f5f2", bus: "#c2cccd", streetcar: "#dd7d75",
  1: "#f8c300", 2: "#00843d", 4: "#9b2f8f", 5: "#e8792b", 6: "#8f979b",
}
export const isNight = route => route.length === 3 && route[0] === "3"
const paint = (route, kind) => isNight(route) ? "#2b56c5" : kind === "streetcar" ? "#c92f25" : "#23455c"

export class CityMap {
  constructor(box, picked) {
    this.box = box
    this.picked = picked
    this.ground = box.querySelector("#ground")
    this.traffic = box.querySelector("#traffic")
    this.x = 0; this.y = 0; this.zoom = 0.02
    this.lines = []; this.stops = []; this.vehicles = new Map()
    this.chosen = new Set(); this.pins = new Set(); this.marked = new Set(); this.way = []
    this.fingers = new Map()
    this.touched = false
    new ResizeObserver(() => this.resize()).observe(box)
    this.listen()
  }

  async load() {
    const [city, drawing] = await Promise.all(["city.json", "map.json"].map(async file => {
      const reply = await fetch(file)
      if (!reply.ok) throw new Error(`${file}: ${reply.status}`)
      return reply.json()
    }))
    this.land = new Path2D()
    city.forEach(([lat, lon], i) => this.land[i ? "lineTo" : "moveTo"](...metres(lat, lon)))
    this.land.closePath()
    this.kinds = {}
    for (const line of drawing.lines) {
      this.kinds[line.id] = line.kind
      const path = new Path2D()
      const paths = line.paths.map(p => p.map(at => metres(...at)))
      for (const p of paths) p.forEach((at, i) => path[i ? "lineTo" : "moveTo"](...at))
      this.lines.push({ ...line, path, paths })
    }
    // Buses first, so the subway is drawn on top.
    const order = { bus: 0, streetcar: 1, subway: 2 }
    this.lines.sort((a, b) => order[a.kind] - order[b.kind])
    this.stops = drawing.stops.map(([id, name, lat, lon]) => ({ id, name, at: metres(lat, lon) }))
    for (const line of this.lines) line.spots = this.spots(line)
    this.where = new Map(this.stops.map(s => [s.id, s.at]))
    this.whole()
  }

  // Where a route's name can stand as a street name. Buses turn off the street they're named
  // after, so it needs a stop on that street right beside the line.
  spots(line) {
    if (isNight(line.id) || Number(line.id) > 899 || line.kind === "subway") return []
    const name = line.name.toLowerCase()
    const near = this.stops.filter(s => s.name.toLowerCase().startsWith(name + " "))
    const found = []
    for (const p of line.paths) for (let i = 1; i < p.length; i++) {
      const [ax, ay] = p[i - 1], [bx, by] = p[i], long = Math.hypot(bx - ax, by - ay)
      if (long < 60) continue
      for (const { at: [x, y] } of near) {
        const along = ((x - ax) * (bx - ax) + (y - ay) * (by - ay)) / long
        const away = Math.abs((bx - ax) * (ay - y) - (ax - x) * (by - ay)) / long
        if (along >= 0 && along <= long && away < 30) { found.push([p[i - 1], p[i]]); break }
      }
    }
    // The longest ones first, because they have the most room.
    const size = ([a, b]) => Math.hypot(a[0] - b[0], a[1] - b[1])
    return found.sort((a, b) => size(b) - size(a)).slice(0, 40)
  }

  resize() {
    const { width, height } = this.box.getBoundingClientRect()
    this.w = width; this.h = height; this.dots = Math.min(devicePixelRatio || 1, 2)
    for (const c of [this.ground, this.traffic]) {
      c.width = width * this.dots; c.height = height * this.dots
    }
    if (!this.touched && this.lines.length) this.whole()
    else this.draw()
  }

  // Moving around

  whole() {
    this.touched = false
    this.show([[-20500, -15500], [19500, 14500]], true)
  }

  show(places, now = false) {
    if (!places.length || !this.w) return
    const xs = places.map(p => p[0]), ys = places.map(p => p[1])
    const wide = Math.max(...xs) - Math.min(...xs), tall = Math.max(...ys) - Math.min(...ys)
    const goal = {
      x: (Math.max(...xs) + Math.min(...xs)) / 2,
      y: (Math.max(...ys) + Math.min(...ys)) / 2,
      zoom: Math.min(0.55, (this.w - 90) / (wide || 1), (this.h - 120) / (tall || 1)),
    }
    if (now) goal.zoom = Math.min(this.w / wide, this.h / tall)
    else goal.y -= 20 / goal.zoom // stay clear of the buttons along the top
    this.glide(goal, now)
  }

  glide(goal, now) {
    cancelAnimationFrame(this.gliding)
    if (now || calm.matches) { Object.assign(this, goal); this.draw(); return }
    const from = { x: this.x, y: this.y, zoom: this.zoom }, start = performance.now()
    const step = time => {
      const t = Math.min(1, (time - start) / 900), k = 1 - (1 - t) ** 3
      this.zoom = from.zoom * (goal.zoom / from.zoom) ** k
      this.x = from.x + (goal.x - from.x) * k
      this.y = from.y + (goal.y - from.y) * k
      this.draw()
      if (t < 1) this.gliding = requestAnimationFrame(step)
    }
    this.gliding = requestAnimationFrame(step)
  }

  closer(by, sx = this.w / 2, sy = this.h / 2) {
    cancelAnimationFrame(this.gliding)
    this.touched = true
    const zoom = Math.max(0.008, Math.min(2.5, this.zoom * by))
    // Whatever is under the pointer stays under it.
    this.x += (sx - this.w / 2) * (1 / this.zoom - 1 / zoom)
    this.y += (sy - this.h / 2) * (1 / this.zoom - 1 / zoom)
    this.zoom = zoom
    this.soon()
  }

  move(dx, dy) {
    cancelAnimationFrame(this.gliding)
    this.touched = true
    this.x = Math.max(-26000, Math.min(26000, this.x - dx / this.zoom))
    this.y = Math.max(-20000, Math.min(20000, this.y - dy / this.zoom))
    this.soon()
  }

  listen() {
    const c = this.traffic, at = e => [e.offsetX, e.offsetY]
    c.addEventListener("wheel", e => { e.preventDefault(); this.closer(Math.exp(-e.deltaY * 0.0016), ...at(e)) }, { passive: false })
    c.addEventListener("dblclick", e => this.closer(2, ...at(e)))
    c.addEventListener("pointerdown", e => {
      c.setPointerCapture(e.pointerId)
      this.fingers.set(e.pointerId, at(e))
      this.moved = this.fingers.size > 1
      this.down = at(e)
    })
    c.addEventListener("pointermove", e => {
      const before = this.fingers.get(e.pointerId)
      if (!before) return
      const now = at(e)
      if (this.fingers.size === 2) {
        const other = [...this.fingers].find(([id]) => id !== e.pointerId)[1]
        const apart = p => Math.hypot(p[0] - other[0], p[1] - other[1])
        this.closer(apart(now) / (apart(before) || 1), (now[0] + other[0]) / 2, (now[1] + other[1]) / 2)
        this.move((now[0] - before[0]) / 2, (now[1] - before[1]) / 2)
      } else {
        if (Math.hypot(now[0] - this.down[0], now[1] - this.down[1]) > 6) this.moved = true
        if (this.moved) this.move(now[0] - before[0], now[1] - before[1])
      }
      this.fingers.set(e.pointerId, now)
    })
    const up = e => {
      if (this.fingers.delete(e.pointerId) && !this.moved && e.type === "pointerup") this.pick(...at(e))
    }
    c.addEventListener("pointerup", up)
    c.addEventListener("pointercancel", up)
    c.addEventListener("keydown", e => {
      const ways = { ArrowLeft: [80, 0], ArrowRight: [-80, 0], ArrowUp: [0, 80], ArrowDown: [0, -80] }
      if (ways[e.key]) this.move(...ways[e.key])
      else if (e.key === "+" || e.key === "=") this.closer(1.5)
      else if (e.key === "-") this.closer(1 / 1.5)
      else return
      e.preventDefault()
    })
  }

  pick(sx, sy) {
    const nearest = (things, place, reach) => {
      let best = null, close = reach
      for (const t of things) {
        const [x, y] = this.screen(...place(t)), d = Math.hypot(x - sx, y - sy)
        if (d < close) { close = d; best = t }
      }
      return best
    }
    const vehicle = nearest(this.vehicles.values(), v => v.now, 16)
    const stop = !vehicle && this.zoom > 0.1 && nearest(this.stops, s => s.at, 16)
    if (vehicle || stop) this.picked(vehicle || null, stop || null)
  }

  // What's on it

  update(list) {
    const seen = new Set(), time = performance.now()
    for (const [id, lat, lon, heading, route, late, full] of list) {
      seen.add(id)
      const goal = metres(lat, lon), old = this.vehicles.get(id)
      const from = old && Math.hypot(goal[0] - old.now[0], goal[1] - old.now[1]) < 1500 ? old.now : goal
      this.vehicles.set(id, { id, route, late, full, heading, from, goal, now: from, time })
    }
    for (const id of this.vehicles.keys()) if (!seen.has(id)) this.vehicles.delete(id)
    this.roll()
  }

  roll() {
    cancelAnimationFrame(this.rolling)
    const step = time => {
      let moving = false
      for (const v of this.vehicles.values()) {
        const t = calm.matches ? 1 : Math.min(1, Math.max(0, (time - v.time) / 1600)), k = t * t * (3 - 2 * t)
        v.now = [v.from[0] + (v.goal[0] - v.from[0]) * k, v.from[1] + (v.goal[1] - v.from[1]) * k]
        moving ||= t < 1
      }
      this.drawTraffic()
      if (moving) this.rolling = requestAnimationFrame(step)
    }
    this.rolling = requestAnimationFrame(step)
  }

  // One way across the city, a line for each vehicle.
  travel(rides) {
    this.chosen = new Set(); this.pins = new Set(); this.marked = new Set()
    this.way = rides.map(r => ({ ...r, path: r.path.map(at => metres(...at)) }))
    this.touched = true
    this.show(this.way.flatMap(r => r.path))
  }

  point({ routes = [], stops = [], vehicles = [] }) {
    this.way = []
    this.chosen = new Set(routes); this.pins = new Set(stops); this.marked = new Set(vehicles)
    const places = stops.map(s => this.where.get(s)).filter(Boolean)
    const middle = places[0]
    for (const id of vehicles) {
      const v = this.vehicles.get(id)
      // A bus on the far side of the city would zoom everything out.
      if (v && (!middle || Math.hypot(v.goal[0] - middle[0], v.goal[1] - middle[1]) < 4000)) places.push(v.goal)
    }
    if (!places.length) for (const l of this.lines) if (this.chosen.has(l.id)) places.push(...l.paths.flat())
    this.touched = true
    if (places.length) this.show(places)
    else this.draw()
  }

  // Drawing

  screen(x, y) { return [(x - this.x) * this.zoom + this.w / 2, (y - this.y) * this.zoom + this.h / 2] }

  soon() {
    if (this.waiting) return
    this.waiting = requestAnimationFrame(() => { this.waiting = 0; this.draw() })
  }

  draw() {
    if (!this.w || !this.land) return
    this.drawGround()
    this.drawTraffic()
  }

  drawGround() {
    const g = this.ground.getContext("2d"), z = this.zoom * this.dots, px = 1 / this.zoom
    g.setTransform(1, 0, 0, 1, 0, 0)
    g.fillStyle = COLOURS.water
    g.fillRect(0, 0, this.ground.width, this.ground.height)
    g.setTransform(z, 0, 0, z, this.dots * this.w / 2 - this.x * z, this.dots * this.h / 2 - this.y * z)
    g.fillStyle = COLOURS.land
    g.fill(this.land)
    g.lineJoin = g.lineCap = "round"
    const grow = Math.max(1, Math.min(2.2, this.zoom * 9))
    const some = this.chosen.size > 0 || this.way.length > 0
    for (const l of this.lines) {
      if (isNight(l.id) || this.chosen.has(l.id)) continue
      const rail = COLOURS[l.id]
      g.globalAlpha = some ? 0.45 : 1
      g.strokeStyle = rail || COLOURS[l.kind]
      g.lineWidth = (rail ? 3.6 : l.kind === "streetcar" ? 1.8 : 1.1) * grow * px
      g.stroke(l.path)
    }
    g.globalAlpha = 1
    for (const l of this.lines) {
      if (!this.chosen.has(l.id)) continue
      g.strokeStyle = "#fff"; g.lineWidth = 9 * px; g.stroke(l.path)
      g.strokeStyle = COLOURS[l.id] || paint(l.id, l.kind); g.lineWidth = 5 * px; g.stroke(l.path)
    }
    for (const [colour, wide] of [["#fff", 11], ["", 6.5]]) for (const r of this.way) {
      g.beginPath()
      r.path.forEach((at, i) => g[i ? "lineTo" : "moveTo"](...at))
      g.strokeStyle = colour || COLOURS[r.route] || paint(r.route, r.kind); g.lineWidth = wide * px
      g.stroke()
    }
    // A ring wherever you get on or off.
    for (const r of this.way) for (const at of [r.path[0], r.path.at(-1)]) {
      g.beginPath(); g.arc(...at, 7 * px, 0, 7); g.fillStyle = "#fff"; g.fill()
      g.lineWidth = 3.5 * px; g.strokeStyle = "#15181a"; g.stroke()
    }
    g.setTransform(this.dots, 0, 0, this.dots, 0, 0)
    this.drawNames(g)
  }

  drawNames(g) {
    const taken = []
    const free = (x, y, r) => {
      if (x < 20 || y < 12 || x > this.w - 20 || y > this.h - 12) return false
      if (taken.some(t => Math.hypot(t[0] - x, t[1] - y) < t[2] + r)) return false
      taken.push([x, y, r])
      return true
    }
    g.textAlign = "center"; g.textBaseline = "middle"; g.lineJoin = "round"
    const halo = (text, x, y) => {
      g.strokeStyle = "#f3f5f2"; g.lineWidth = 4; g.strokeText(text, x, y); g.fillText(text, x, y)
    }
    const [lx, ly] = this.screen(...metres(43.603, -79.335))
    g.font = "italic 400 17px Jost, sans-serif"; g.fillStyle = "#587381"
    if (ly < this.h - 56) g.fillText("Lake Ontario", lx, ly)
    if (this.zoom > 0.1) {
      const near = this.stops.filter(s => {
        const [x, y] = this.screen(...s.at)
        return x > -9 && y > -9 && x < this.w + 9 && y < this.h + 9
      })
      const size = Math.min(5, 1.5 + this.zoom * 9)
      for (const s of near) {
        const [x, y] = this.screen(...s.at)
        g.beginPath(); g.arc(x, y, size, 0, 7); g.fillStyle = "#fff"; g.fill()
        g.lineWidth = 1.5; g.strokeStyle = "#7d898e"; g.stroke()
      }
    }
    if (this.zoom < 0.03) return
    // Routes are named after their streets, so their names double as street names.
    g.fillStyle = "#4b575d"
    for (const l of [...this.lines].reverse()) {
      if (!l.spots.length) continue
      g.font = `500 ${this.zoom > 0.12 ? 15 : 13}px Jost, sans-serif`
      const size = g.measureText(l.name).width / 2 + 14
      for (const [from, to] of l.spots) {
        const a = this.screen(...from), b = this.screen(...to)
        if (Math.hypot(b[0] - a[0], b[1] - a[1]) < Math.min(size * 1.6, 110)) continue
        const x = (a[0] + b[0]) / 2, y = (a[1] + b[1]) / 2
        if (!free(x, y, size)) continue
        let turn = Math.atan2(b[1] - a[1], b[0] - a[0])
        if (turn > 1.6 || turn < -1.55) turn += Math.PI
        g.save(); g.translate(x, y); g.rotate(turn); halo(l.name, 0, 0); g.restore()
        break
      }
    }
  }

  drawTraffic() {
    if (!this.w || !this.land) return
    const g = this.traffic.getContext("2d")
    g.setTransform(this.dots, 0, 0, this.dots, 0, 0)
    g.clearRect(0, 0, this.w, this.h)
    for (const id of this.pins) {
      const at = this.where.get(id)
      if (!at) continue
      const [x, y] = this.screen(...at)
      g.beginPath(); g.arc(x, y, 11, 0, 7); g.fillStyle = "#15181a"; g.fill()
      g.beginPath(); g.arc(x, y, 5, 0, 7); g.fillStyle = "#fff"; g.fill()
    }
    const some = this.chosen.size || this.marked.size || this.way.length
    const close = this.zoom > 0.055
    const order = [...this.vehicles.values()].map(v => [this.marked.has(v.id) ? 2 : this.chosen.has(v.route) ? 1 : 0, v])
    order.sort((a, b) => a[0] - b[0])
    g.textAlign = "center"; g.textBaseline = "middle"
    for (const [rank, v] of order) {
      const [x, y] = this.screen(...v.now)
      if (x < -40 || y < -40 || x > this.w + 40 || y > this.h + 40) continue
      const big = rank === 2 || close
      const small = Math.max(0.62, Math.min(1, this.zoom * 38))
      const long = big ? 13 : 4.5 * small, tall = big ? 8 : 2.8 * small
      g.globalAlpha = some && !rank ? 0.35 : 1
      g.save()
      g.translate(x, y)
      g.fillStyle = paint(v.route, this.kinds[v.route])
      g.lineWidth = 3; g.strokeStyle = "#fff"; g.lineJoin = "round"
      const turn = (v.heading - 90) * Math.PI / 180
      const box = new Path2D()
      box.roundRect(-long, -tall, long * 2, tall * 2, big ? 4 : 2)
      if (big) {
        // The number stays level, and a point on the edge shows which way it's going.
        const c = Math.cos(turn), s = Math.sin(turn)
        const edge = Math.min(long / (Math.abs(c) || 1e-6), tall / (Math.abs(s) || 1e-6)) - 2
        const nose = new Path2D()
        nose.moveTo(c * (edge + 8), s * (edge + 8))
        nose.lineTo(c * edge - s * 6, s * edge + c * 6)
        nose.lineTo(c * edge + s * 6, s * edge - c * 6)
        nose.closePath()
        g.stroke(nose); g.stroke(box); g.fill(nose)
      } else g.rotate(turn)
      g.fill(box)
      g.restore()
      if (big) {
        g.font = "600 11.5px Jost, sans-serif"
        g.fillStyle = "#fff"
        g.fillText(v.route, x, y + 0.5)
      }
    }
    g.globalAlpha = 1
  }
}
