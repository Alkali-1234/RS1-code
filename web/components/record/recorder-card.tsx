"use client"

import * as React from "react"
import { toast } from "sonner"
import { CartesianGrid, Line, LineChart, ReferenceLine, XAxis, YAxis } from "recharts"
import { AlertCircleIcon, CircleIcon, SaveIcon, ShieldAlertIcon, SquareIcon, Trash2Icon, TriangleAlertIcon } from "lucide-react"
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { ChartContainer, type ChartConfig } from "@/components/ui/chart"
import { Field, FieldDescription, FieldGroup, FieldLabel } from "@/components/ui/field"
import { Input } from "@/components/ui/input"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Spinner } from "@/components/ui/spinner"
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group"
import { AxisCaption, tickNum } from "@/components/task/chart-bits"
import { useTasks } from "@/components/tasks-provider"
import { api } from "@/lib/api"
import { fixed, fmt } from "@/lib/format"
import { G, displayPath } from "@/lib/params"
import type { RecordingInfo } from "@/lib/types"

// Captures devicemotion events (W3C device frame: x to the right of the screen, y up the screen, z out of it),
// then posts the raw samples to /api/recordings, which writes one resampled CSV per axis.

export type Axis = "x" | "y" | "z"
type Signal = "raw" | "linear"
type Status = "idle" | "starting" | "recording" | "stopped" | "saving"
type Cols = [number[], number[], number[]]
/** Raw samples: t = devicemotion timeStamp [ms]; g = accelerationIncludingGravity, l = acceleration [m/s²]. */
type Rec = { t: number[]; g: Cols; l: Cols | null; skipped: number }

const MAX_S = 600
const WINDOW_S = 10
const AXIS_INDEX: Record<Axis, number> = { x: 0, y: 1, z: 2 }
const config = { a: { label: "a", color: "var(--foreground)" } } satisfies ChartConfig

// ---- secure context / sensor support (client only; null during server rendering)
type Env = { secure: boolean; supported: boolean }
let env: Env | undefined
const getEnv = () => (env ??= { secure: window.isSecureContext, supported: "DeviceMotionEvent" in window })
const noSubscribe = () => () => {}
const useEnv = () => React.useSyncExternalStore(noSubscribe, getEnv, () => null)

function median(v: number[]) {
  const s = [...v].sort((a, b) => a - b)
  return s.length ? s[s.length >> 1] : NaN
}

/** Min/max per bucket so a short plot keeps every peak. */
function decimate(t: number[], a: number[], nMax: number) {
  if (t.length <= nMax) return t.map((x, i) => ({ t: x, a: a[i] }))
  const out: { t: number; a: number }[] = []
  const nb = nMax >> 1
  for (let b = 0; b < nb; b++) {
    const lo = Math.floor((b * t.length) / nb), hi = Math.floor(((b + 1) * t.length) / nb)
    if (hi <= lo) continue
    let i = lo, j = lo
    for (let k = lo; k < hi; k++) {
      if (a[k] < a[i]) i = k
      if (a[k] > a[j]) j = k
    }
    for (const k of i < j ? [i, j] : i > j ? [j, i] : [i]) out.push({ t: t[k], a: a[k] })
  }
  return out
}

type Live = { n: number; wall: number; span: number; rate: number; last: [number, number, number] | null; points: { t: number; a: number }[] }

