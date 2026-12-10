import { t } from '../i18n/index.js'
import { segmentsText, stridesText } from '../lib/segments.js'

// What a Planned workout is made of: its intensity segments and, when it has them, the fixed strides.
export default function WorkoutDetail({ workout }) {
  const segments = segmentsText(workout.segments)
  if (!segments && !workout.strides) return null
  return (
    <div className="workout-detail" style={{ color: '#6c757d', fontSize: '.8rem' }}>
      {segments && <div>{segments}</div>}
      {workout.strides && <div>{stridesText(t)}</div>}
    </div>
  )
}
