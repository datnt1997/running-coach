// An upload the server refused is told apart from one it took, so the page can show it as an error.
import assert from 'node:assert/strict'
import { createServer } from 'vite'

// Through Vite: the dictionaries are collected with import.meta.glob.
const vite = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom', logLevel: 'error' })
const { uploadRunFile } = await vite.ssrLoadModule('/src/lib/runs.js')

const answer = (ok, body) => {
  globalThis.fetch = async () => ({ ok, json: async () => body })
}

answer(true, { duplicate: false, matched: false })
assert.equal((await uploadRunFile('file')).ok, true)

answer(false, { detail: 'not_a_run' })
const refused = await uploadRunFile('file')
assert.equal(refused.ok, false)
assert.ok(refused.message)

globalThis.fetch = async () => {
  throw new Error('offline')
}
assert.equal((await uploadRunFile('file')).ok, false)
console.log('upload results ok')
await vite.close()
