// The question panel, and what connects it to the map.

import { CityMap, isNight } from "./map.js"

const $ = id => document.getElementById(id)
const make = (tag, className, ...inside) => {
  const element = document.createElement(tag)
  if (className) element.className = className
  element.append(...inside)
  return element
}

let before = null, asking = 0, board = []

const clock = new Intl.DateTimeFormat("en-CA", { timeZone: "America/Toronto", hour: "numeric", minute: "2-digit" })
const time = at => clock.format(at * 1000).replace("a.m.", "am").replace("p.m.", "pm")

function due(row) {
  const wait = row.at - Date.now() / 1000
  if (row.later || wait > 3600) return time(row.at)
  const minutes = Math.round(wait / 60)
  return minutes < 1 ? "Now" : `${minutes} min`
}

function badge(route, kind) {
  const look = kind === "subway" ? `subway line${route}` : isNight(route) ? "night" : kind
  return make("span", `route ${look}`, route)
}

function drawBoard(rows) {
  const list = make("ul", "board")
  board = rows.map(row => {
    const state = make("small")
    if (row.live) state.append(make("span", "live", "Live"), row.late ? `, ${row.late}` : ", on time")
    else state.append(row.later ? "Scheduled" : "Scheduled, not tracked yet")
    const side = row.side && row.side[0].toUpperCase() + row.side.slice(1)
    const way = [side, row.to && `to ${row.to}`].filter(Boolean).join(" ")
    const big = make("b", "", due(row))
    const wait = make("div", "due", big)
    if (row.then.length) wait.append(make("small", "", `then ${row.then.map(time).join(", ")}`))
    list.append(make("li", "", badge(row.route, row.kind), make("div", "way", way, state), wait))
    return [row, big]
  })
  return list
}

setInterval(() => { for (const [row, big] of board) big.textContent = due(row) }, 5000)

// Answers use **bold** and "a | b" for tables. Everything goes in as text, never as HTML.
function words(line) {
  const p = make("p")
  line.split("**").forEach((part, i) => p.append(i % 2 ? make("b", "", part) : part))
  return p
}

function writing(text) {
  const parts = [], rows = []
  for (const line of text.split("\n")) {
    if (line.includes(" | ")) rows.push(line.split("|").map(c => c.trim()).filter(Boolean))
    else parts.push(line.startsWith("Note: ") ? note(line) : words(line))
  }
  if (rows.length) {
    const table = make("table")
    rows.forEach((cells, i) => table.append(make("tr", "", ...cells.map((c, j) => make(i && j ? "td" : "th", "", c)))))
    parts.push(make("div", "wide", table))
  }
  return parts
}

const note = text => make("p", "note", text.replace(/^Note: /, ""))

function drawWay(way, i) {
  const list = make("ol", "steps")
  const walk = minutes => { if (minutes >= 2) list.append(make("li", "walk", make("span", "foot"), `Walk ${minutes} min`)) }
  for (const r of way.rides) {
    walk(r.walk)
    const side = r.side && r.side[0].toUpperCase() + r.side.slice(1)
    const to = [side, r.to && `to ${r.to}`].filter(Boolean).join(" ")
    const stops = `${r.stops} stop${r.stops === 1 ? "" : "s"}`
    const state = make("small", "", r.live ? make("span", "live", "Live") : "Scheduled", `, ${to}, ${stops}`)
    list.append(make("li", "", badge(r.route, r.kind), make("div", "leg",
      make("div", "", make("b", "", time(r.leaves)), ` ${r.from}`), state,
      make("div", "", make("b", "", time(r.arrives)), ` ${r.off}`))))
  }
  walk(way.walk)
  const took = Math.round((way.arrives - way.leaves) / 60)
  const head = make("button", "when", make("b", "", `${time(way.leaves)} to ${time(way.arrives)}`), make("span", "", `${took} min`))
  head.type = "button"
  head.addEventListener("click", () => map.travel(way.rides))
  return make("section", "", i ? make("p", "or", "Or, with fewer changes") : "", head, list)
}

function show(answer) {
  board = []
  const inside = []
  if (answer.ways?.length) {
    inside.push(make("h2", "", answer.title), ...answer.ways.map(drawWay), ...answer.notes.map(note))
  } else if (answer.rows.length) {
    inside.push(make("h2", "", answer.title), drawBoard(answer.rows), ...answer.notes.map(note))
  } else inside.push(...writing(answer.text))
  for (const { title, link } of answer.links) {
    if (!link.startsWith("https://www.ttc.ca/")) continue
    const a = make("a", "", title)
    a.href = link; a.target = "_blank"; a.rel = "noopener"
    inside.push(make("p", "", "Read more: ", a))
  }
  if (answer.by === "model" && answer.links.length) inside.push(make("p", "checked", "AI found this part of the page. The words are the TTC's."))
  $("answer").replaceChildren(...inside)
}