export function RecorderCard({
  taskName,
  current,
  onSaved,
}: {
  taskName: string
  /** library id of the recording this task uses now */
  current: string
  onSaved: (info: RecordingInfo, axis: Axis) => void
}) {
  const { setLibrary } = useTasks()
  const sensor = useEnv()
  const [status, setStatus] = React.useState<Status>("idle")
  const [error, setError] = React.useState<string | null>(null)
  const [axis, setAxis] = React.useState<Axis>("x")
  const [signal, setSignal] = React.useState<Signal>("raw")
  const [name, setName] = React.useState(taskName)
  const [live, setLive] = React.useState<Live | null>(null)
  const [rec, setRec] = React.useState<Rec | null>(null)
  const buf = React.useRef<Rec & { linear: boolean }>({ t: [], g: [[], [], []], l: [[], [], []], skipped: 0, linear: true })
  const startedAt = React.useRef(0)
  const lock = React.useRef<WakeLockSentinel | null>(null)

  const onMotion = React.useCallback((e: DeviceMotionEvent) => {
    const b = buf.current
    const ag = e.accelerationIncludingGravity
    if (ag?.x == null || ag.y == null || ag.z == null) {
      b.skipped++
      return
    }
    b.t.push(e.timeStamp)
    b.g[0].push(ag.x)
    b.g[1].push(ag.y)
    b.g[2].push(ag.z)
    const al = e.acceleration
    const ok = al?.x != null && al.y != null && al.z != null
    if (!ok) b.linear = false
    b.l![0].push(ok ? al.x! : 0)
    b.l![1].push(ok ? al.y! : 0)
    b.l![2].push(ok ? al.z! : 0)
  }, [])

  const stop = React.useCallback(() => {
    window.removeEventListener("devicemotion", onMotion)
    lock.current?.release().catch(() => {})
    lock.current = null
    const b = buf.current
    setRec({ t: b.t, g: b.g, l: b.linear ? b.l : null, skipped: b.skipped })
    if (!b.linear) setSignal("raw")
    setStatus("stopped")
  }, [onMotion])

  // stop listening if the page is left mid-recording
  React.useEffect(
    () => () => {
      window.removeEventListener("devicemotion", onMotion)
      lock.current?.release().catch(() => {})
    },
    [onMotion]
  )

  // live readout and rolling chart, refreshed 4× per second
  React.useEffect(() => {
    if (status !== "recording") return
    const id = setInterval(() => {
      const b = buf.current
      const n = b.t.length
      const wall = (performance.now() - startedAt.current) / 1000
      const span = n > 1 ? (b.t[n - 1] - b.t[0]) / 1000 : 0
      const col = b.g[AXIS_INDEX[axis]]
      let lo = n
      while (lo > 0 && (b.t[n - 1] - b.t[lo - 1]) / 1000 <= WINDOW_S) lo--
      const step = Math.max(1, Math.ceil((n - lo) / 600))
      const points: Live["points"] = []
      for (let k = lo; k < n; k += step) points.push({ t: (b.t[k] - b.t[0]) / 1000, a: col[k] / G })
      setLive({
        n, wall, span, rate: span > 0 ? (n - 1) / span : 0,
        last: n ? [b.g[0][n - 1] / G, b.g[1][n - 1] / G, b.g[2][n - 1] / G] : null,
        points,
      })
      if (wall >= MAX_S) {
        stop()
        toast.info(`Stopped at the ${MAX_S / 60} min limit`)
      }
    }, 250)
    return () => clearInterval(id)
  }, [status, axis, stop])

  async function start() {
    setError(null)
    setStatus("starting")
    // iOS Safari: motion access needs an explicit permission, asked from a user gesture
    const DM = DeviceMotionEvent as unknown as { requestPermission?: () => Promise<"granted" | "denied"> }
    if (typeof DM.requestPermission === "function") {
      try {
        if ((await DM.requestPermission()) !== "granted") {
          setError("Motion access was denied. Allow it in the browser's site settings, then try again.")
          setStatus("idle")
          return
        }
      } catch (e) {
        setError(`Could not ask for motion access: ${(e as Error).message}`)
        setStatus("idle")
        return
      }
    }
    buf.current = { t: [], g: [[], [], []], l: [[], [], []], skipped: 0, linear: true }
    setLive(null)
    setRec(null)
    startedAt.current = performance.now()
    window.addEventListener("devicemotion", onMotion)
    setStatus("recording")
    try {
      lock.current = (await navigator.wakeLock?.request("screen")) ?? null
    } catch {
      /* best effort: keep the screen on */
    }
  }

  // whole recording, chosen axis and signal, mean removed (what the saved CSV will hold, before resampling)
  const preview = React.useMemo(() => {
    if (!rec || rec.t.length < 2) return null
    const cols = signal === "linear" && rec.l ? rec.l : rec.g
    const col = cols[AXIS_INDEX[axis]]
    const t = rec.t.map((x) => (x - rec.t[0]) / 1000)
    const mean = col.reduce((s, v) => s + v, 0) / col.length
    const a = col.map((v) => (v - mean) / G)
    const pga = a.reduce((m, v) => Math.max(m, Math.abs(v)), 0)
    const dts = t.slice(1).map((v, i) => v - t[i])
    return { points: decimate(t, a, 2000), duration: t[t.length - 1], n: t.length, rate: 1 / median(dts), pga, mean: mean / G }
  }, [rec, axis, signal])

  async function save() {
    if (!rec) return
    setStatus("saving")
    try {
      const r = await api.saveRecording({
        name: name.trim() || taskName,
        signal,
        userAgent: navigator.userAgent,
        t: rec.t,
        gx: rec.g[0],
        gy: rec.g[1],
        gz: rec.g[2],
        ...(rec.l ? { lx: rec.l[0], ly: rec.l[1], lz: rec.l[2] } : {}),
      })
      setLibrary(r.library)
      setRec(null)
      setLive(null)
      setStatus("idle")
      toast.success(`Saved ${fixed(r.info.duration_s, 1)} s at ${r.info.fs_hz} Hz`)
      onSaved(r.info, axis)
    } catch (e) {
      setStatus("stopped")
      toast.error("Could not save the recording", { description: (e as Error).message })
    }
  }

  function discard() {
    setRec(null)
    setLive(null)
    setStatus("idle")
  }

  const blocked = sensor && (!sensor.secure || !sensor.supported)
  const noEvents = status === "recording" && live && live.n === 0 && live.wall > 2

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <CircleIcon className={status === "recording" ? "size-4 animate-pulse fill-destructive text-destructive" : "size-4"} />
          Record with this device
        </CardTitle>
        <CardDescription>
          Lay the phone flat on the shaking surface, screen up. x runs across the screen, y along it, z out of it: pick
          the axis that points along the shaking direction.
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        {sensor && !sensor.secure && (
          <Alert variant="destructive">
            <ShieldAlertIcon />
            <AlertTitle>This page is not served over HTTPS</AlertTitle>
            <AlertDescription>
              Browsers only deliver accelerometer data to secure pages. On the server Mac run{" "}
              <code className="font-mono">tailscale serve 3000</code> and open the <code className="font-mono">https://…ts.net</code>{" "}
              address it prints on this phone.
            </AlertDescription>
          </Alert>
        )}
        {sensor?.secure && !sensor.supported && (
          <Alert variant="destructive">
            <AlertCircleIcon />
            <AlertTitle>No motion sensor API in this browser</AlertTitle>
            <AlertDescription>Open this page in Safari or Chrome on a phone.</AlertDescription>
          </Alert>
        )}
        {error && (
          <Alert variant="destructive">
            <AlertCircleIcon />
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        )}
        {noEvents && (
          <Alert>
            <TriangleAlertIcon />
            <AlertTitle>No samples yet</AlertTitle>
            <AlertDescription>
              The browser has not sent any motion events. This device may have no accelerometer (most laptops), or motion
              access is blocked in the site settings.
            </AlertDescription>
          </Alert>
        )}

        <div className="flex flex-wrap items-center gap-3">
          <ToggleGroup
            variant="outline"
            size="sm"
            spacing={0}
            value={[axis]}
            onValueChange={(v) => v[0] && setAxis(v[0] as Axis)}
            aria-label="Axis"
          >
            {(["x", "y", "z"] as Axis[]).map((a) => (
              <ToggleGroupItem key={a} value={a} className="w-10 font-mono aria-pressed:bg-primary aria-pressed:text-primary-foreground aria-pressed:hover:bg-primary/90">
                {a}
              </ToggleGroupItem>
            ))}
          </ToggleGroup>
          {status === "recording" ? (
            <Button variant="destructive" onClick={stop}>
              <SquareIcon data-icon="inline-start" />
              Stop
            </Button>
          ) : status === "idle" || status === "starting" ? (
            <Button onClick={start} disabled={!!blocked || status === "starting"}>
              {status === "starting" ? <Spinner data-icon="inline-start" /> : <CircleIcon data-icon="inline-start" className="fill-current" />}
              Start recording
            </Button>
          ) : null}
          {status === "recording" && live && (
            <span className="font-mono text-sm tabular-nums">
              {fixed(live.wall, 1)} s · {live.n.toLocaleString()} samples · {fixed(live.rate, 1)} Hz
            </span>
          )}
        </div>

        {status === "recording" && (
          <>
            <dl className="grid grid-cols-3 gap-3 text-xs">
              {(["x", "y", "z"] as Axis[]).map((a, i) => (
                <div key={a} className="flex flex-col gap-0.5">
                  <dt className="text-muted-foreground">a_{a} (with gravity)</dt>
                  <dd className="font-mono tabular-nums">{live?.last ? `${fmt(live.last[i], 3)} g` : "—"}</dd>
                </div>
              ))}
            </dl>
            <AxisCaption y={`a_${axis} [g], last ${WINDOW_S} s, gravity included`} x="t [s]">
              <ChartContainer config={config} className="aspect-auto h-48 w-full">
                <LineChart data={live?.points ?? []} margin={{ left: 0, right: 12, top: 8, bottom: 0 }}>
                  <CartesianGrid vertical={false} />
                  <XAxis dataKey="t" type="number" domain={["dataMin", "dataMax"]} tickFormatter={tickNum} tickLine={false} height={20} />
                  <YAxis width={52} domain={["auto", "auto"]} tickFormatter={tickNum} tickLine={false} axisLine={false} />
                  <Line dataKey="a" dot={false} isAnimationActive={false} stroke="var(--color-a)" strokeWidth={1} />
                </LineChart>
              </ChartContainer>
            </AxisCaption>
          </>
        )}

        {(status === "stopped" || status === "saving") && rec && (
          <div className="flex flex-col gap-4 rounded-xl border bg-muted/20 p-3 sm:p-4">
            {!preview ? (
              <p className="text-sm text-muted-foreground">
                No samples were recorded{rec.skipped ? ` (${rec.skipped} events had no acceleration values)` : ""}.
              </p>
            ) : (
              <>
                <dl className="grid grid-cols-2 gap-x-4 gap-y-2 text-xs sm:grid-cols-4">
                  <Stat k="Duration" v={`${fixed(preview.duration, 2)} s`} />
                  <Stat k="Samples" v={preview.n.toLocaleString()} />
                  <Stat k="Sample rate" v={`${fixed(preview.rate, 1)} Hz`} />
                  <Stat k={`Peak |a_${axis}|`} v={`${fmt(preview.pga)} g`} />
                </dl>
                <AxisCaption y={`a_${axis} [g], mean (${fmt(preview.mean, 3)} g) removed`} x="t [s]">
                  <ChartContainer config={config} className="aspect-auto h-48 w-full">
                    <LineChart data={preview.points} margin={{ left: 0, right: 12, top: 8, bottom: 0 }}>
                      <CartesianGrid vertical={false} />
                      <XAxis dataKey="t" type="number" domain={[0, "dataMax"]} tickFormatter={tickNum} tickLine={false} height={20} />
                      <YAxis width={52} tickFormatter={tickNum} tickLine={false} axisLine={false} />
                      <ReferenceLine y={0} stroke="var(--border)" />
                      <Line dataKey="a" dot={false} isAnimationActive={false} stroke="var(--color-a)" strokeWidth={1} />
                    </LineChart>
                  </ChartContainer>
                </AxisCaption>
                <FieldGroup className="grid gap-4 sm:grid-cols-2">
                  <Field>
                    <FieldLabel htmlFor="rec-name">Name</FieldLabel>
                    <Input id="rec-name" value={name} onChange={(e) => setName(e.target.value)} />
                  </Field>
                  <Field>
                    <FieldLabel>Signal</FieldLabel>
                    <Select
                      items={[
                        { value: "raw", label: "Raw (gravity included, mean removed)" },
                        { value: "linear", label: "Linear (OS gravity removal)" },
                      ]}
                      value={signal}
                      onValueChange={(v) => v && setSignal(v as Signal)}
                    >
                      <SelectTrigger className="w-full">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="raw">Raw (gravity included, mean removed)</SelectItem>
                        <SelectItem value="linear" disabled={!rec.l}>
                          Linear (OS gravity removal){!rec.l && " — not reported by this device"}
                        </SelectItem>
                      </SelectContent>
                    </Select>
                    <FieldDescription>
                      All three axes are saved as separate CSVs in g; the axis chosen above becomes this task&apos;s recording.
                    </FieldDescription>
                  </Field>
                </FieldGroup>
              </>
            )}
            <div className="flex flex-wrap gap-2">
              {preview && (
                <Button onClick={save} disabled={status === "saving"}>
                  {status === "saving" ? <Spinner data-icon="inline-start" /> : <SaveIcon data-icon="inline-start" />}
                  Save to server
                </Button>
              )}
              <Button variant="outline" onClick={discard} disabled={status === "saving"}>
                <Trash2Icon data-icon="inline-start" />
                Discard
              </Button>
            </div>
          </div>
        )}

        {status === "idle" && current && (
          <p className="text-xs text-muted-foreground">
            This task uses <span className="font-mono">{displayPath(current).split("/").pop()}</span>. A new recording is
            saved as new files and replaces it here; earlier recordings stay in the waveform library.
          </p>
        )}
      </CardContent>
    </Card>
  )
}

function Stat({ k, v }: { k: string; v: React.ReactNode }) {
  return (
    <div className="flex min-w-0 flex-col gap-0.5">
      <dt className="text-muted-foreground">{k}</dt>
      <dd className="truncate font-mono tabular-nums">{v}</dd>
    </div>
  )
}
