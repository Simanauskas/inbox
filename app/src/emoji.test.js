import { test } from 'node:test'
import assert from 'node:assert/strict'
import { matchEmoji } from './emoji.js'

const list = [['😀', 'grinning face'], ['🙈', 'see-no-evil monkey'], ['🐵', 'monkey face'], ['🐒', 'monkey'], ['❤️', 'red heart']]
test('emoji search by name, names starting with the word first', () => {
  assert.deepEqual(matchEmoji(list, ['monkey']), ['🐵', '🐒', '🙈'])
  assert.deepEqual(matchEmoji(list, ['mon', 'face']), ['🐵'])
  assert.deepEqual(matchEmoji(list, ['heart']), ['❤️'])
  assert.deepEqual(matchEmoji(list, ['zebra']), [])
})
