"use client"

import * as React from "react"
import { CartesianGrid, Line, LineChart, ReferenceLine, XAxis, YAxis } from "recharts"
import { AlertCircleIcon, GitCompareArrowsIcon, SmartphoneIcon } from "lucide-react"
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { ChartContainer, ChartTooltip, type ChartConfig } from "@/components/ui/chart"
import { Field, FieldGroup, FieldLabel } from "@/components/ui/field"
import { InputGroup, InputGroupAddon, InputGroupInput, InputGroupText } from "@/components/ui/input-group"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Skeleton } from "@/components/ui/skeleton"
import { Spinner } from "@/components/ui/spinner"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { Toggle } from "@/components/ui/toggle"
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group"
import { AxisCaption, logTicks, tickNum, tip } from "@/components/task/chart-bits"
import { WaveformCard } from "@/components/task/waveform-card"
import { waveformParams } from "@/components/task/waveform-inspector"
import { useTasks } from "@/components/tasks-provider"
import { api } from "@/lib/api"
import { fixed, fmt } from "@/lib/format"
import { displayPath, isMseed, validate, type Params } from "@/lib/params"
import type { Preview } from "@/lib/types"

// Recording (solid) vs. any library waveform (dashed), both loaded through /api/waveforms/preview, i.e. exactly as a
// builder run would load them. Black/white: the two series differ by dash pattern, not colour.

const config = {
  r: { label: "Recording", color: "var(--foreground)" },
  c: { label: "Comparison", color: "var(--muted-foreground)" },
} satisfies ChartConfig
const DASH = "5 3"

/** Debounced, abortable preview of one waveform; `params` null = nothing to load. */
function usePreview(params: Params | null) {
  const key = params ? JSON.stringify(params) : null
  const [state, setState] = React.useState<{ key: string; data?: Preview; error?: string } | null>(null)
  const [loading, setLoading] = React.useState(false)
  React.useEffect(() => {
    if (!key) return
    const ctl = new AbortController()
    const t = setTimeout(() => {
      setLoading(true)
      api
        .preview(JSON.parse(key), ctl.signal)
        .then((data) => setState({ key, data }))
        .catch((e) => e.name !== "AbortError" && setState({ key, error: e.message }))
        .finally(() => !ctl.signal.aborted && setLoading(false))
    }, 450)
    return () => {
      clearTimeout(t)
      ctl.abort()
    }
  }, [key])
  // keep showing the last data while a new one loads
  return { data: key ? state?.data : undefined, error: state?.key === key ? state?.error : undefined, loading: !!key && loading }
}

const fileName = (id: string) => (id === "elcentro" ? "El Centro NS" : displayPath(id).split("/").pop() ?? id)
const axisOf = (id: string) => /_([xyz])\.csv$/.exec(id)?.[1] ?? null

function dominantFrequency(p: Preview) {
  let k = 0
  for (let i = 1; i < p.spectrum.amp.length; i++) if (p.spectrum.amp[i] > p.spectrum.amp[k]) k = i
  return p.spectrum.f[k]
}

type Props = {
  params: Params
  errors: Record<string, string>
  onChange: (key: string, value: string) => void
  onChangeMany: (patch: Params) => void
}

