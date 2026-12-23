// Strides are fixed in the backend (app/segments.py): a workout only says `strides: true`.
// `npm run check:strides` keeps these numbers in step.
export const STRIDES = { reps: 6, seconds: 20, recoverySeconds: 50 }

// "E 2 km + T 6 km + nghỉ 60 giây + E 2 km"; empty when a workout has no segments (older Plans).
// A timed rest (`rest_s`, #111) has no km; the API may send the other fields as null.
const REST_MODES = { jog: 'chạy nhẹ', walk: 'đi bộ', stand: 'đứng nghỉ' }

export function segmentsText(segments) {
  return (segments || [])
    .map(s => (s.rest_s != null
      ? `nghỉ ${REST_MODES[s.mode] ? REST_MODES[s.mode] + ' ' : ''}${s.rest_s} giây`
      : `${s.intensity} ${s.km} km`))
    .join(' + ')
}

// `t` is the i18n translate function (passed in so this file stays plain JS for the node checks).
export function stridesText(t) {
  return t('workout.strides', { reps: STRIDES.reps, seconds: STRIDES.seconds, recovery: STRIDES.recoverySeconds })
}
