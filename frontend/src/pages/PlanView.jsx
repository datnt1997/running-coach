import { useEffect, useRef, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { t } from '../i18n/index.js'
import { dayLabel, phaseLabel, typeLabel } from '../lib/labels.js'
import { targetZoneText } from '../lib/zones.js'
import ZoneHint from '../components/ZoneHint.jsx'
import WorkoutDetail from '../components/WorkoutDetail.jsx'
import TargetPaces from '../components/TargetPaces.jsx'
import SkeletonWeek from '../components/SkeletonWeek.jsx'
import RebaseNotice from '../components/RebaseNotice.jsx'
import UpdateFitness from '../components/UpdateFitness.jsx'
import {
  weekState, kindLabelKey, retryWeekDetail, dismissRebaseNotice, redoCounts, redoDelay, redoWeeks, plannedKmDiffers,
} from '../lib/planWeeks.js'

const POLL_MS = 3000

const PHASE_CLASS = {
  base: 'phase-base',
  build: 'phase-build',
  peak: 'phase-peak',
  taper: 'phase-taper',
  race: 'phase-race',
}

export default function PlanView() {
  const { goalId } = useParams()
  const [plan, setPlan] = useState(null)
  const [status, setStatus] = useState('generating')
  const [error, setError] = useState(null)
  const timer = useRef(null)
  const lastPending = useRef(null) // pending weeks before the previous redo call

  async function poll() {
    try {
      const res = await fetch(`/goal/${goalId}/plan`)
      if (res.status === 404) {
        setError(t('plan.notFound'))
        clearInterval(timer.current)
        return
      }
      const data = await res.json()
      setStatus(data.status)
      if (data.status === 'ready') {
        setPlan(data)
        clearInterval(timer.current)
      } else if (data.status === 'failed') {
        setError(t('plan.failed'))
        clearInterval(timer.current)
      }
    } catch {
      setError(t('plan.networkError'))
      clearInterval(timer.current)
    }
  }

  useEffect(() => {
    poll()
    timer.current = setInterval(poll, POLL_MS)
    return () => clearInterval(timer.current)
  }, [goalId])

  // One redo call at a time: the next is scheduled only once this one has changed `plan`.
  useEffect(() => {
    const delay = plan && redoDelay(plan.weeks, lastPending.current)
    if (delay == null) return
    let stale = false
    const id = setTimeout(async () => {
      lastPending.current = redoCounts(plan.weeks).pending
      const updated = await redoWeeks(plan.planId)
      if (!stale) setPlan(updated ?? { ...plan })
    }, delay)
    return () => {
      stale = true
      clearTimeout(id)
    }
  }, [plan])

  if (error) return (
    <div>
      <p className="api-error" style={{ marginBottom: '1rem' }}>{error}</p>
      <Link to="/new">{t('plan.newGoal')}</Link>
    </div>
  )

  if (status !== 'ready') return (
    <div className="generating">
      <div className="spinner" />
      <p>{t('plan.generating')}</p>
      <p className="hint">{t('plan.generatingHint')}</p>
    </div>
  )

  const redo = redoCounts(plan.weeks)

  return (
    <div className="plan-page">
      <h1>{t('plan.title')}</h1>

      <p className="plan-summary">{plan.summary}</p>

      <div className="plan-meta">
        <span className="badge">{t('plan.weeks', { count: plan.totalWeeks })}</span>
        {Object.entries(plan.phaseBreakdown).map(([phase, weeks]) => (
          <span key={phase} className={`badge ${PHASE_CLASS[phase] || ''}`}>
            {t('plan.phaseWeeks', { phase: phaseLabel(phase), count: weeks })}
          </span>
        ))}
      </div>

      {plan.vdot != null && (
        <p className="plan-vdot">
          <strong>{t('plan.vdotCurrent', { vdot: plan.vdot.toFixed(1) })}</strong>
          {plan.targetVdot != null && plan.targetTime && (
            <span>{t('plan.vdotTarget', { time: plan.targetTime, vdot: plan.targetVdot.toFixed(1) })}</span>
          )}
        </p>
      )}

      <RebaseNotice rebase={plan.rebase} onDismiss={async () => {
        if (await dismissRebaseNotice(plan.planId)) setPlan({ ...plan, rebase: null })
      }} />

      <UpdateFitness goalId={goalId} onSaved={() => { lastPending.current = null; return poll() }} />
      {(redo.pending > 0 || redo.failed > 0) && (
        <p className="hint" role="status">{t(redo.pending ? 'plan.fitness.redoing' : 'plan.fitness.redoFailed')}</p>
      )}

      <ZoneHint plan={plan} />

      {plan.weeks.map(week => {
        const detailed = weekState(week) === 'detailed'
        const kindKey = kindLabelKey(week.kind)
        return (
        <details key={week.weekNumber} open={detailed && week.weekNumber <= 2}
                 className={detailed ? '' : 'week-skeleton'}>
          <summary>
            {t('plan.week', { week: week.weekNumber })}
            <span className={`phase-tag ${PHASE_CLASS[week.phase] || ''}`}>
              {phaseLabel(week.phase)}
            </span>
            {kindKey && <span className="badge">{t(kindKey)}</span>}
            {week.weeklyVolumeKm != null && (
              <span className="week-volume">
                {plannedKmDiffers(week) != null
                  ? t('plan.volumePlanned', { km: week.weeklyVolumeKm, planned: plannedKmDiffers(week) })
                  : week.raceKm != null
                    ? t('plan.volumeRace', { km: week.weeklyVolumeKm, race: week.raceKm })
                    : t('plan.volume', { km: week.weeklyVolumeKm })}
              </span>
            )}
          </summary>
          {!detailed ? <SkeletonWeek week={week} onRetry={async () => {
            const updated = await retryWeekDetail(plan.planId, week.weekNumber)
            if (updated) setPlan(updated)
          }} /> : (
          <>
          {plannedKmDiffers(week) != null && (
            <p className="plan-gap">
              {t('plan.volumeGap', { km: week.weeklyVolumeKm, planned: plannedKmDiffers(week), gap: Math.round(Math.abs(week.weeklyVolumeKm - plannedKmDiffers(week)) * 10) / 10 })}
            </p>
          )}
          <table className="plan-table">
            <thead>
              <tr>
                <th>{t('table.day')}</th>
                <th>{t('table.type')}</th>
                <th className="plan-km">{t('table.distance')}</th>
                <th>{t('table.zone')}</th>
                <th>{t('table.hrZone')}</th>
                <th>{t('table.pace')}</th>
                <th>{t('table.notes')}</th>
              </tr>
            </thead>
            <tbody>
              {week.workouts.map((w, i) => {
                const [hrZone, hrBpm] = (targetZoneText(w.targetZone) ?? '').split(' · ')
                return (
                <tr key={i} className={`plan-row plan-row--${w.type}`}>
                  <td className="plan-day">{dayLabel(w.day)}</td>
                  <td className="plan-type"><span className="plan-type__name">{typeLabel(w.type)}</span><WorkoutDetail workout={w} /></td>
                  <td className="plan-km">{w.distanceKm}<small> km</small></td>
                  <td className="plan-zone">{w.paceZone}</td>
                  <td className="plan-hr">{hrZone ? <><strong>{hrZone}</strong>{hrBpm && <small>{hrBpm}</small>}</> : '—'}</td>
                  <td className="plan-pace"><TargetPaces workout={w} /></td>
                  <td className="plan-notes">{w.notes}</td>
                </tr>
                )
              })}
            </tbody>
          </table>
          </>
          )}
        </details>
        )
      })}

      <p style={{ marginTop: '1.5rem' }}>
        <Link to="/history">{t('plan.backToHistory')}</Link>
      </p>
    </div>
  )
}