export function CompareCard({ params, errors, onChange, onChangeMany }: Props) {
  const { library } = useTasks()
  const recId = params.recording
  const recordings = (library?.waveforms ?? []).filter((w) => w.group === "Recordings")
  const recItems = recordings.map((w) => ({ value: w.id, label: w.name }))
  if (recId && !recItems.some((r) => r.value === recId)) recItems.unshift({ value: recId, label: fileName(recId) })

  // the other axes of the same recording, if present
  const axis = axisOf(recId)
  const sibling = (a: string) => recId.replace(/_[xyz]\.csv$/, `_${a}.csv`)
  const axes = axis ? (["x", "y", "z"] as const).filter((a) => recordings.some((w) => w.id === sibling(a))) : []

  const rec = usePreview(recId ? { source: recId, units: "g", t_start: "0" } : null)
  const wp = waveformParams(params)
  const waveErr = Object.keys(validate("rstar", { ...params, u_cap_mm: "1" })).some((k) => k in wp)
  const cmpBlocked = waveErr || (isMseed(params.source) && !params.channel)
  const cmp = usePreview(cmpBlocked ? null : wp)

  const normalize = params.cmp_normalize === "1"
  const align = params.cmp_align === "1"
  const offsetRaw = params.cmp_offset ?? "0"
  const offset = Number(offsetRaw)
  const offsetErr = offsetRaw.trim() !== "" && !Number.isFinite(offset) ? "not a number" : null

  const R = rec.data
  const C = cmp.data
  const time = React.useMemo(() => {
    const pts: { t: number; r?: number; c?: number }[] = []
    if (R) {
      const s = normalize ? 1 / R.stats.pga_g : 1, t0 = align ? R.stats.t_pga_s : 0
      R.t.forEach((t, i) => pts.push({ t: t - t0, r: R.a_g[i] * s }))
    }
    if (C) {
      const s = normalize ? 1 / C.stats.pga_g : 1, t0 = (align ? C.stats.t_pga_s : 0) - (offsetErr ? 0 : offset || 0)
      C.t.forEach((t, i) => pts.push({ t: t - t0, c: C.a_g[i] * s }))
    }
    return pts.sort((a, b) => a.t - b.t)
  }, [R, C, normalize, align, offset, offsetErr])
  const spectrum = React.useMemo(() => {
    const pts: { f: number; r?: number; c?: number }[] = []
    if (R) R.spectrum.f.forEach((f, i) => R.spectrum.amp[i] > 0 && pts.push({ f, r: R.spectrum.amp[i] / (normalize ? R.stats.pga_g : 1) }))
    if (C) C.spectrum.f.forEach((f, i) => C.spectrum.amp[i] > 0 && pts.push({ f, c: C.spectrum.amp[i] / (normalize ? C.stats.pga_g : 1) }))
    return pts.sort((a, b) => a.f - b.f)
  }, [R, C, normalize])

  const aUnit = normalize ? "a / PGA" : "a [g]"
  const ampUnit = normalize ? "|A(f)| / PGA [s]" : "|A(f)| [g·s]"
  const recName = recId ? fileName(recId) : "—"
  const cmpName = C?.meta.trace_id ?? fileName(params.source)

  return (
    <div className="flex flex-col gap-4">
      <div className="grid gap-4 xl:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <SmartphoneIcon className="size-4" />
              Recording
            </CardTitle>
            <CardDescription>A saved accelerometer recording (one axis, in g, mean removed).</CardDescription>
          </CardHeader>
          <CardContent>
            <FieldGroup className="gap-4">
              <Field>
                <FieldLabel>File</FieldLabel>
                <Select items={recItems} value={recId || null} onValueChange={(v) => v && onChange("recording", v as string)}>
                  <SelectTrigger className="w-full">
                    <SelectValue placeholder="Choose a recording" />
                  </SelectTrigger>
                  <SelectContent>
                    {recItems.map((r) => (
                      <SelectItem key={r.value} value={r.value}>
                        {r.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </Field>
              {axes.length > 1 && (
                <Field>
                  <FieldLabel>Axis</FieldLabel>
                  <ToggleGroup
                    variant="outline"
                    size="sm"
                    spacing={0}
                    value={axis ? [axis] : []}
                    onValueChange={(v) => v[0] && onChange("recording", sibling(v[0] as string))}
                    aria-label="Axis"
                  >
                    {axes.map((a) => (
                      <ToggleGroupItem key={a} value={a} className="w-10 font-mono aria-pressed:bg-primary aria-pressed:text-primary-foreground aria-pressed:hover:bg-primary/90">
                        {a}
                      </ToggleGroupItem>
                    ))}
                  </ToggleGroup>
                </Field>
              )}
              {rec.error && (
                <Alert variant="destructive">
                  <AlertCircleIcon />
                  <AlertTitle>Could not load the recording</AlertTitle>
                  <AlertDescription className="break-words">{rec.error}</AlertDescription>
                </Alert>
              )}
            </FieldGroup>
          </CardContent>
        </Card>
        <WaveformCard
          params={params}
          errors={errors}
          onChange={onChange}
          onChangeMany={onChangeMany}
          inspector={false}
          title="Compare with"
          description="Any record from the library, an upload or another recording, with optional PGA scaling and window."
        />
      </div>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <GitCompareArrowsIcon className="size-4" />
            Comparison
            {(rec.loading || cmp.loading) && <Spinner className="size-3.5 text-muted-foreground" />}
          </CardTitle>
          <CardDescription>Both records exactly as a builder run would load them.</CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-4">
          <div className="flex flex-wrap items-end gap-3">
            <Toggle variant="outline" size="sm" className="aria-pressed:bg-primary aria-pressed:text-primary-foreground aria-pressed:hover:bg-primary/90" pressed={normalize} onPressedChange={(p) => onChange("cmp_normalize", p ? "1" : "0")}>
              Normalise to PGA
            </Toggle>
            <Toggle variant="outline" size="sm" className="aria-pressed:bg-primary aria-pressed:text-primary-foreground aria-pressed:hover:bg-primary/90" pressed={align} onPressedChange={(p) => onChange("cmp_align", p ? "1" : "0")}>
              Align at PGA
            </Toggle>
            <Field className="w-44" data-invalid={!!offsetErr || undefined}>
              <FieldLabel htmlFor="cmp-offset" className="text-xs">
                Comparison time offset
              </FieldLabel>
              <InputGroup>
                <InputGroupInput
                  id="cmp-offset"
                  value={offsetRaw}
                  inputMode="decimal"
                  autoComplete="off"
                  className="font-mono tabular-nums"
                  aria-invalid={!!offsetErr || undefined}
                  onChange={(e) => onChange("cmp_offset", e.target.value)}
                />
                <InputGroupAddon align="inline-end">
                  <InputGroupText>s</InputGroupText>
                </InputGroupAddon>
              </InputGroup>
            </Field>
          </div>

          <Legend rec={recName} cmp={cmpName} />

          {cmp.error && (
            <Alert variant="destructive">
              <AlertCircleIcon />
              <AlertTitle>Could not load the comparison record</AlertTitle>
              <AlertDescription className="break-words">{cmp.error}</AlertDescription>
            </Alert>
          )}
          {cmpBlocked && (
            <p className="text-xs text-muted-foreground">
              {waveErr ? "Fix the highlighted waveform fields to load the comparison record." : "Choose a trace for the comparison record."}
            </p>
          )}

          {!R && !C ? (
            <Skeleton className="h-64 w-full" />
          ) : (
            <Tabs defaultValue="time">
              <TabsList>
                <TabsTrigger value="time">Time history</TabsTrigger>
                <TabsTrigger value="spectrum">Fourier spectrum</TabsTrigger>
              </TabsList>
              <TabsContent value="time">
                <AxisCaption y={aUnit} x={align ? "t − t_PGA [s]" : "t [s]"}>
                  <ChartContainer config={config} className="aspect-auto h-64 w-full sm:h-80">
                    <LineChart data={time} margin={{ left: 0, right: 12, top: 12, bottom: 0 }}>
                      <CartesianGrid vertical={false} />
                      <XAxis dataKey="t" type="number" domain={["auto", "auto"]} tickFormatter={tickNum} tickLine={false} height={20} />
                      <YAxis width={52} tickFormatter={tickNum} tickLine={false} axisLine={false} />
                      <ChartTooltip
                        cursor={{ stroke: "var(--border)" }}
                        content={tip<{ t: number; r?: number; c?: number }>((d) => ({
                          rows: [
                            ["t", `${fixed(d.t, 3)} s`],
                            d.r !== undefined ? ["recording", `${fmt(d.r)}${normalize ? "" : " g"}`] : ["comparison", `${fmt(d.c)}${normalize ? "" : " g"}`],
                          ],
                        }))}
                      />
                      <ReferenceLine y={0} stroke="var(--border)" />
                      {align && <ReferenceLine x={0} stroke="var(--border)" strokeDasharray="2 2" />}
                      <Line dataKey="c" connectNulls dot={false} isAnimationActive={false} stroke="var(--color-c)" strokeWidth={1} strokeDasharray={DASH} />
                      <Line dataKey="r" connectNulls dot={false} isAnimationActive={false} stroke="var(--color-r)" strokeWidth={1.25} />
                    </LineChart>
                  </ChartContainer>
                </AxisCaption>
              </TabsContent>
              <TabsContent value="spectrum">
                <AxisCaption y={ampUnit} x="f [Hz]">
                  <ChartContainer config={config} className="aspect-auto h-64 w-full sm:h-80">
                    <LineChart data={spectrum} margin={{ left: 0, right: 12, top: 12, bottom: 0 }}>
                      <CartesianGrid vertical={false} />
                      <XAxis
                        dataKey="f"
                        type="number"
                        scale="log"
                        domain={["dataMin", "dataMax"]}
                        allowDataOverflow
                        ticks={spectrum.length ? logTicks(spectrum[0].f, spectrum[spectrum.length - 1].f) : []}
                        tickFormatter={tickNum}
                        tickLine={false}
                        height={20}
                      />
                      <YAxis type="number" scale="log" domain={["auto", "auto"]} allowDataOverflow width={52} tickFormatter={tickNum} tickLine={false} axisLine={false} />
                      <ChartTooltip
                        cursor={{ stroke: "var(--border)" }}
                        content={tip<{ f: number; r?: number; c?: number }>((d) => ({
                          rows: [
                            ["f", `${fmt(d.f)} Hz`],
                            d.r !== undefined ? ["recording", fmt(d.r)] : ["comparison", fmt(d.c)],
                          ],
                        }))}
                      />
                      <Line dataKey="c" connectNulls dot={false} isAnimationActive={false} stroke="var(--color-c)" strokeWidth={1} strokeDasharray={DASH} />
                      <Line dataKey="r" connectNulls dot={false} isAnimationActive={false} stroke="var(--color-r)" strokeWidth={1.25} />
                    </LineChart>
                  </ChartContainer>
                </AxisCaption>
              </TabsContent>
            </Tabs>
          )}

          <StatsTable R={R} C={C} />
        </CardContent>
      </Card>
    </div>
  )
}

function Legend({ rec, cmp }: { rec: string; cmp: string }) {
  return (
    <div className="flex flex-wrap gap-x-6 gap-y-1 text-xs">
      <span className="flex min-w-0 items-center gap-2">
        <svg width="28" height="6" aria-hidden className="shrink-0">
          <line x1="0" y1="3" x2="28" y2="3" stroke="var(--foreground)" strokeWidth="1.5" />
        </svg>
        <span className="truncate font-mono">{rec}</span>
      </span>
      <span className="flex min-w-0 items-center gap-2">
        <svg width="28" height="6" aria-hidden className="shrink-0">
          <line x1="0" y1="3" x2="28" y2="3" stroke="var(--muted-foreground)" strokeWidth="1.5" strokeDasharray={DASH} />
        </svg>
        <span className="truncate font-mono">{cmp}</span>
      </span>
    </div>
  )
}

function StatsTable({ R, C }: { R?: Preview; C?: Preview }) {
  const rows: [string, (p: Preview) => string][] = [
    ["PGA [g]", (p) => fmt(p.stats.pga_g)],
    ["t at PGA [s]", (p) => fixed(p.stats.t_pga_s, 3)],
    ["RMS [g]", (p) => fmt(p.stats.rms_g)],
    ["Duration [s]", (p) => fixed(p.meta.length_s, 2)],
    ["Sample rate [Hz]", (p) => fmt(1 / p.meta.dt)],
    ["Samples", (p) => p.meta.n.toLocaleString()],
    ["Peak of Fourier spectrum [Hz]", (p) => fmt(dominantFrequency(p), 3)],
  ]
  return (
    <div className="overflow-hidden rounded-xl border">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead />
            <TableHead className="text-right">Recording</TableHead>
            <TableHead className="text-right">Comparison</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map(([k, f]) => (
            <TableRow key={k}>
              <TableCell className="text-muted-foreground">{k}</TableCell>
              <TableCell className="text-right font-mono tabular-nums">{R ? f(R) : "—"}</TableCell>
              <TableCell className="text-right font-mono tabular-nums">{C ? f(C) : "—"}</TableCell>
            </TableRow>
          ))}
          <TableRow>
            <TableCell className="text-muted-foreground">PGA ratio recording / comparison</TableCell>
            <TableCell colSpan={2} className="text-right font-mono tabular-nums">
              {R && C ? fmt(R.stats.pga_g / C.stats.pga_g) : "—"}
            </TableCell>
          </TableRow>
        </TableBody>
      </Table>
    </div>
  )
}
