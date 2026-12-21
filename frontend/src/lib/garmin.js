// The pull of the key owner's runs from Garmin. It starts once when the app is opened and nothing
// waits for it: pages render first and read the result when it arrives.
let pull = null

async function run() {
  let answer
  let synced = 0
  do {
    const res = await fetch('/garmin/sync', { method: 'POST' })
    if (!res.ok) throw new Error()
    answer = await res.json()
    synced += answer.synced
  } while (answer.remaining > 0) // the server counts only what another call would try now
  return { ...answer, synced }
}

// Resolves to { available, error, syncedAt, synced }, or null when the app could not ask.
export const syncGarmin = () => (pull ??= run().catch(() => null))

export const forgetGarminSync = () => {
  pull = null
}