// Amazon only lets a question through with a fingerprint of it. Everywhere else this is ignored.
async function fingerprint(body) {
  if (!globalThis.crypto?.subtle) return {}
  const hash = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(body))
  return { "x-amz-content-sha256": [...new Uint8Array(hash)].map(b => b.toString(16).padStart(2, "0")).join("") }
}

async function ask(text) {
  text = text.trim()
  if (!text) return
  const mine = ++asking
  $("answer").classList.add("waiting")
  // Most answers are instant. The AI model takes a few seconds.
  const slow = setTimeout(() => {
    if (mine !== asking) return
    $("answer").classList.remove("waiting")
    $("answer").replaceChildren(make("p", "checked", "Looking for the answer…"))
  }, 900)
  let answer
  try {
    const body = JSON.stringify({ text, before })
    const reply = await fetch("ask", {
      method: "POST",
      headers: { "Content-Type": "application/json", ...await fingerprint(body) },
      body,
    })
    answer = await reply.json()
    if (!reply.ok) throw new Error(typeof answer.detail === "string" ? answer.detail : "")
  } catch (error) {
    clearTimeout(slow)
    if (mine !== asking) return
    const known = error instanceof TypeError || error instanceof SyntaxError ? "" : error.message
    answer = { text: known || "I can't reach the server right now. Please try again.", rows: [], notes: [], links: [], failed: true }
  }
  clearTimeout(slow)
  if (mine !== asking) return
  $("answer").classList.remove("waiting")
  show(answer)
  if (answer.failed) return
  if (answer.place || answer.to || answer.routes.length) before = { kind: answer.kind, routes: answer.routes, place: answer.place, to: answer.to }
  if (answer.ways.length) map.travel(answer.ways[0].rides)
  else if (answer.stops.length || answer.routes.length) {
    const routes = answer.routes.length ? answer.routes : answer.rows.map(r => r.route)
    map.point({ routes: answer.stops.length && !answer.routes.length ? [] : routes, stops: answer.stops, vehicles: answer.stops.length ? answer.vehicles : [] })
  }
}

const map = new CityMap($("map"), (vehicle, stop) => {
  if (stop) { $("text").value = ""; ask(stop.id); return }
  asking++
  $("answer").classList.remove("waiting")
  const kind = map.kinds[vehicle.route] || "bus", late = Math.round(Math.abs(vehicle.late ?? 0) / 60)
  const state = vehicle.late == null ? "The TTC isn't sharing its timing." : late < 2 ? "Running on time." : `Running ${late} min ${vehicle.late > 0 ? "late" : "early"}.`
  const name = map.lines.find(l => l.id === vehicle.route)?.name ?? ""
  board = []
  $("answer").replaceChildren(
    make("h2", "", badge(vehicle.route, kind), ` ${name}`),
    make("p", "", `${kind === "streetcar" ? "Streetcar" : "Bus"} number ${vehicle.id}. ${state}`),
    make("p", "", vehicle.full ? `Seats: ${vehicle.full}.` : ""),
  )
  $("answer").querySelector(".route").style.padding = "0.15rem 0.6rem"
  before = { kind: "status", routes: [vehicle.route], place: "" }
  map.way = []; map.chosen = new Set([vehicle.route]); map.marked = new Set([vehicle.id]); map.pins = new Set()
  map.draw()
})

async function follow() {
  try {
    const news = await (await fetch("vehicles.json")).json()
    map.update(news.fresh ? news.vehicles : [])
    const n = news.vehicles.length
    $("count").textContent = news.fresh ? `${n.toLocaleString("en-CA")} buses and streetcars on the road right now` : "The TTC's live data isn't available right now"
  } catch {
    $("count").textContent = "Trying to reach the server…"
  }
}

$("ask").addEventListener("submit", e => { e.preventDefault(); ask($("text").value) })
$("tries").addEventListener("click", e => {
  if (e.target.tagName !== "BUTTON") return
  $("text").value = e.target.textContent
  ask(e.target.textContent)
})
$("closer").addEventListener("click", () => map.closer(1.6))
$("farther").addEventListener("click", () => map.closer(1 / 1.6))
$("whole").addEventListener("click", () => { map.way = []; map.chosen.clear(); map.marked.clear(); map.pins.clear(); map.whole() })

try {
  await map.load()
  await document.fonts.load("500 13px Jost")
  map.draw()
} catch { $("count").textContent = "The map couldn't load. Refresh the page to try again." }
await follow()
setInterval(() => { if (!document.hidden) follow() }, 8000)
document.addEventListener("visibilitychange", () => { if (!document.hidden) follow() })
