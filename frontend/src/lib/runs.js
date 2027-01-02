import { t } from '../i18n/index.js'
import { adherenceLabel, typeLabel } from './labels.js'

export const pace = sec => (sec == null ? '–' : `${Math.floor(sec / 60)}:${String(sec % 60).padStart(2, '0')}/km`)

const COMPASS = ['n', 'ne', 'e', 'se', 's', 'sw', 'w', 'nw']

// One figure when the start and the end round to the same, else "start → end".
const range = (start, end) => {
  const [from, to] = [Math.round(start), Math.round(end)]
  return from === to ? `${from}` : `${from} → ${to}`
}

// A run's weather from `GET /runs`, one line each: temperature, "feels like", humidity and the wind,
// leaving out what is not known. Empty without weather.
export function weatherLines(weather) {
  if (!weather) return []
  const lines = [`${range(weather.temperatureStartC, weather.temperatureEndC)}°C`]
  if (weather.apparentStartC != null && weather.apparentEndC != null) {
    lines.push(t('runs.weather.feelsLike', { value: range(weather.apparentStartC, weather.apparentEndC) }))
  }
  lines.push(t('runs.weather.humidity', { value: range(weather.humidityStartPct, weather.humidityEndPct) }))
  if (weather.windKmh != null) {
    const speed = Math.round(weather.windKmh)
    lines.push(weather.windFromDeg == null
      ? t('runs.weather.windNoDirection', { speed })
      : t('runs.weather.wind', { speed, from: t(`runs.weather.from.${COMPASS[Math.round(weather.windFromDeg / 45) % 8]}`) }))
  }
  return lines
}

// Why the server refused a file; each maps to the i18n key `runs.error.<code>`.
const ERRORS = {
  too_large: t('runs.error.too_large'),
  unreadable: t('runs.error.unreadable'),
  zip_without_one_fit: t('runs.error.zip_without_one_fit'),
  not_a_run: t('runs.error.not_a_run'),
  no_distance: t('runs.error.no_distance'),
}

// Asks the coach to comment on a stored run (one AI call; again replaces the comment): { ok, message }, `message`
// being what to tell the runner when it was not made.
export async function commentRun(id) {
  try {
    const res = await fetch(`/runs/${id}/comment`, { method: 'POST' })
    if (res.ok) return { ok: true, run: await res.json() }
  } catch {
    // answered below
  }
  return { ok: false, message: t('runs.commentError') }
}

// "Pace: đúng mục tiêu", "Nhịp tim: …" for a run with an Adherence; empty without one.
export function adherenceLines(match) {
  return [
    ['runs.paceAdherence', match?.paceAdherence],
    ['runs.hrAdherence', match?.hrAdherence],
    ['runs.loadAdherence', match?.loadAdherence],
  ]
    .filter(([, value]) => value)
    .map(([key, value]) => t(key, {
      value: key === 'runs.paceAdherence' && value === 'unavailable' ? t('runs.paceNotJudged') : adherenceLabel(value),
    }))
}

export const adherenceText = match => adherenceLines(match).join(' · ')

export const matchText = match =>
  [typeLabel(match.workoutType), match.mismatch && t('runs.mismatch')].filter(Boolean).join(' · ')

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
    if (res.ok) listeners.forEach(listener => listener())
    if (!res.ok) return refused(ERRORS[body.detail] ?? t('runs.error.failed'))
    if (body.matched) return taken(t('runs.uploadedMatched'))
    if (!body.duplicate) return taken(t('runs.uploaded'))
    return taken(body.added ? t('runs.uploadedAdded') : t('runs.uploadedBefore'))
  } catch {
    return refused(t('runs.error.failed'))
  }
}
