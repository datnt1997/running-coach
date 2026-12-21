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

// Uploads one file and returns what happened, in the runner's language.
export async function uploadRunFile(file) {
  try {
    const res = await fetch('/runs/upload', {
      method: 'POST',
      headers: { 'Content-Type': 'application/octet-stream' },
      body: file,
    })
    const body = await res.json().catch(() => ({}))
    if (!res.ok) return ERRORS[body.detail] ?? t('runs.error.failed')
    if (body.matched) return t('runs.uploadedMatched')
    return body.duplicate ? t('runs.uploadedBefore') : t('runs.uploaded')
  } catch {
    return t('runs.error.failed')
  }
}
