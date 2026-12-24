// The target pace of each intensity a run uses ("E 5:48-6:31/km", "T 5:00/km"), from the Goal's VDOT (computed by the app).
export default function PaceTargets({ workout }) {
  const targets = workout.paceTargets || []
  if (targets.length === 0) return '—'
  return targets.map(({ intensity, pace }) => (
    <div key={intensity} className="pace-target"><span className="pace-target__intensity">{intensity}</span> <strong>{pace}</strong></div>
  ))
}
