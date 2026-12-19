"use client"

import * as React from "react"
import { useRouter } from "next/navigation"
import { toast } from "sonner"
import { CopyIcon, EllipsisVerticalIcon, Trash2Icon } from "lucide-react"
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter,
  AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog"
import { Button } from "@/components/ui/button"
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu"
import { useTasks } from "@/components/tasks-provider"
import { api } from "@/lib/api"
import type { Task } from "@/lib/types"

// Header pieces shared by the builder tasks and the recording tasks: inline rename, and the duplicate / delete menu.

export function TaskNameInput({ task }: { task: Task }) {
  const { upsert } = useTasks()
  const [name, setName] = React.useState(task.name)

  async function rename() {
    const n = name.trim()
    if (!n || n === task.name) return setName(task.name)
    try {
      upsert(await api.updateTask(task.id, { name: n }))
    } catch (e) {
      toast.error("Could not rename", { description: (e as Error).message })
      setName(task.name)
    }
  }

  return (
    <input
      aria-label="Task name"
      value={name}
      onChange={(e) => setName(e.target.value)}
      onBlur={rename}
      onKeyDown={(e) => {
        if (e.key === "Enter") e.currentTarget.blur()
        if (e.key === "Escape") {
          setName(task.name)
          e.currentTarget.blur()
        }
      }}
      className="min-w-0 flex-1 truncate rounded-md bg-transparent px-1.5 py-1 font-heading text-sm font-medium outline-none hover:bg-muted focus:bg-muted focus-visible:ring-2 focus-visible:ring-ring/50"
    />
  )
}

/** `beforeDuplicate` flushes unsaved edits so the copy gets them. */
export function TaskActions({ task, beforeDuplicate }: { task: Task; beforeDuplicate?: () => Promise<unknown> }) {
  const router = useRouter()
  const { upsert, remove } = useTasks()
  const [confirmDelete, setConfirmDelete] = React.useState(false)

  async function duplicate() {
    await beforeDuplicate?.()
    try {
      const t = await api.duplicateTask(task.id)
      upsert(t)
      router.push(`/tasks/${t.id}`)
    } catch (e) {
      toast.error("Could not duplicate", { description: (e as Error).message })
    }
  }

  async function del() {
    try {
      await api.deleteTask(task.id)
      remove(task.id)
      router.push("/")
    } catch (e) {
      toast.error("Could not delete", { description: (e as Error).message })
    }
  }

  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger render={<Button variant="ghost" size="icon-sm" aria-label="More actions" />}>
          <EllipsisVerticalIcon />
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="w-44">
          <DropdownMenuItem onClick={duplicate}>
            <CopyIcon />
            Duplicate
          </DropdownMenuItem>
          <DropdownMenuSeparator />
          <DropdownMenuItem variant="destructive" onClick={() => setConfirmDelete(true)}>
            <Trash2Icon />
            Delete task
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>

      <AlertDialog open={confirmDelete} onOpenChange={setConfirmDelete}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete “{task.name}”?</AlertDialogTitle>
            <AlertDialogDescription>
              {task.script === "record"
                ? "This removes the task. Saved recordings stay on the server (web-data/recordings/), so other tasks that use them keep working. This cannot be undone."
                : `This removes the task, all ${task.runs.length} run${task.runs.length === 1 ? "" : "s"} and their output files from the server. A running simulation is stopped first. This cannot be undone.`}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction variant="destructive" onClick={del}>
              Delete
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  )
}
