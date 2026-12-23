// The pace to run each intensity of a Planned workout at (T 5:04/km), from the Goal's current VDOT.
// The backend works the paces out (app/api/plans.py); a rest day or an old Plan has none.
export default function TargetPaces({ workout }) {
  if (!workout.targetPaces?.length) return '—'
  return workout.targetPaces.map(p => (
    <div key={p.intensity} className="target-pace"><strong>{p.intensity}</strong> {p.pace}</div>
  ))
}
