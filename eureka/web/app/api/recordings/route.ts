import { z } from "zod"
import { RecordingError, saveRecording } from "@/lib/server/recordings"
import { listLibrary } from "@/lib/server/waveforms"
import { handle, json } from "@/lib/server/http"

export const dynamic = "force-dynamic"

// 10 min at 200 Hz; the recorder stops at 10 min and browsers deliver ~60 Hz
const MAX_SAMPLES = 120_000
const col = z.array(z.number().finite()).min(2).max(MAX_SAMPLES)

const Body = z.object({
  name: z.string().trim().min(1).max(200),
  signal: z.enum(["raw", "linear"]),
  userAgent: z.string().max(500).optional(),
  t: col,
  gx: col,
  gy: col,
  gz: col,
  lx: col.optional(),
  ly: col.optional(),
  lz: col.optional(),
})

/** Save a devicemotion recording: raw JSON + one resampled CSV per axis in web-data/recordings/. */
export const POST = handle(async (req: Request) => {
  const b = Body.safeParse(await req.json().catch(() => null))
  if (!b.success) return json({ error: "invalid body: " + b.error.issues.map((i) => i.message).join("; ") }, 400)
  try {
    const info = await saveRecording(b.data)
    return json({ info, library: await listLibrary() }, 201)
  } catch (e) {
    if (e instanceof RecordingError) return json({ error: e.message }, 400)
    throw e
  }
})
