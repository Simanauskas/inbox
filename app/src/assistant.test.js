import { test } from 'node:test'
import assert from 'node:assert/strict'
import { vadStep, VAD, sendAnyway } from './assistant.js'

// one sound level per 50 ms frame; how the turn ended ('end' / 'nothing') and when
function run(levels) {
  let s = {}
  for (let i = 0; i < levels.length; i++) {
    s = vadStep(s, levels[i], 1000 + i * 50)
    if (s.event && s.event !== 'start') return { event: s.event, ms: i * 50 }
  }
  return { event: null }
}
const rep = (v, ms) => Array(Math.round(ms / 50)).fill(v)

test('the turn ends after he speaks and goes quiet', () => {
  const r = run([...rep(0.003, 300), ...rep(0.08, 1500), ...rep(0.004, 2000)])
  assert.equal(r.event, 'end')
  assert.ok(r.ms >= 1800 + VAD.END_MS - 100 && r.ms <= 1800 + VAD.END_MS + 150, `ended at ${r.ms}`)
})

test('a short pause mid-sentence does not end it', () => {
  const r = run([...rep(0.003, 300), ...rep(0.08, 800), ...rep(0.004, 600), ...rep(0.08, 800), ...rep(0.004, 2000)])
  assert.equal(r.event, 'end')
  assert.ok(r.ms > 2500, `ended at ${r.ms}`)
})

test('it gives up when nothing is said', () => {
  assert.equal(run(rep(0.003, VAD.NO_SPEECH_MS + 500)).event, 'nothing')
})

test('in a noisy room, noise alone is not speech', () => {
  assert.equal(run([...rep(0.03, 300), ...rep(0.035, 3000)]).event, null)
})

test('talking straight away still counts as speech (his voice is not taken for noise)', () => {
  const r = run([...rep(0.08, 300), ...rep(0.01, 100), ...rep(0.09, 1500), ...rep(0.004, 2000)])
  assert.equal(r.event, 'end')
})

test('talking straight away without any gap still ends after he stops', () => {
  const r = run([...rep(0.07, 2500), ...rep(0.004, 2000)])
  assert.equal(r.event, 'end')
})

test('a dead level meter (all zeros) is sent anyway; a quiet room is not', () => {
  let s = {}
  for (let i = 0; i < 200; i++) s = vadStep(s, 0, 1000 + i * 50)
  assert.equal(s.event, 'nothing')
  assert.equal(sendAnyway(s.peak), true)
  s = {}
  for (let i = 0; i < 200; i++) s = vadStep(s, 0.003, 1000 + i * 50)
  assert.equal(sendAnyway(s.peak), false)
})
