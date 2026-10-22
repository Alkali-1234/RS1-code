import "server-only"
import fs from "node:fs/promises"
import path from "node:path"
import { RECORDINGS_DIR } from "./paths"
import { newId } from "./store"
import { G } from "../params"

// A phone recording is stored as web-data/recordings/<base>.json (raw devicemotion samples + metadata) plus one
// waveform file per axis, <base>_x.csv / _y.csv / _z.csv, in the "time, acc [g]" format the builders' text loader
// reads. Browser timestamps jitter, so the CSVs are linearly resampled onto a uniform grid (waveform_tool.py's
// Fourier spectrum assumes a constant dt) and the mean of each axis is removed (a constant offset is sensor bias or
// the phone's tilt, not ground motion).

export const AXES = ["x", "y", "z"] as const
export type Axis = (typeof AXES)[number]
export type Signal = "raw" | "linear"

export type RecordingInput = {
  name: string
  signal: Signal
  userAgent?: string
  /** devicemotion timeStamp [ms] */
  t: number[]
  /** accelerationIncludingGravity [m/s²] */
  gx: number[]
  gy: number[]
  gz: number[]
  /** acceleration (OS gravity removal) [m/s²]; absent when the device reports null */
  lx?: number[]
  ly?: number[]
  lz?: number[]
}

export class RecordingError extends Error {}

const median = (v: number[]) => {
  const s = [...v].sort((a, b) => a - b)
  const m = s.length >> 1
  return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2
}

/** Linear interpolation of (t, a) onto tq (both t and tq increasing). */
function interp(tq: number[], t: number[], a: number[]) {
  const out = new Array<number>(tq.length)
  let j = 0
  for (let k = 0; k < tq.length; k++) {
    while (j < t.length - 2 && t[j + 1] < tq[k]) j++
    const w = (tq[k] - t[j]) / (t[j + 1] - t[j])
    out[k] = a[j] + Math.min(1, Math.max(0, w)) * (a[j + 1] - a[j])
  }
  return out
}

const exists = (p: string) => fs.stat(/*turbopackIgnore: true*/ p).then(() => true, () => false)

export async function saveRecording(r: RecordingInput) {
  const cols = r.signal === "linear" ? [r.lx, r.ly, r.lz] : [r.gx, r.gy, r.gz]
  if (cols.some((c) => !c)) throw new RecordingError("this device reported no linear acceleration; use the raw signal")
  const n0 = r.t.length
  if ([r.gx, r.gy, r.gz, ...cols].some((c) => c!.length !== n0)) throw new RecordingError("sample arrays differ in length")

  // keep strictly increasing timestamps only (some browsers repeat a timestamp when events are batched)
  const keep: number[] = []
  for (let i = 0; i < n0; i++) if (!keep.length || r.t[i] > r.t[keep[keep.length - 1]]) keep.push(i)
  if (keep.length < 2) throw new RecordingError("fewer than 2 samples with distinct timestamps")
  const ts = keep.map((i) => (r.t[i] - r.t[keep[0]]) / 1000)
  const fs_hz = Math.max(1, Math.round(1 / median(ts.slice(1).map((v, i) => v - ts[i]))))
  const dt = 1 / fs_hz
  const tq = Array.from({ length: Math.floor(ts[ts.length - 1] * fs_hz + 1e-9) + 1 }, (_, k) => k * dt)
  if (tq.length < 2) throw new RecordingError("recording is shorter than one sample interval")

  const mean_removed_g = {} as Record<Axis, number>
  const series = {} as Record<Axis, number[]>
  AXES.forEach((ax, i) => {
    const a = interp(tq, ts, keep.map((k) => cols[i]![k] / G))
    const m = a.reduce((s, v) => s + v, 0) / a.length
    mean_removed_g[ax] = m
    series[ax] = a.map((v) => v - m)
  })

  await fs.mkdir(RECORDINGS_DIR, { recursive: true })
  const slug = r.name.replace(/[^\w-]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 60) || "recording"
  let base = `${slug}_${newId()}`
  // never overwrite: a task or a finished run may refer to the old files
  for (let i = 1; await exists(path.join(RECORDINGS_DIR, `${base}.json`)); i++) base = `${slug}_${newId()}_${i}`

  const files = {} as Record<Axis, string>
  for (const ax of AXES) {
    const name = `${base}_${ax}.csv`
    const body = "time_s,acc_g\n" + tq.map((t, k) => `${t.toFixed(6)},${series[ax][k].toFixed(6)}`).join("\n") + "\n"
    await fs.writeFile(path.join(/*turbopackIgnore: true*/ RECORDINGS_DIR, name), body)
    files[ax] = "recording/" + name
  }
  const info = {
    name: r.name,
    created_at: new Date().toISOString(),
    user_agent: r.userAgent ?? null,
    signal: r.signal === "linear" ? "acceleration (OS gravity removal)" : "accelerationIncludingGravity",
    fs_hz,
    dt_s: dt,
    n_raw: n0,
    n: tq.length,
    duration_s: tq[tq.length - 1],
    mean_removed_g,
    files,
  }
  const raw = { t_ms: r.t, gx: r.gx, gy: r.gy, gz: r.gz, lx: r.lx ?? null, ly: r.ly ?? null, lz: r.lz ?? null }
  await fs.writeFile(path.join(/*turbopackIgnore: true*/ RECORDINGS_DIR, `${base}.json`), JSON.stringify({ ...info, raw }))
  return info
}
