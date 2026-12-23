import { t } from '../i18n/index.js'

export const pace = sec => (sec == null ? '–' : `${Math.floor(sec / 60)}:${String(sec % 60).padStart(2, '0')}/km`)

// Why the server refused a file; each maps to the i18n key `runs.error.<code>`.
const ERRORS = {
  too_large: t('runs.error.too_large'),
  unreadable: t('runs.error.unreadable'),
  zip_without_one_fit: t('runs.error.zip_without_one_fit'),
  not_a_run: t('runs.error.not_a_run'),
  no_distance: t('runs.error.no_distance'),
  analysis_failed: t('runs.error.analysis_failed'),
}

const taken = message => ({ ok: true, message })
const refused = message => ({ ok: false, message })

const listeners = new Set()

// Calls `listener` after an upload that stored a run, or may have; returns how to stop.
export function onRunStored(listener) {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

// Uploads one file and returns { ok, message }: whether it was taken, and what happened in the runner's language.
export async function uploadRunFile(file) {
  try {
    const res = await fetch('/runs/upload', {
      method: 'POST',
      headers: { 'Content-Type': 'application/octet-stream' },
      body: file,
    })
    const body = await res.json().catch(() => ({}))
    if (res.ok || body.detail === 'analysis_failed') listeners.forEach(listener => listener())
    if (!res.ok) return refused(ERRORS[body.detail] ?? t('runs.error.failed'))
    if (body.matched) return taken(t('runs.uploadedMatched'))
    if (!body.duplicate) return taken(t('runs.uploaded'))
    return taken(body.added ? t('runs.uploadedAdded') : t('runs.uploadedBefore'))
  } catch {
    return refused(t('runs.error.failed'))
  }
}
