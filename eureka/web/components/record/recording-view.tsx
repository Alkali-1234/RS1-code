"use client"

import * as React from "react"
import { toast } from "sonner"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { SmartphoneIcon } from "lucide-react"
import { PageHeader } from "@/components/page-header"
import { useTasks } from "@/components/tasks-provider"
import { CompareCard } from "@/components/record/compare-card"
import { RecorderCard } from "@/components/record/recorder-card"
import { TaskActions, TaskNameInput } from "@/components/task/task-header"
import { api } from "@/lib/api"
import { TASK_TYPES, paramsEqual, validate, type Params } from "@/lib/params"
import type { Task } from "@/lib/types"

/** A recording task: capture with the device accelerometer, then compare the saved recording with another record. */
export function RecordingView({ task }: { task: Task }) {
  const { upsert } = useTasks()
  const [draft, setDraft] = React.useState<Params>(task.params)
  const [tab, setTab] = React.useState<string>(task.params.recording ? "compare" : "record")

  // ---- autosave (debounced), as in TaskView
  const saved = React.useRef<Params>(task.params)
  const save = React.useCallback(
    async (p: Params) => {
      if (paramsEqual(p, saved.current)) return
      try {
        const t = await api.updateTask(task.id, { params: p })
        saved.current = p
        upsert(t)
      } catch (e) {
        toast.error("Could not save the settings", { description: (e as Error).message })
      }
    },
    [task.id, upsert]
  )
  React.useEffect(() => {
    const t = setTimeout(() => void save(draft), 600)
    return () => clearTimeout(t)
  }, [draft, save])

  const onChange = React.useCallback((key: string, value: string) => setDraft((d) => ({ ...d, [key]: value })), [])
  const onChangeMany = React.useCallback((patch: Params) => setDraft((d) => ({ ...d, ...patch })), [])

  const errors = validate("rstar", { ...draft, u_cap_mm: "1" })

  return (
    <>
      <PageHeader>
        <Badge variant="outline" className="hidden shrink-0 sm:inline-flex">
          {TASK_TYPES.record.title}
        </Badge>
        <TaskNameInput task={task} />
        <TaskActions task={task} beforeDuplicate={() => save(draft)} />
      </PageHeader>

      <main className="mx-auto flex w-full max-w-7xl flex-1 flex-col gap-4 p-4 md:p-6">
        <Tabs value={tab} onValueChange={(v) => setTab(v as string)}>
          <TabsList>
            <TabsTrigger value="record">Record</TabsTrigger>
            <TabsTrigger value="compare">Compare</TabsTrigger>
          </TabsList>
          {/* kept mounted so switching tabs never interrupts a recording */}
          <TabsContent value="record" keepMounted className="pt-2">
            <div className="mx-auto max-w-3xl">
              <RecorderCard
                taskName={task.name}
                current={draft.recording}
                onSaved={(info, axis) => {
                  onChange("recording", info.files[axis])
                  setTab("compare")
                }}
              />
            </div>
          </TabsContent>
          <TabsContent value="compare" className="pt-2">
            {!draft.recording && (
              <div className="mb-4 flex flex-wrap items-center gap-3 rounded-lg border border-dashed px-3 py-2 text-xs text-muted-foreground">
                <SmartphoneIcon className="size-4" />
                No recording yet. Record one, or choose a saved recording below.
                <Button size="sm" variant="outline" className="ml-auto" onClick={() => setTab("record")}>
                  Record
                </Button>
              </div>
            )}
            <CompareCard params={draft} errors={errors} onChange={onChange} onChangeMany={onChangeMany} />
          </TabsContent>
        </Tabs>
      </main>
    </>
  )
}
