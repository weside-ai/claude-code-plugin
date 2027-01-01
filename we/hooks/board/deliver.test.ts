import { expect, mock, test } from 'claude-code/testing'
import type { TestBody } from 'claude-code/testing'

import { answerLines, askerName, askerText, askedQuestion, brokenDelivery, BUSY_MAX_MS, deliveryLine, isFinal, keyOf, lateAsker, ledgerState, markerRows, noticeMatches, rebuildWaits, transcriptVerdict, versionAtLeast, writerNote } from './deliver'
import type { Awaiting } from './deliver'
import { firstSeen, markOf, nextStep } from './lease'

type T$ = Parameters<TestBody>[0]
type TOn = Parameters<TestBody>[1]

const DIR = '/home/me/.claude/we-state'
const BOARD_PATH = `${DIR}/board.json`
const T0 = Date.parse('2026-11-03T16:00:00Z')
// The deliverer ran before: its start row is an hour old.
const EPOCH = `${JSON.stringify({ epoch: '2026-11-03T15:00:00.000Z' })}\n`

const boardOf = (extra: Record<string, unknown> = {}) =>
  JSON.stringify({
    updated: '2026-11-03T15:00:00Z',
    updated_by: 'coord',
    owner_queue: [
      // no ask or recommendation: the texts below stay one line; 'the answer quotes …' adds them
      { id: 'Q1', session: 'asker', key: 'PROJ-40', since: '2026-11-03' },
      { id: 'Q2', session: 'other', key: 'PROJ-41', since: '2026-11-03' },
    ],
    sessions: [{ name: 'coord', role: 'master' }],
    ...extra,
  })

const RUN = (stdout: string, exitCode = 0, stderr = '') => ({
  value: { exitCode, stdout, stderr, isStdoutTruncated: false, isStderrTruncated: false },
})

type Opts = {
  self: { sessionId: string; name: string }
  // The mock clock's time, for the mark.
  now: () => number
  live?: { name: string; sessionId: string; pid: number | null; status: string; crew?: string }[]
  board?: string
  answers?: string
  ledger?: string
  version?: string
  // What $.session.send answers per recipient; absent means delivered.
  // What lies in board-questions.jsonl, and whether a read of it fails.
  questions?: string
  logFails?: () => boolean | 'rejects'
  send?: (to: string, text: string) => { isDelivered: true } | { isDelivered: false; reason: string } | Error
  // Whether a submitted prompt is stored as a row (the engine's append); false is the Q189 case.
  stores?: (text: string, n: number) => boolean
  // Whether deliveries.py fails its next append.
  ledgerFails?: () => boolean
  // The session's crew: its resolved board (board.py path), crew.py path and crew.py show.
  crew?: { board: string; show: Record<string, unknown> }
  // A crew whose board.py path fails: crew.py path and show answer, board.py path exits 1.
  show?: Record<string, unknown>
  // What crew.py deliverer prints; '' exits 1 (no role on this machine). Default: the coordinator of `show`.
  deliverer?: string
}

// The default crew.py deliverer of a crew without humans: the coordinator's name, else exit 1.
const delivererOf = (show: Record<string, unknown>) => {
  const crew = show as { roles?: Record<string, string>; members?: Record<string, { name?: string }> }
  const name = crew.roles?.coordinator ? crew.members?.[crew.roles.coordinator]?.name : undefined
  return name ? RUN(`${name}\n`) : RUN('', 1, 'no deliverer')
}

// A fake home: the board, its answers file and the delivery ledger, with answer.py and deliveries.py
// appending as the scripts do, and a session that stores a submitted prompt as a user row.
function home($: T$, on: TOn, o: Opts) {
  const boardPath = o.crew?.board ?? BOARD_PATH
  const ANSWERS = boardPath.replace(/\.json$/, '-answers.jsonl')
  const LEDGER = boardPath.replace(/\.json$/, '-deliveries.jsonl')
  const MARK = boardPath.replace(/\.json$/, '-deliverer.json')
  const files = new Map<string, string>([[boardPath, o.board ?? boardOf()]])
  if (o.answers !== undefined) files.set(ANSWERS, o.answers)
  if (o.ledger !== undefined) files.set(LEDGER, o.ledger)
  const QUESTIONS = boardPath.replace(/\.json$/, '-questions.jsonl')
  if (o.questions !== undefined) files.set(QUESTIONS, o.questions)
  const mtimes = new Map<string, number>()
  const touch = (path: string) => mtimes.set(path, (mtimes.get(path) ?? 1) + 1)
  const submitted: string[] = []
  const sent: { to: string; text: string }[] = []
  const toasts: string[] = []
  const logs: string[] = []
  let row = 0
  // The transcript $.session.messages lists: every stored row, and what `aside` stores past our append hook.
  const transcript: { role: string; text: string; toolUses: never[] }[] = []
  on('session.messages', () => ({ value: transcript }))
  on('env.get', () => ({ value: '/home/me' }))
  on('fs.exists', (_$, e) => ({ value: files.has(String((e as { path?: unknown }).path)) }))
  on('fs.stat', (_$, e) => ({ value: { kind: 'file', size: 1, mtimeMs: mtimes.get(String((e as { path?: unknown }).path)) ?? 1, isLink: false } }))
  on('fs.read', (_$, e) => {
    const path = String((e as { path?: unknown }).path)
    if (!files.has(path)) throw new Error(`ENOENT ${path}`)
    return { value: files.get(path)! }
  })
  on('session.id', () => ({ value: o.self.sessionId }))
  on('session.version', () => ({ value: { version: o.version ?? '2.1.317', base: o.version ?? '2.1.317' } }))
  on('process.run', (_$, e) => {
    if (e.argv[0] === 'grep') {
      const ids = e.argv.filter((_a, i) => e.argv[i - 1] === '-e')
      expect(e.argv.at(-1)).toBe(QUESTIONS)
      const fails = o.logFails?.()
      if (fails === 'rejects') throw new Error('timed out')
      if (fails) return RUN('', 2, 'grep: unreadable')
      const hits = (files.get(QUESTIONS) ?? '').split('\n').filter(l => ids.some(id => l.includes(id)))
      return RUN(hits.map(l => `${l}\n`).join(''), hits.length ? 0 : 1)
    }
    const script = String(e.argv[2] ?? '')
    if (script.endsWith('/scripts/board.py')) return o.crew ? RUN(`${o.crew.board}\n`) : RUN('', 1)
    if (script.endsWith('/scripts/crew.py')) {
      const show = o.crew?.show ?? o.show
      if (!show) return RUN('', 1, 'no crew')
      // crew.py path: the crew file in force (the pane resolves its board and live column from it)
      if (e.argv[3] === 'path') return RUN(`${String(show.path ?? '/work/acme/.weside/crew.json')}\n`)
      // crew.py deliverer: the session that delivers on this machine (crew.py owns the rule; test_crew.py)
      if (e.argv[3] === 'deliverer') return o.deliverer !== undefined ? RUN(o.deliverer ? `${o.deliverer}\n` : '', o.deliverer ? 0 : 1) : delivererOf(show)
      return RUN(JSON.stringify(show))
    }
    if (script.endsWith('/answer.py')) {
      const [path, id, answer, ts, session] = e.argv.slice(3)
      files.set(path!, `${files.get(path!) ?? ''}${JSON.stringify({ id, answer, ts, session: session ?? null })}\n`)
      touch(path!)
      return RUN('')
    }
    if (script.endsWith('/deliveries.py') && e.argv[3] === 'mark') {
      // deliveries.py `mark` (test_deliveries.py holds the real one to this): take unless another holds it
      const [verb, path, holder] = e.argv.slice(4)
      expect(path).toBe(boardPath)
      const now = o.now()
      const was = JSON.parse(files.get(MARK) ?? 'null') as { holder: string | null; since: string; expires: string } | null
      const isMine = was?.holder === holder
      if (verb === 'take' && was?.holder && !isMine && Date.parse(was.expires) > now) return RUN('', 3)
      if (verb === 'drop' && !isMine) return RUN('', 3)
      const at = new Date(now).toISOString()
      const next = verb === 'drop' ? { holder: null, since: at, expires: at } : { holder, since: isMine ? was!.since : at, expires: new Date(now + 60_000).toISOString() }
      files.set(MARK, JSON.stringify(next))
      return RUN('')
    }
    if (script.endsWith('/deliveries.py')) {
      if (o.ledgerFails?.()) return RUN('', 1, 'deliveries.py: disk full')
      const [verb, path, ...rows] = e.argv.slice(3)
      expect(verb).toBe('append')
      // the real deliveries.py refuses a role it does not know: keep the fake as strict
      for (const r of rows) {
        const role = (JSON.parse(r) as { role?: string }).role
        if (role !== undefined && !['coordinator', 'asker', 'owner', 'starter', 'route', 'asker_late'].includes(role)) {
          return RUN('', 1, `deliveries.py: role must be one of coordinator, asker, owner, starter, route, asker_late`)
        }
      }
      files.set(path!, `${files.get(path!) ?? ''}${rows.map(r => `${r}\n`).join('')}`)
      touch(path!)
      return RUN('')
    }
    return RUN(JSON.stringify({ sessions: o.live ?? [{ name: o.self.name, sessionId: o.self.sessionId, pid: 9, status: 'idle' }] }))
  })
  on('prompt.submit', async (_$, e) => {
    const text = String((e as { text?: unknown }).text)
    submitted.push(text)
    if (o.stores?.(text, submitted.filter(t => t === text).length) ?? true) {
      row += 1
      transcript.push({ role: 'user', text, toolUses: [] })
      await $.session.append({
        message: { type: 'user', role: 'user', content: [{ type: 'text', text }] },
        door: 'prompt',
        origin: { kind: 'plugin', name: 'we', asUser: true },
        uuid: `row-${row}`,
      } as never)
    }
    return { text }
  })
  on('session.send', (_$, e) => {
    const { to, text } = e as { to: string; text: string }
    sent.push({ to, text })
    const r = o.send?.(to, text) ?? { isDelivered: true as const }
    if (r instanceof Error) throw r
    return r
  })
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('ui.toast', (_$, e) => {
    toasts.push(String((e as { text?: unknown }).text))
    return { value: undefined }
  })
  on('ui.log', (_$, e) => {
    logs.push(String((e as { text?: unknown }).text))
    return { value: undefined }
  })
  on('command.register', () => ({ value: { command: 'board' } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('turn.start', (_, e) => ({ turnId: e.turnId }))
  on('session.receive', (_, e) => ({ text: e.text }))
  on('turn.complete', (_, e) => ({ text: e.answer }))
  const ledger = () =>
    (files.get(LEDGER) ?? '')
      .split('\n')
      .filter(Boolean)
      .map(l => JSON.parse(l) as Record<string, unknown>)
  // A line another session's pane (or board.py) appended.
  const click = async (line: Record<string, unknown>) => {
    files.set(ANSWERS, `${files.get(ANSWERS) ?? ''}${JSON.stringify(line)}\n`)
    touch(ANSWERS)
  }
  // The engine storing a prompt that was queued earlier, as its turn begins.
  const store = async (...texts: string[]) => {
    row += 1
    transcript.push({ role: 'user', text: texts.join('\n'), toolUses: [] })
    await $.session.append({
      message: { type: 'user', role: 'user', content: texts.map(text => ({ type: 'text', text })) },
      door: 'prompt',
      origin: { kind: 'plugin', name: 'we', asUser: true },
      uuid: `row-${row}`,
    } as never)
  }
  // A row the engine stores while our session.append hook is skipped (another plugin's hook ran first).
  const aside = (role: string, text: string) => transcript.push({ role, text, toolUses: [] })
  const rows = (id: string, role?: string) => ledger().filter(r => r.id === id && (!role || r.role === role))
  return { files, submitted, sent, toasts, logs, ledger, rows, click, touch, store, aside, answersPath: ANSWERS, markPath: MARK }
}

const turn = async ($: T$, id: string) => {
  await $.turn.start({ text: '', turnId: id } as never)
  await $.turn.complete({ reason: 'answer', answer: '', durationMs: 1, isAborted: false, turnId: id } as never)
}

const pane = ($: T$) =>
  $.ui.mount({ plugin: 'we', surface: 'terminal', component: 'Pane', requestId: 'we-board', props: { bodyColumns: 80 } as never })

// Q189: the press queued the coordinator's prompt and no user row followed. The deliverer must notice
// once the session sits idle 30 s after the next turn and submit it once more.
test('a coordinator prompt that is never stored is submitted once more after 30 s idle (Q189)', async ($, on) => {
  const clock = mock.clock(on, { now: T0 })
  mock.store(on)
  const h = home($, on, { now: clock.now, self: { sessionId: 's-coord', name: 'coord' }, ledger: EPOCH, stores: (_text, n) => n > 1 })

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await $.command.run({ command: 'board', args: '', origin: { kind: 'composer' } } as never)
  await clock.settle()
  const ui = await pane($)
  await ui.press({ key: 'deny-Q1' })
  await clock.advance(3_000)
  await turn($, 't1')
  await clock.advance(3_000)
  expect(h.submitted).toHaveLength(1) // a turn's end alone is no miss
  await clock.advance(30_000)
  expect(h.submitted).toEqual(['Q1: proposal denied (answered from the board pane in coord)', 'Q1: proposal denied (answered from the board pane in coord)'])
  await ui.unmount()
})

const iso = (ms: number) => new Date(ms).toISOString()
const NOTICE_TEXT =
  '[Cross-session delivery notice] Your message to asker ("Q1: proposal accepted") was held by that session: NOT delivered: its Claude has not seen it. Do not report it as delivered, do not wait for a reply, and do not resend while held. The usual cause is that the two sessions run in different permission modes: a terminal session then asks its user to approve, but a Claude Desktop or non-interactive session cannot ask, so there the hold expires undelivered unless the modes come to match. A session can also be set to hold every message. Another notice follows on release, denial or expiry. Tell your user what is held and why, or choose another approach.'

// The coordinator's session, started on the floor build with a running ledger.
async function coordinator($: T$, on: TOn, o: Partial<Opts> = {}) {
  const clock = mock.clock(on, { now: T0 })
  mock.store(on)
  const h = home($, on, { now: clock.now, self: { sessionId: 's-coord', name: 'coord' }, ledger: EPOCH, ...o })
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await clock.settle()
  return { clock, h }
}

const latency = (r: Record<string, unknown>) => Date.parse(String(r.ts)) - Date.parse(String(r.click_ts))

test('a press in another pane reaches the coordinator and the asker within one watch interval', async ($, on) => {
  const { clock, h } = await coordinator($, on)
  await h.click({ id: 'Q1', answer: 'accept', ts: iso(T0 + 1_000), session: 'foxy' })
  await clock.advance(3_000)
  expect(h.submitted).toEqual(['Q1: proposal accepted (answered from the board pane in foxy)'])
  expect(h.sent).toEqual([{ to: 'asker', text: 'Q1: proposal accepted (answered from the board pane in foxy)' }])
  const rows = h.rows('Q1')
  expect(rows.map(r => [r.role, r.to, r.delivered])).toEqual([
    ['asker', 'asker', true],
    ['coordinator', 'coord', true],
  ])
  // click → delivered on the mocked clock: 2 s, the rest of the 3 s watch interval.
  expect(rows.map(latency)).toEqual([2_000, 2_000])
  expect(rows.every(r => r.click_ts === r.answer_ts && r.answer_ts === iso(T0 + 1_000))).toBe(true)
  // The next ticks owe nothing more.
  await clock.advance(9_000)
  expect([h.submitted.length, h.sent.length, h.ledger().length]).toEqual([1, 1, 3])
})

test('a busy coordinator: its row counts when the queued prompt is stored, well within 60 s', async ($, on) => {
  const { clock, h } = await coordinator($, on, { stores: () => false })
  await $.turn.start({ text: 'long work', turnId: 'busy' } as never)
  await h.click({ id: 'Q1', answer: 'followup', ts: iso(T0 + 1_000), session: 'foxy' })
  await clock.advance(42_000)
  // The turn that ran before the submit ends: no resubmit, the prompt is still queued.
  await $.turn.complete({ reason: 'answer', answer: '', durationMs: 43_000, isAborted: false, turnId: 'busy' } as never)
  await clock.advance(1_000)
  expect(h.submitted).toEqual(["Q1: follow-up. Complete the question with what it lacks (options, consequences, recommendation) and offer to talk it over. (answered from the board pane in foxy)"])
  await $.turn.start({ text: '', turnId: 'queued' } as never)
  await h.store("Q1: follow-up. Complete the question with what it lacks (options, consequences, recommendation) and offer to talk it over. (answered from the board pane in foxy)")
  await clock.settle()
  const row = h.rows('Q1', 'coordinator')[0]!
  expect(row.delivered).toBe(true)
  expect(latency(row)).toBe(42_000)
  expect(latency(row)).toBeLessThanOrEqual(60_000)
})

// Q891–Q893 (20.11.): the coordinator ran turns back to back for two minutes, cross-session messages
// overtaking the queued answer; the turn clock counted it lost, the resubmit queued a second copy, and
// each answer was stored twice, its confirming append hook skipped. The transcript decides instead.
test('a queued answer in a busy session is neither resubmitted nor lost when its append hook is skipped (Q891–Q893)', async ($, on) => {
  const { clock, h } = await coordinator($, on, { stores: () => false })
  await h.click({ id: 'Q1', answer: 'accept', ts: iso(T0 + 1_000), session: 'foxy' })
  await clock.advance(3_000)
  const prompt = 'Q1: proposal accepted (answered from the board pane in foxy)'
  expect(h.submitted).toEqual([prompt])
  // Other messages are stored meanwhile; no turn hook reaches the deliverer.
  for (let i = 0; i < 4; i += 1) {
    h.aside('user', `cross-session message ${i}`)
    h.aside('assistant', `reply ${i}`)
    await clock.advance(30_000)
  }
  expect(h.submitted).toEqual([prompt])
  expect(h.rows('Q1', 'coordinator')).toEqual([])
  // The queued answer is stored; our append hook does not see it.
  h.aside('user', prompt)
  await clock.advance(33_000)
  expect(h.submitted).toEqual([prompt])
  expect(h.rows('Q1', 'coordinator').map(r => [r.delivered, r.reason])).toEqual([[true, undefined]])
})

test('a prompt a busy session holds past ten minutes takes the resubmit path: a dropped one is retried', async ($, on) => {
  const { clock, h } = await coordinator($, on, { stores: () => false })
  await h.click({ id: 'Q1', answer: 'accept', ts: iso(T0 + 1_000), session: 'foxy' })
  await clock.advance(3_000)
  const prompt = 'Q1: proposal accepted (answered from the board pane in foxy)'
  for (let i = 0; i < 21; i += 1) {
    h.aside('user', `cross-session message ${i}`)
    await clock.advance(30_000)
  }
  expect(h.submitted).toEqual([prompt, prompt])
  expect(h.rows('Q1', 'coordinator').map(r => r.reason)).toEqual(['resubmitted'])
})

// The engine merges two prompts queued behind a busy turn into one user row: each is confirmed once,
// whether the row carries them as one joined text or as one block each.
for (const shape of ['one text', 'two blocks'] as const) {
  test(`two prompts stored as one row (${shape}) are each delivered once, none resubmitted`, async ($, on) => {
    const { clock, h } = await coordinator($, on, { stores: () => false })
    await $.turn.start({ text: 'long work', turnId: 'busy' } as never)
    await h.click({ id: 'Q1', answer: 'accept', ts: iso(T0 + 1_000), session: 'foxy' })
    await h.click({ id: 'Q2', answer: 'followup', ts: iso(T0 + 1_500), session: 'foxy' })
    await clock.advance(3_000)
    const prompts = ['Q1: proposal accepted (answered from the board pane in foxy)', "Q2: follow-up. Complete the question with what it lacks (options, consequences, recommendation) and offer to talk it over. (answered from the board pane in foxy)"]
    expect(h.submitted).toEqual(prompts)
    await $.turn.complete({ reason: 'answer', answer: '', durationMs: 4_000, isAborted: false, turnId: 'busy' } as never)
    await $.turn.start({ text: '', turnId: 'queued' } as never)
    await (shape === 'one text' ? h.store(prompts.join('\n')) : h.store(...prompts))
    await clock.settle()
    await $.turn.complete({ reason: 'answer', answer: '', durationMs: 1, isAborted: false, turnId: 'queued' } as never)
    await clock.advance(9_000)
    expect(h.submitted).toEqual(prompts)
    expect(['Q1', 'Q2'].map(id => h.rows(id, 'coordinator').map(r => r.delivered))).toEqual([[true], [true]])
  })
}

for (const [name, reason] of [
  ['no such name', "No agent named 'asker' is reachable.\nUse ListAgents to see everyone you can message."],
  ['several sessions with the name', "2 agents are named 'asker'. Re-send with the ref of the one you mean:\n  asker [a2ebf0]\n  asker [efd533]"],
  ['a stopped session', "No agent named 'asker' is reachable."],
] as const) {
  test(`an asker refused (${name}) gets a refusal row; the coordinator gets one routing line`, async ($, on) => {
    const { clock, h } = await coordinator($, on, { send: () => ({ isDelivered: false, reason }) })
    await h.click({ id: 'Q1', answer: 'accept', ts: iso(T0 + 1_000), session: 'foxy' })
    await clock.advance(3_000)
    expect(h.rows('Q1', 'asker')).toEqual([expect.objectContaining({ to: 'asker', delivered: false, reason })])
    const flat = reason.replace(/\s+/g, ' ').trim()
    expect(h.submitted).toEqual(['Q1: proposal accepted (answered from the board pane in foxy)', `Q1: the owner's answer (accept) did not reach asker (${flat}); wake that session or route the answer`])
    expect(h.rows('Q1', 'route')).toEqual([expect.objectContaining({ to: 'coord', delivered: true })])
    await clock.advance(9_000)
    expect([h.sent.length, h.submitted.length]).toEqual([1, 2])
  })
}

test('two sessions of the asker name: the answer goes to the session that asked, by its id', async ($, on) => {
  const reason = "2 agents are named 'asker'. Re-send with the ref of the one you mean:"
  const board = boardOf({ owner_queue: [{ id: 'Q1', session: 'asker', asker_id: 'sid-7', key: 'PROJ-40', since: '2026-11-03' }] })
  const { clock, h } = await coordinator($, on, { board, send: to => (to === 'asker' ? { isDelivered: false, reason } : { isDelivered: true }) })
  await h.click({ id: 'Q1', answer: 'accept', ts: iso(T0 + 1_000), session: 'foxy' })
  await clock.advance(3_000)
  expect(h.sent.map(s => s.to)).toEqual(['asker', expect.stringContaining('sid-7')])
  expect(h.rows('Q1', 'asker')).toEqual([expect.objectContaining({ to: 'asker', delivered: true })])
  expect(h.rows('Q1', 'route')).toEqual([])
})

test('an answer its asker has not taken 24 h after it is routed to the coordinator', async ($, on) => {
  // Red arm: the deliverer was off past a day; board.py prune waits for the asker or the route row, so the
  // route row is what lets an answered question leave the board, never a silent drop.
  const old = `${JSON.stringify({ epoch: '2026-11-01T00:00:00.000Z' })}\n`
  const { clock, h } = await coordinator($, on, { ledger: old })
  await h.click({ id: 'Q1', answer: 'accept', ts: iso(T0 - 25 * 3600_000), session: 'foxy' })
  await clock.advance(3_000)
  expect(h.rows('Q1', 'route')).toEqual([expect.objectContaining({ to: 'coord', delivered: true })])
  expect(h.submitted).toContain("Q1: the owner's answer (accept) did not reach asker (not reached within 24 h); wake that session or route the answer")
})

test('a fresh answer delivered to its asker routes nothing', async ($, on) => {
  const { clock, h } = await coordinator($, on)
  await h.click({ id: 'Q1', answer: 'accept', ts: iso(T0 + 1_000), session: 'foxy' })
  await clock.advance(3_000)
  expect(h.rows('Q1', 'route')).toHaveLength(0)
})

test('a send that rejects is written as not delivered with its message', async ($, on) => {
  // A test hook that throws is skipped and the kit then rejects the call: the rejection's message is the reason.
  const { clock, h } = await coordinator($, on, { send: () => new Error('socket closed') })
  await h.click({ id: 'Q1', answer: 'deny', ts: iso(T0 + 1_000), session: 'foxy' })
  await clock.advance(3_000)
  expect(h.rows('Q1', 'asker')).toEqual([expect.objectContaining({ delivered: false, reason: 'no implementation for session.send' })])
  expect(h.rows('Q1', 'route')).toHaveLength(1)
})

test('a held notice for a delivered asker message turns its row held and routes it', async ($, on) => {
  const { clock, h } = await coordinator($, on)
  await h.click({ id: 'Q1', answer: 'accept', ts: iso(T0 + 1_000), session: 'foxy' })
  await clock.advance(3_000)
  await $.session.receive({ origin: { kind: 'unclassified' }, text: NOTICE_TEXT } as never)
  await clock.settle()
  const asker = h.rows('Q1', 'asker')
  expect(asker.map(r => [r.delivered, r.reason ?? null])).toEqual([
    [true, null],
    [false, 'held'],
  ])
  expect(h.submitted[1]).toBe("Q1: the owner's answer (accept) did not reach asker (held); wake that session or route the answer")
  // A notice naming nobody we sent to changes nothing.
  await $.session.receive({ origin: { kind: 'unclassified' }, text: NOTICE_TEXT.replace('asker', 'stranger').replace('Q1', 'Q9') } as never)
  await clock.settle()
  expect(h.rows('Q1', 'asker')).toHaveLength(2)
})

test('Q189 to the end: no row after the resubmit either is a refusal row and a toast', async ($, on) => {
  const { clock, h } = await coordinator($, on, { stores: () => false })
  await h.click({ id: 'Q1', answer: 'followup', ts: iso(T0 + 1_000), session: 'foxy' })
  await clock.advance(3_000)
  await turn($, 't1')
  await clock.advance(30_000)
  expect(h.rows('Q1', 'coordinator').map(r => r.reason)).toEqual(['resubmitted'])
  await turn($, 't2')
  await clock.advance(30_000)
  expect(h.submitted).toEqual(['Q1: follow-up. Complete the question with what it lacks (options, consequences, recommendation) and offer to talk it over. (answered from the board pane in foxy)', 'Q1: follow-up. Complete the question with what it lacks (options, consequences, recommendation) and offer to talk it over. (answered from the board pane in foxy)'])
  expect(h.rows('Q1', 'coordinator').map(r => [r.delivered, r.reason])).toEqual([
    [false, 'resubmitted'],
    [false, 'not stored after a resubmit'],
  ])
  expect(h.toasts).toEqual(['board: Q1 did not reach this session (not stored after a resubmit)'])
  await clock.advance(9_000)
  expect(h.submitted).toHaveLength(2)
})

test('an idle coordinator whose prompt never started a turn resubmits after 30 s', async ($, on) => {
  const { clock, h } = await coordinator($, on, { stores: (_t, n) => n > 1 })
  await h.click({ id: 'Q1', answer: 'accept', ts: iso(T0 + 1_000), session: 'foxy' })
  await clock.advance(3_000)
  await clock.advance(30_000)
  expect(h.submitted).toHaveLength(2)
  expect(h.rows('Q1', 'coordinator').map(r => [r.delivered, r.reason ?? null])).toEqual([
    [false, 'resubmitted'],
    [true, null],
  ])
  expect(latency(h.rows('Q1', 'coordinator')[1]!)).toBeLessThanOrEqual(60_000)
})

// Measured: a turn ran after the submit (a notification, a message) and ended
// without the row; the resubmit went out a second before the queued original was stored, and the
// answer arrived twice. Red arm: with a turn's end counted as a miss, `submitted` has two entries.
test('a turn that ends while the prompt waits queued resubmits nothing; the answer arrives once', async ($, on) => {
  const { clock, h } = await coordinator($, on, { stores: () => false })
  await h.click({ id: 'Q1', answer: 'accept', ts: iso(T0 + 1_000), session: 'foxy' })
  await clock.advance(3_000)
  await turn($, 'notification')
  await clock.advance(1_000)
  await $.turn.start({ text: '', turnId: 'queued' } as never)
  await h.store('Q1: proposal accepted (answered from the board pane in foxy)')
  await clock.settle()
  await $.turn.complete({ reason: 'answer', answer: '', durationMs: 1, isAborted: false, turnId: 'queued' } as never)
  await clock.advance(60_000)
  expect(h.submitted).toEqual(['Q1: proposal accepted (answered from the board pane in foxy)'])
  expect(h.rows('Q1', 'coordinator').map(r => [r.delivered, r.reason ?? null])).toEqual([[true, null]])
})

test('a question the coordinator asked itself reaches it once, by prompt, not also by message', async ($, on) => {
  const board = boardOf({ owner_queue: [{ id: 'Q3', session: 'coord', key: 'PROJ-42', since: '2026-11-03' }] })
  const { clock, h } = await coordinator($, on, { board })
  await h.click({ id: 'Q3', answer: 'accept', ts: iso(T0 + 1_000), session: 'foxy' })
  await clock.advance(12_000)
  expect(h.submitted).toEqual(['Q3: proposal accepted (answered from the board pane in foxy)'])
  expect(h.sent).toEqual([])
  expect(h.rows('Q3').map(r => r.role)).toEqual(['coordinator'])
})

test('a ledger present at start: a delivered line is not sent again, a marker line is', async ($, on) => {
  const done = { id: 'Q1', answer_ts: iso(T0 - 600_000), click_ts: iso(T0 - 600_000), ts: iso(T0 - 597_000), delivered: true }
  const marker = {
    id: 'Q2', answer_ts: iso(T0 - 300_000), click_ts: iso(T0 - 300_000), ts: iso(T0 - 240_000), to: 'coord', role: 'coordinator',
    delivered: false, reason: 'coordinator not running',
  }
  const answers = [
    { id: 'Q1', answer: 'accept', ts: iso(T0 - 600_000), session: 'foxy' },
    { id: 'Q2', answer: 'deny', ts: iso(T0 - 300_000), session: 'foxy' },
  ].map(l => `${JSON.stringify(l)}\n`).join('')
  const ledger = EPOCH + [
    { ...done, to: 'coord', role: 'coordinator' },
    { ...done, to: 'asker', role: 'asker' },
    marker,
  ].map(r => `${JSON.stringify(r)}\n`).join('')
  const { clock, h } = await coordinator($, on, { answers, ledger })
  await clock.advance(3_000)
  expect(h.submitted).toEqual(['Q2: proposal denied (answered from the board pane in foxy)'])
  expect(h.sent).toEqual([{ to: 'other', text: 'Q2: proposal denied (answered from the board pane in foxy)' }])
  // The deliverer's newer row supersedes the marker.
  const q2 = h.rows('Q2', 'coordinator')
  expect(q2.map(r => r.delivered)).toEqual([false, true])
})

test('a first start writes the epoch and sends nothing older, legacy lines included', async ($, on) => {
  const answers = [
    { id: 'Q1', answer: 'accept', ts: iso(T0 - 60_000), session: 'foxy' },
    { id: 'Q1', answer: 'decided', ts: '2026-11-02T10:00:00Z', session: 'coord', via: 'chat in coord' },
    { id: 'Q2', answer: 'entfällt', ts: '2026-11-02T10:00:00Z' },
  ].map(l => `${JSON.stringify(l)}\n`).join('') + '{"id":"Q3",\n'
  const { clock, h } = await coordinator($, on, { answers, ledger: undefined })
  await clock.advance(9_000)
  expect(h.ledger()).toEqual([{ epoch: iso(T0) }])
  expect([h.submitted, h.sent, h.logs]).toEqual([[], [], []])
  // A line after the epoch goes out; a later line with a free kind does not.
  await h.click({ id: 'Q2', answer: 'skipped', ts: iso(T0 + 10_000), session: 'foxy' })
  await h.click({ id: 'Q2', answer: 'followup', ts: iso(T0 + 11_000), session: 'foxy', via: 'chat in somewhere' })
  await clock.advance(3_000)
  expect(h.submitted).toEqual(['Q2: follow-up. Complete the question with what it lacks (options, consequences, recommendation) and offer to talk it over. (answered from the board pane in foxy)'])
})

test('a line the asker wrote itself goes to the coordinator only', async ($, on) => {
  const { clock, h } = await coordinator($, on)
  await h.click({ id: 'Q1', answer: 'followup', ts: iso(T0 + 1_000), session: 'asker' })
  await clock.advance(3_000)
  expect([h.submitted, h.sent]).toEqual([["Q1: follow-up. Complete the question with what it lacks (options, consequences, recommendation) and offer to talk it over. (answered from the board pane in asker)"], []])
  expect(h.rows('Q1').map(r => r.role)).toEqual(['coordinator'])
})

test('Update asks the asker to check its question and the coordinator as before', async ($, on) => {
  const { clock, h } = await coordinator($, on)
  await h.click({ id: 'Q1', answer: 'update', ts: iso(T0 + 1_000), session: 'foxy' })
  await clock.advance(3_000)
  expect(h.sent).toEqual([{ to: 'asker', text: 'check whether Q1 is still current and well worded; re-ask it with a new id or withdraw it (answered from the board pane in foxy)' }])
  expect(h.submitted).toEqual(['Q1: please check whether this question is still current and correctly worded (goal still active? needs an update?) (answered from the board pane in foxy)'])
})

test('a chat answer written back: from the asker\'s chat to the coordinator, from the coordinator\'s chat to the asker', async ($, on) => {
  const { clock, h } = await coordinator($, on)
  await h.click({ id: 'Q1', answer: 'accept', ts: iso(T0 + 1_000), session: 'asker', via: 'chat', quote: 'go ahead' })
  await h.click({ id: 'Q2', answer: 'deny', ts: iso(T0 + 1_500), session: 'coord', via: 'chat' })
  await clock.advance(3_000)
  expect(h.submitted).toEqual(['Q1: proposal accepted (answered in the chat of asker)\nThe owner\'s words: "go ahead"'])
  expect(h.sent).toEqual([{ to: 'other', text: 'Q2: proposal denied (answered in the chat of coord)' }])
  expect(h.rows('Q1').map(r => r.role)).toEqual(['coordinator'])
  expect(h.rows('Q2').map(r => r.role)).toEqual(['asker'])
})

test('the answer quotes its question and the recommendation it accepts or denies, from the board or the line', async ($, on) => {
  const board = boardOf({
    owner_queue: [
      { id: 'Q1', session: 'asker', key: 'PROJ-40', ask: 'Ship it?', since: '2026-11-03', recommendation: 'Ship on Monday' },
      { id: 'Q2', session: 'other', key: 'PROJ-41', since: '2026-11-03' },
    ],
  })
  const { clock, h } = await coordinator($, on, { board })
  await h.click({ id: 'Q1', answer: 'accept', ts: iso(T0 + 1_000), session: 'foxy' })
  await h.click({ id: 'Q2', answer: 'deny', ts: iso(T0 + 1_500), session: 'coord', via: 'chat', ask: 'Which one?', recommendation: 'The first' })
  await clock.advance(3_000)
  expect(h.submitted).toEqual(['Q1: proposal accepted (answered from the board pane in foxy)\nThe question: "Ship it?"\nThe recommendation accepted: "Ship on Monday"'])
  expect(h.sent).toContainEqual({ to: 'other', text: 'Q2: proposal denied (answered in the chat of coord)\nThe question: "Which one?"\nThe recommendation denied: "The first"' })
})

test('an Accept or Deny line on a closed id sends nothing', async ($, on) => {
  const { clock, h } = await coordinator($, on)
  await h.click({ id: 'Q1', answer: 'accept', ts: iso(T0 + 1_000), session: 'foxy' })
  await clock.advance(3_000)
  await h.click({ id: 'Q1', answer: 'deny', ts: iso(T0 + 4_000), session: 'foxy' })
  await h.click({ id: 'Q1', answer: 'accept', ts: iso(T0 + 4_500), session: 'foxy' })
  await clock.advance(6_000)
  expect([h.submitted.length, h.sent.length]).toEqual([1, 1])
})

test('a failed ledger write is logged and the line is carried again on the next tick', async ($, on) => {
  let failures = 1
  const { clock, h } = await coordinator($, on, { send: () => ({ isDelivered: true }), ledgerFails: () => failures-- > 0 })
  await h.click({ id: 'Q1', answer: 'accept', ts: iso(T0 + 1_000), session: 'asker' })
  await clock.advance(3_000)
  // The coordinator's row was the failed write: the line stays owed and goes out again.
  expect(h.logs).toEqual([expect.stringContaining('deliveries.py: disk full')])
  await clock.advance(3_000)
  expect(h.rows('Q1', 'coordinator')).toEqual([expect.objectContaining({ delivered: true })])
})

test('a pane in any other session appends the line and delivers nothing', async ($, on) => {
  const clock = mock.clock(on, { now: T0 })
  mock.store(on)
  const h = home($, on, { now: clock.now, self: { sessionId: 's-foxy', name: 'foxy' }, ledger: EPOCH })
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await $.command.run({ command: 'board', args: '', origin: { kind: 'composer' } } as never)
  await clock.settle()
  const ui = await pane($)
  await ui.press({ key: 'deny-Q1' })
  await clock.advance(9_000)
  expect(h.files.get(h.answersPath)).toContain('"session":"foxy"')
  expect([h.submitted, h.sent, h.ledger()]).toEqual([[], [], [{ epoch: '2026-11-03T15:00:00.000Z' }]])
  await ui.unmount()
})

test('without a running coordinator a pane marks an answer a minute old, once', async ($, on) => {
  const clock = mock.clock(on, { now: T0 })
  mock.store(on)
  const live = [{ name: 'foxy', sessionId: 's-foxy', pid: 3, status: 'idle' }]
  const h = home($, on, { now: clock.now, self: { sessionId: 's-foxy', name: 'foxy' }, ledger: EPOCH, live })
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await $.command.run({ command: 'board', args: '', origin: { kind: 'composer' } } as never)
  await clock.settle()
  await h.click({ id: 'Q1', answer: 'accept', ts: iso(T0 + 1_000), session: 'foxy' })
  await clock.advance(60_000)
  expect(h.ledger()).toHaveLength(1)
  await clock.advance(60_000)
  const marker = { id: 'Q1', answer_ts: iso(T0 + 1_000), to: 'coord', role: 'coordinator', click_ts: iso(T0 + 1_000), ts: iso(T0 + 61_000), delivered: false, reason: 'coordinator not running' }
  expect(h.ledger().slice(1)).toEqual([marker])
  await clock.advance(60_000)
  expect(h.ledger()).toHaveLength(2)
  expect(h.submitted).toEqual([])
})

test('below the floor build: a toast and a log line, no deliverer', async ($, on) => {
  const { clock, h } = await coordinator($, on, { version: '2.1.302' })
  await h.click({ id: 'Q1', answer: 'accept', ts: iso(T0 + 1_000), session: 'foxy' })
  await clock.advance(9_000)
  const line = 'board: delivery needs Claude Code ≥ 2.1.312, this is 2.1.302'
  expect([h.toasts, h.logs]).toEqual([[line], [line]])
  expect([h.submitted, h.sent]).toEqual([[], []])
})

test('a retired Discuss or Info line is carried as Follow-up', () => {
  const text = [
    { id: 'Q7', answer: 'discuss', ts: iso(T0), session: 'foxy' },
    { id: 'Q8', answer: 'info', ts: iso(T0) },
    { id: 'Q9', answer: 'read', ts: iso(T0) },
  ].map(l => `${JSON.stringify(l)}\n`).join('')
  expect(answerLines(text).map(l => [l.id, l.answer])).toEqual([['Q7', 'followup'], ['Q8', 'followup']])
})

test('two panes marking at once write equal rows; readers fold them to one, a later delivery supersedes', () => {
  const lines = answerLines(`${JSON.stringify({ id: 'Q1', answer: 'accept', ts: iso(T0), session: 'foxy' })}\n`)
  const ledger = ledgerState(EPOCH)
  const [a, b] = [markerRows(lines, ledger, 'coord', T0 + 61_000), markerRows(lines, ledger, 'coord', T0 + 75_000)]
  expect(a).toEqual(b)
  const folded = ledgerState(EPOCH + [...a, ...b].map(r => `${JSON.stringify(r)}\n`).join(''))
  expect(Object.keys(folded.rows)).toEqual([keyOf('Q1', iso(T0), 'coordinator')])
  expect(isFinal(Object.values(folded.rows)[0])).toBe(false)
  const done = { ...a[0]!, ts: iso(T0 + 90_000), delivered: true, reason: undefined }
  const after = ledgerState(`${EPOCH}${JSON.stringify(a[0])}\n${JSON.stringify(done)}\n${JSON.stringify(b[0])}\n`)
  expect(Object.values(after.rows)).toEqual([done])
  // A minute is the bound; nothing is marked without an epoch.
  expect(markerRows(lines, ledger, 'coord', T0 + 59_000)).toEqual([])
  expect(markerRows(lines, ledgerState(''), 'coord', T0 + 61_000)).toEqual([])
})

test('a line from the coordinator\'s own chat gets no marker: it owes the coordinator nothing', () => {
  const lines = answerLines(
    [
      { id: 'Q1', answer: 'accept', ts: iso(T0), session: 'coord', via: 'chat' },
      { id: 'Q2', answer: 'accept', ts: iso(T0), session: 'other', via: 'chat' },
      { id: 'Q3', answer: 'deny', ts: iso(T0), session: 'coord' },
    ].map(l => `${JSON.stringify(l)}\n`).join(''),
  )
  expect(markerRows(lines, ledgerState(EPOCH), 'coord', T0 + 61_000).map(r => r.id)).toEqual(['Q2', 'Q3'])
})

test('the asker is found by its session id under its live name, else by the name it asked under', () => {
  const live = [{ name: 'ab-12-renamed', sessionId: 'sid-1' }, { name: 'other', sessionId: 'sid-2' }]
  expect(askerName({ session: 'ab-12', asker_id: 'sid-1' }, live)).toBe('ab-12-renamed')
  expect(askerName({ session: 'ab-12', asker_id: 'sid-9' }, live)).toBe('ab-12')
  expect(askerName({ session: 'ab-12' }, live)).toBe('ab-12')
  expect(askerName(undefined, live)).toBeUndefined()
})

test('a held notice matches the asker row it names, the quoted id first; other notices match nothing', () => {
  const row = (id: string, ts: string) => ({ id, answer_ts: ts, to: 'asker', role: 'asker', click_ts: ts, ts, delivered: true })
  const ledger = ledgerState([row('Q1', iso(T0)), row('Q7', iso(T0 + 5_000))].map(r => `${JSON.stringify(r)}\n`).join(''))
  expect(noticeMatches(NOTICE_TEXT, ledger)?.id).toBe('Q1')
  expect(noticeMatches(NOTICE_TEXT.replace('("Q1: proposal accepted") ', ''), ledger)?.id).toBe('Q7')
  expect(noticeMatches('[Cross-session delivery notice] 2 of your messages to another session were dropped', ledger)).toBeUndefined()
  expect(noticeMatches(NOTICE_TEXT.replace('[Cross-session delivery notice]', ''), ledger)).toBeUndefined()
})

test('versionAtLeast compares releases part by part; a dev build counts by its release', () => {
  expect(['2.1.312', '2.1.317', '2.2.0', '2.1.312-dev.20260920.t101500.sha1a2b3c4'].map(v => versionAtLeast(v, '2.1.312'))).toEqual([true, true, true, true])
  expect(['2.1.302', '2.0.999', 'dev', undefined].map(v => versionAtLeast(v, '2.1.312'))).toEqual([false, false, false, false])
})

test('deliveryLine: delivered to the asker, else to the coordinator; a refusal or a marker stays with the coordinator', () => {
  const ts = iso(T0)
  const r = (role: string, to: string, delivered: boolean, reason?: string, at = T0 + 2_000) =>
    ({ id: 'Q1', answer_ts: ts, to, role, click_ts: ts, ts: iso(at), delivered, ...(reason ? { reason } : {}) })
  const line = (...rows: ReturnType<typeof r>[]) => deliveryLine({ id: 'Q1', ts }, ledgerState(rows.map(x => `${JSON.stringify(x)}\n`).join('')).rows, 'coord')
  expect(line()).toBeUndefined()
  expect(line(r('asker', 'asker', true), r('coordinator', 'coord', true))).toEqual({ text: '→ delivered to asker 16:00 UTC', isDelivered: true })
  expect(line(r('coordinator', 'coord', true))).toEqual({ text: '→ delivered to coord 16:00 UTC', isDelivered: true })
  expect(line(r('asker', 'asker', false, "2 agents are named 'asker'. Re-send with the ref of the one you mean:\n  asker [a2]"))?.text).toBe('not delivered, with coord (name not unique)')
  expect(line(r('asker', 'asker', true), r('asker', 'asker', false, 'held', T0 + 9_000))?.text).toBe('not delivered, with coord (held)')
  // A session stopped a moment ago, as the live walk answered it.
  const stopped = 'Failed to send to asker: HTTP 409 — that Remote Control session may have ended or disconnected. Call ListAgents to see who is reachable now.'
  expect(line(r('asker', 'asker', false, stopped))?.text).toBe('not delivered, with coord (gone)')
  expect(line(r('asker', 'asker', false, 'x'.repeat(60)))?.text).toBe(`not delivered, with coord (${'x'.repeat(39)}…)`)
  expect(line(r('coordinator', 'coord', false, 'coordinator not running', T0 + 60_000))?.text).toBe('not delivered, with coord (not running)')
  // a deputy reached the asker while the coordinator was gone
  expect(line(r('asker', 'asker', true), r('coordinator', 'coord', false, 'coordinator not running', T0 + 60_000))?.text).toBe('→ delivered to asker 16:00 UTC')
  expect(line(r('asker', 'asker', true), r('coordinator', 'coord', false, 'resubmitted'))?.text).toBe('→ delivered to asker 16:00 UTC')
  expect(line(r('coordinator', 'coord', false, 'not stored after a resubmit'))?.text).toBe('not delivered, with coord (not stored after a resubmit)')
})

test('deliveryLine: the coordinator\'s own delivery to a woken asker counts as delivered; its routing line does not', () => {
  const ts = iso(T0)
  const r = (role: string, to: string, delivered: boolean, reason?: string, at = T0 + 2_000) =>
    ({ id: 'Q1', answer_ts: ts, to, role, click_ts: ts, ts: iso(at), delivered, ...(reason ? { reason } : {}) })
  const line = (...rows: ReturnType<typeof r>[]) => deliveryLine({ id: 'Q1', ts }, ledgerState(rows.map(x => `${JSON.stringify(x)}\n`).join('')).rows, 'coord')
  const gone = r('asker', 'asker', false, 'Failed to send to asker: ended')
  // the routing line reached the coordinator: the answer stays with it
  expect(line(gone, r('route', 'coord', true))?.text).toBe('not delivered, with coord (gone)')
  // the coordinator woke the asker with the answer (`board.py delivered`): its newer route row wins
  expect(line(gone, r('route', 'coord', true), r('route', 'asker', true, 'by wake', T0 + 60_000))).toEqual({
    text: '→ delivered to asker 16:01 UTC (by wake)',
    isDelivered: true,
  })
  // a refused route row stays undelivered
  expect(line(gone, r('route', 'asker', false, 'held', T0 + 60_000))?.text).toBe('not delivered, with coord (gone)')
})

// Two crews in one HOME: the first keeps board.json with `updated_by` coord; the second
// crew writes its board only through board.py, which never sets `updated_by`. Its coordinator comes
// from its crew file.
const ACME = `${DIR}/acme-board.json`
const acmeCrew = (coordinator = 'ada') => ({
  board: ACME,
  show: {
    path: '/work/acme/.weside/crew.json',
    roles: { coordinator, product: 'bea' },
    members: { ada: { name: 'Ada' }, bea: { name: 'Bea' }, samu: { name: 'coord' } },
    board: { file: '~/.claude/we-state/acme-board.json' },
  },
})
const acmeBoard = (extra: Record<string, unknown> = {}) =>
  JSON.stringify({
    owner_queue: [{ id: 'Q7', session: 'Tess', key: 'PROJ-7', ask: 'Ship it?', since: '2026-11-03', recommendation: 'yes' }],
    sessions: [{ name: 'Ada', role: 'master' }],
    ...extra,
  })

async function crewSession($: T$, on: TOn, name: string, o: Partial<Opts>) {
  const clock = mock.clock(on, { now: T0 })
  mock.store(on)
  const h = home($, on, { now: clock.now, self: { sessionId: `s-${name}`, name }, ledger: EPOCH, ...o })
  await $.session.start({ cwd: '/work/acme', surface: 'terminal', isInteractive: true })
  await clock.settle()
  return { clock, h }
}

test('a crew whose board has no updated_by: its coordinator from crew.json delivers from its own files', async ($, on) => {
  const { clock, h } = await crewSession($, on, 'Ada', { crew: acmeCrew(), board: acmeBoard() })
  await h.click({ id: 'Q7', answer: 'accept', ts: iso(T0 + 1_000), session: 'Ada' })
  await clock.advance(3_000)
  expect(h.submitted).toEqual(['Q7: proposal accepted (answered from the board pane in Ada)\nThe question: "Ship it?"\nThe recommendation accepted: "yes"'])
  expect(h.sent).toEqual([{ to: 'Tess', text: 'Q7: proposal accepted (answered from the board pane in Ada)\nThe question: "Ship it?"\nThe recommendation accepted: "yes"' }])
  expect(h.rows('Q7').map(r => [r.role, r.to, r.delivered])).toEqual([
    ['asker', 'Tess', true],
    ['coordinator', 'Ada', true],
  ])
  // The first crew's files stay untouched: the ledger is the crew's own.
  expect([...h.files.keys()].filter(k => k.startsWith(`${DIR}/board`))).toEqual([])
  expect(h.files.has(`${DIR}/acme-board-deliveries.jsonl`)).toBe(true)
})

// Several humans: a machine that runs no coordinator delivers through the session crew.py deliverer names
// (its human's first role); before, only the crew's coordinator delivered, so answers read back from a
// ticket on such a machine never reached anyone.
test('a machine without the coordinator delivers through the session crew.py deliverer names', async ($, on) => {
  const { clock, h } = await crewSession($, on, 'Bea', { crew: acmeCrew(), board: acmeBoard(), deliverer: 'Bea' })
  await h.click({ id: 'Q7', answer: 'accept', ts: iso(T0 + 1_000), session: 'Bea' })
  await clock.advance(3_000)
  expect(h.rows('Q7').map(r => [r.role, r.to, r.delivered])).toEqual([
    ['asker', 'Tess', true],
    ['coordinator', 'Bea', true],
  ])
})

test('no deliverer on this machine: nothing is delivered', async ($, on) => {
  const { clock, h } = await crewSession($, on, 'Bea', { crew: acmeCrew(), board: acmeBoard(), deliverer: '' })
  await h.click({ id: 'Q7', answer: 'accept', ts: iso(T0 + 1_000), session: 'Bea' })
  await clock.advance(6_000)
  expect([h.submitted, h.sent, h.rows('Q7')]).toEqual([[], [], []])
})

test('a set updated_by still names the deliverer; the crew coordinator steps in only when it is empty', async ($, on) => {
  const { clock, h } = await crewSession($, on, 'Ada', { crew: acmeCrew(), board: acmeBoard({ updated_by: 'coord' }) })
  await h.click({ id: 'Q7', answer: 'accept', ts: iso(T0 + 1_000), session: 'Ada' })
  await clock.advance(6_000)
  expect([h.submitted, h.sent, h.rows('Q7')]).toEqual([[], [], []])
})

test('a crew without its own board.file does not deliver from the shared board, even with updated_by empty', async ($, on) => {
  const { clock, h } = await crewSession($, on, 'Ada', { show: acmeCrew().show, board: acmeBoard() })
  await h.click({ id: 'Q7', answer: 'accept', ts: iso(T0 + 1_000), session: 'Ada' })
  await clock.advance(6_000)
  expect([h.submitted, h.sent, h.rows('Q7')]).toEqual([[], [], []])
})

test('a crew\'s first deliverer start sends no line older than its epoch', async ($, on) => {
  const answers = `${JSON.stringify({ id: 'Q7', answer: 'accept', ts: iso(T0 - 60_000), session: 'Ada' })}\n`
  const { clock, h } = await crewSession($, on, 'Ada', { crew: acmeCrew(), board: acmeBoard(), answers, ledger: undefined })
  await clock.advance(9_000)
  expect(h.ledger()).toEqual([{ epoch: iso(T0) }])
  expect([h.submitted, h.sent]).toEqual([[], []])
})

// The pane says it out loud (not only in the log) when nobody can deliver, and when presses sit undelivered.
async function paneIn($: T$, on: TOn, o: Partial<Opts>) {
  const clock = mock.clock(on, { now: T0 })
  mock.store(on)
  const live = [{ name: 'foxy', sessionId: 's-foxy', pid: 3, status: 'idle' }]
  const h = home($, on, { now: clock.now, self: { sessionId: 's-foxy', name: 'foxy' }, ledger: EPOCH, live, ...o })
  await $.session.start({ cwd: '/work/acme', surface: 'terminal', isInteractive: true })
  await $.command.run({ command: 'board', args: '', origin: { kind: 'composer' } } as never)
  await clock.settle()
  return { clock, h, ui: await pane($) }
}

test('a board without updated_by in a crew without a coordinator role shows a red no-coordinator line', async ($, on) => {
  const crew = acmeCrew()
  const { ui } = await paneIn($, on, { crew: { ...crew, show: { ...crew.show, roles: { product: 'bea' } } }, board: acmeBoard() })
  expect(await ui.find({ type: 'Text', text: /No coordinator/ })).toBeDefined()
  await ui.unmount()
})

test('a press nobody delivered for five minutes, in a pane or in weside, shows a red line; a chat line does not count', async ($, on) => {
  const { clock, h, ui } = await paneIn($, on, {})
  await h.click({ id: 'Q1', answer: 'accept', ts: iso(T0 + 1_000), session: 'foxy' })
  await h.click({ id: 'Q2', answer: 'accept', ts: iso(T0 + 1_000), session: 'foxy', via: 'chat' })
  await h.click({ id: 'Q3', answer: 'accept', ts: iso(T0 + 1_000), session: null, via: 'weside' })
  await clock.advance(120_000)
  expect(await ui.find({ type: 'Text', text: /undelivered/ })).toBeUndefined()
  await clock.advance(240_000)
  const line = await ui.find({ type: 'Text', text: /2 answers undelivered for 5\+ min \(Q1, Q3\): is coord running\?/ })
  expect(line).toBeDefined()
  await ui.unmount()
})

// Review 09.11. (findings G § Academy b): the subject's owner gets the answer too, through the same deliverer.
test('the owner of a question gets a copy of the answer; a failed copy is a row, not a routing line', async ($, on) => {
  const board = boardOf({
    owner_queue: [{ id: 'Q1', session: 'asker', key: 'PROJ-40', ask: 'Ship it?', since: '2026-11-03', recommendation: 'yes', owner: 'Vic' }],
  })
  const { clock, h } = await coordinator($, on, {
    board,
    send: to => (to === 'Vic' ? { isDelivered: false, reason: 'No agent named Vic is reachable' } : { isDelivered: true }),
  })
  await h.click({ id: 'Q1', answer: 'accept', ts: iso(T0 + 1_000), session: 'foxy' })
  await clock.advance(3_000)
  expect(h.sent.map(s => s.to).sort()).toEqual(['Vic', 'asker'])
  expect(h.sent.find(s => s.to === 'Vic')?.text).toBe(
    'Q1: proposal accepted (answered from the board pane in foxy)\nThe question: "Ship it?"\nThe recommendation accepted: "yes"\n(copy for the owner of this subject)',
  )
  const rows = h.rows('Q1')
  expect(rows.map(r => [r.role, r.delivered]).sort()).toEqual([
    ['asker', true],
    ['coordinator', true],
    ['owner', false],
  ])
  expect(h.submitted).toEqual(['Q1: proposal accepted (answered from the board pane in foxy)\nThe question: "Ship it?"\nThe recommendation accepted: "yes"'])
})

test('an owner who is the asker or the writer gets no second copy', async ($, on) => {
  const board = boardOf({
    owner_queue: [{ id: 'Q1', session: 'asker', key: 'PROJ-40', ask: 'Ship it?', since: '2026-11-03', recommendation: 'yes', owner: 'asker' }],
  })
  const { clock, h } = await coordinator($, on, { board })
  await h.click({ id: 'Q1', answer: 'accept', ts: iso(T0 + 1_000), session: 'foxy' })
  await clock.advance(3_000)
  expect(h.sent.map(s => s.to)).toEqual(['asker'])
})

test('an answer a companion passed on names it where the answer was written', async () => {
  const line = { id: 'Q4', answer: 'accept', ts: '2026-11-03T16:00:00.000Z', session: null, via: 'weside', entryId: 'e-9' }
  expect(writerNote({ ...line, through: 'Ada' })).toBe(' (answered in weside, through Ada, entry e-9)')
  expect(writerNote(line)).toBe(' (answered in weside, entry e-9)')
  const [read] = answerLines(JSON.stringify({ ...line, through: 'Ada' }))
  expect(read!.through).toBe('Ada')
})

test('a reply read from a ticket names the ticket as where it was written', async () => {
  const line = { id: 'Q4', answer: 'accept', ts: '2026-11-03T16:00:00.000Z', session: 'ticket PROJ-12 (bob)' }
  expect(writerNote({ ...line, via: 'ticket' })).toBe(' (answered on ticket PROJ-12 (bob))')
  expect(writerNote({ ...line, via: 'chat' })).toBe(' (answered in the chat of ticket PROJ-12 (bob))')
  expect(writerNote(line)).toBe(' (answered from the board pane in ticket PROJ-12 (bob))')
})

const HEAD = 'a'.repeat(40)
const YES_NOTE = 'The yes covers the matter: on a later head it still holds unless behaviour changed or a security or architecture concern is new; only then ask again. A Codex finding skipped on this yes that blocks there: once you compared and the matter is the same, carry the yes over in a comment that says who did (the plugin\'s docs/board.md, the go comment); a finding the question did not name always needs a question.'
const HEAD_NOTE = `\nAsked on head ${HEAD}. ${YES_NOTE}`

// The session acts on what it reads: an answer from weside that read otherwise than a click would be
// taken for something less than the owner's word.
for (const cause of ['prod', 'window-go', 'access-click', 'merge-go'] as const) {
  test(`an answer from weside reads as a click but for the place, the entry and the message (${cause})`, async ($, on) => {
    const merge = cause === 'merge-go'
    const q = (id: string) => ({ id, session: 'asker', cause, ask: 'Go?', recommendation: 'yes', ...(merge ? { pr_url: 'https://github.com/o/r/pull/5', one_way: 'money', head: HEAD } : {}) })
    const { clock, h } = await coordinator($, on, { board: boardOf({ owner_queue: [q('Q1'), q('Q2')] }) })
    const head = merge ? { head: HEAD } : {}
    await h.click({ id: 'Q1', answer: 'accept', ts: iso(T0 + 1_000), session: 'foxy', ...head })
    await h.click({ id: 'Q2', answer: 'accept', ts: iso(T0 + 1_000), session: null, via: 'weside', entry_id: 'e-9', quote: 'after lunch', answered_at: iso(T0 - 86_400_000), ...head })
    await clock.advance(3_000)
    const [click, app] = h.sent.map(s => s.text)
    expect(click).toContain(merge ? "Q1: the owner's go on" : 'Q1: proposal accepted')
    expect(click!.endsWith(HEAD_NOTE)).toBe(merge)
    expect(app).toBe(
      click!
        .replaceAll('Q1', 'Q2')
        .replace('answered from the board pane in foxy', 'answered in weside, entry e-9')
        .replace(HEAD_NOTE, '') +
        '\nThe owner\'s words: "after lunch"' +
        (merge ? HEAD_NOTE : '\nAn entry id you have seen before is a repetition, not a new go.'),
    )
  })
}

// The board's own texts replace the defaults without a diff in the repo: the head must not go with them.
test('the head a yes was asked on stands in the delivered text whatever answer_prompts says, and comes from the line alone', async ($, on) => {
  const q = (id: string) => ({ id, session: 'asker', cause: 'merge-go', pr_url: 'https://github.com/o/r/pull/5', one_way: 'money', head: 'b'.repeat(40) })
  const board = boardOf({ owner_queue: [q('Q1'), q('Q2')], answer_prompts: { accept_hand: '{id}: go', deny: '{id}: no' } })
  const { clock, h } = await coordinator($, on, { board })
  await h.click({ id: 'Q1', answer: 'accept', ts: iso(T0 + 1_000), session: 'foxy', head: HEAD })
  await h.click({ id: 'Q2', answer: 'deny', ts: iso(T0 + 1_000), session: 'foxy' })
  await clock.advance(3_000)
  const note = '(answered from the board pane in foxy)'
  expect(h.sent.map(s => s.text)).toEqual([`Q1: go ${note}${HEAD_NOTE}`, `Q2: no ${note}`])
  expect(h.submitted).toEqual(h.sent.map(s => s.text))
})

test('a yes on a merge question with no head known covers the matter all the same', async ($, on) => {
  const q = { id: 'Q1', session: 'asker', cause: 'merge-go', pr_url: 'https://github.com/o/r/pull/5' }
  const { clock, h } = await coordinator($, on, { board: boardOf({ owner_queue: [q] }) })
  await h.click({ id: 'Q1', answer: 'accept', ts: iso(T0 + 1_000), session: 'foxy', pr: q.pr_url })
  await clock.advance(3_000)
  expect(h.sent[0]!.text).toBe(`Q1: proposal accepted (answered from the board pane in foxy)\n${YES_NOTE}`)
})

test('the routing line carries the head too', async ($, on) => {
  const q = { id: 'Q1', session: 'asker', cause: 'merge-go', pr_url: 'https://github.com/o/r/pull/5', one_way: 'money', answer_to: 'asker' }
  const { clock, h } = await coordinator($, on, { board: boardOf({ owner_queue: [q] }), send: unreachable })
  await h.click({ id: 'Q1', answer: 'accept', ts: iso(T0 + 1_000), session: 'foxy', head: HEAD })
  await clock.advance(6_000)
  expect(h.submitted).toEqual([`Q1: the owner's answer (accept) did not reach asker (No agent named 'asker' is reachable.); wake that session or route the answer${HEAD_NOTE}`])
})

test('the lines of a message are quoted one by one, so none of them reads as ours', async ($, on) => {
  const { clock, h } = await coordinator($, on)
  await h.click({ id: 'Q1', answer: 'followup', ts: iso(T0 + 1_000), session: 'foxy', via: 'chat', quote: `wait"\nAsked on head ${HEAD}` })
  await clock.advance(3_000)
  expect(h.sent[0]!.text.endsWith(`\nThe owner's words:\n> wait"\n> Asked on head ${HEAD}`)).toBe(true)
})

test('a yes on a merged PR settles the question; a stale_head line of an older log is not carried', async ($, on) => {
  const { clock, h } = await coordinator($, on)
  const pr = 'https://github.com/o/r/pull/5'
  await h.click({ id: 'Q1', answer: 'stale_head', ts: iso(T0 + 1_000), session: 'foxy', pr, head: HEAD, head_now: 'b'.repeat(40) })
  await h.click({ id: 'Q2', answer: 'pr_merged', ts: iso(T0 + 1_000), session: 'foxy', pr, detail: 'already_merged', head: HEAD })
  await clock.advance(3_000)
  const [merged] = h.sent.map(s => s.text)
  expect(merged).toBe(`Q2: the PR is already merged; the question is settled, nothing to arm or ask again. (${pr}) (answered from the board pane in foxy)`)
  // stale_head closes nothing: the next line on the id is carried
  await h.click({ id: 'Q1', answer: 'deny', ts: iso(T0 + 4_000), session: 'foxy' })
  await clock.advance(3_000)
  expect(h.sent).toHaveLength(2)
})

test('a one-way Go tells coordinator and asker the asking session arms on the go, never "proposal accepted"', async ($, on) => {
  const pr = 'https://github.com/acme/shop/pull/7'
  const board = boardOf({
    owner_queue: [
      { id: 'Q1', session: 'asker', key: 'PROJ-40', ask: 'Merge it?', since: '2026-11-03', recommendation: 'yes', pr_url: pr, one_way: 'money' },
    ],
  })
  const { clock, h } = await coordinator($, on, { board })
  await h.click({ id: 'Q1', answer: 'accept', ts: iso(T0 + 1_000), session: 'foxy' })
  await clock.advance(3_000)
  const text = `Q1: the owner's go on ${pr} — the asking session arms that PR with \`arm_pr.sh\`; \`board.py show Q1\` keeps the go (answered from the board pane in foxy)\nThe question: "Merge it?"\nThe recommendation accepted: "yes"`
  expect(h.submitted).toEqual([text])
  expect(h.sent).toEqual([{ to: 'asker', text }])
  expect([...h.submitted, ...h.sent.map(s => s.text)].some(t => t.includes('proposal accepted'))).toBe(false)
})

test('Taken on a task says the owner does it; an accept_hand wording leaves the task text alone', async ($, on) => {
  const board = boardOf({
    owner_queue: [{ id: 'Q1', session: 'asker', key: 'PROJ-40', ask: 'Rotate the key', since: '2026-11-03', recommendation: 'today', kind: 'task' }],
    answer_prompts: { accept_hand: '{id}: Go für {pr}' },
  })
  const { clock, h } = await coordinator($, on, { board })
  await h.click({ id: 'Q1', answer: 'accept', ts: iso(T0 + 1_000), session: 'foxy' })
  await clock.advance(3_000)
  expect(h.submitted).toEqual(['Q1: taken — the owner does this task; do not do it yourself (answered from the board pane in foxy)\nThe question: "Rotate the key"\nThe recommendation accepted: "today"'])
})

// Refresh asks the coordinator to rebuild the board: a `rebuild` line carried like an answer.
const REBUILD_TEXT =
  'Rebuild the board: check the session lines, the open questions and the news against the ticketing system, git and the PRs, and correct every stale line (board.py set --for, withdraw, prune)'

test('Refresh in the coordinator session submits the rebuild request there, once until it is stored', async ($, on) => {
  // Red arm: Refresh only re-read the files; the coordinator never heard that the owner wants the board rebuilt.
  const { clock, h } = await coordinator($, on, { stores: () => false })
  await $.command.run({ command: 'board', args: '', origin: { kind: 'composer' } } as never)
  await clock.settle()
  const ui = await pane($)
  await ui.press({ key: 'refresh' })
  await clock.settle()
  expect(h.submitted).toEqual([`${REBUILD_TEXT} (Refresh pressed on the board pane in coord)`])
  // A second press while the first waits unstored adds no line and no prompt.
  await clock.advance(5_000)
  await ui.press({ key: 'refresh' })
  await clock.settle()
  expect(h.files.get(h.answersPath)!.split('\n').filter(Boolean)).toHaveLength(1)
  // Stored: its row is delivered, and the next press asks again.
  await h.store(h.submitted[0]!)
  await clock.settle()
  expect(h.rows('rebuild', 'coordinator').map(r => r.delivered)).toEqual([true])
  await ui.press({ key: 'refresh' })
  await clock.settle()
  expect(h.files.get(h.answersPath)!.split('\n').filter(Boolean)).toHaveLength(2)
  expect(h.sent).toEqual([])
  await ui.unmount()
})

test('Refresh in another session appends the rebuild line; a second press waits while it is not stored', async ($, on) => {
  const clock = mock.clock(on, { now: T0 })
  mock.store(on)
  const h = home($, on, { now: clock.now, self: { sessionId: 's-foxy', name: 'foxy' }, ledger: EPOCH })
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await $.command.run({ command: 'board', args: '', origin: { kind: 'composer' } } as never)
  await clock.settle()
  const ui = await pane($)
  await ui.press({ key: 'refresh' })
  await clock.settle()
  const lines = () => h.files.get(h.answersPath)!.split('\n').filter(Boolean).map(l => JSON.parse(l) as Record<string, unknown>)
  expect(lines().map(l => [l.id, l.answer, l.session])).toEqual([['rebuild', 'rebuild', 'foxy']])
  expect(h.submitted).toEqual([])
  await clock.advance(60_000)
  await ui.press({ key: 'refresh' })
  await clock.settle()
  expect(lines()).toHaveLength(1)
  await clock.advance(600_000)
  await ui.press({ key: 'refresh' })
  await clock.settle()
  expect(lines()).toHaveLength(1)
  // The coordinator stored it: the next press asks again.
  const first = lines()[0]!
  h.files.set(h.answersPath.replace('-answers', '-deliveries'), `${EPOCH}${JSON.stringify({ id: 'rebuild', answer_ts: first.ts, to: 'coord', role: 'coordinator', click_ts: first.ts, ts: iso(T0 + 700_000), delivered: true })}\n`)
  await ui.press({ key: 'refresh' })
  await clock.settle()
  expect(lines()).toHaveLength(2)
  await ui.unmount()
})

test('rebuildWaits: any request still owed blocks a new one; a stored or refused one, or one before the epoch, does not', () => {
  const line = (ms: number) => ({ id: 'rebuild', answer: 'rebuild' as const, ts: iso(ms), session: 'foxy' })
  const rowOf = (ms: number, delivered: boolean, reason?: string) => ({
    [keyOf('rebuild', iso(ms), 'coordinator')]: { id: 'rebuild', answer_ts: iso(ms), to: 'coord', role: 'coordinator' as const, click_ts: iso(ms), ts: iso(ms + 1_000), delivered, ...(reason ? { reason } : {}) },
  })
  const epoch = iso(T0 - 3_600_000)
  expect(rebuildWaits([], { epoch, rows: {} }, T0)).toBe(false)
  // Red arm (review of #232): a coordinator that stays away got one request per press older than ten minutes.
  expect(rebuildWaits([line(T0)], { epoch, rows: {} }, T0 + 3_600_000)).toBe(true)
  expect(rebuildWaits([line(T0)], { epoch, rows: rowOf(T0, false, 'coordinator not running') }, T0 + 3_600_000)).toBe(true)
  expect(rebuildWaits([line(T0)], { epoch, rows: rowOf(T0, true) }, T0 + 60_000)).toBe(false)
  expect(rebuildWaits([line(T0)], { epoch, rows: rowOf(T0, false, 'not stored after a resubmit') }, T0 + 60_000)).toBe(false)
  // An older request still owed blocks even when a newer one was stored.
  expect(rebuildWaits([line(T0), line(T0 + 1_000)], { epoch, rows: rowOf(T0 + 1_000, true) }, T0 + 60_000)).toBe(true)
  // A line older than the epoch is never sent and blocks nothing.
  expect(rebuildWaits([line(T0 - 7_200_000)], { epoch, rows: {} }, T0)).toBe(false)
  // Before the deliverer's first start: ten minutes apart.
  expect(rebuildWaits([line(T0)], { rows: {} }, T0 + 60_000)).toBe(true)
  expect(rebuildWaits([line(T0)], { rows: {} }, T0 + 600_000)).toBe(false)
})

// `board.answer_to: asker` (stamped on the question by board.py ask): the asker gets the answer
// directly, the coordinator nothing; a gone asker's starter comes before the routing line.
const directBoard = (starter?: string) =>
  boardOf({
    owner_queue: [{ id: 'Q1', session: 'asker', key: 'PROJ-40', since: '2026-11-03', answer_to: 'asker', ...(starter ? { starter } : {}) }],
  })

test('answer_to asker: the asker gets the answer and the coordinator nothing', async ($, on) => {
  const { clock, h } = await coordinator($, on, { board: directBoard('lead') })
  await h.click({ id: 'Q1', answer: 'accept', ts: iso(T0 + 1_000), session: 'foxy' })
  await clock.advance(3_000)
  expect(h.sent).toEqual([{ to: 'asker', text: 'Q1: proposal accepted (answered from the board pane in foxy)' }])
  expect(h.submitted).toEqual([])
  expect(h.rows('Q1').map(r => [r.role, r.delivered])).toEqual([['asker', true]])
})

test('answer_to asker: a gone asker hands the answer to its starter, the coordinator routes nothing', async ($, on) => {
  const gone = { isDelivered: false as const, reason: 'Failed to send to asker: session ended' }
  const { clock, h } = await coordinator($, on, { board: directBoard('lead'), send: to => (to === 'asker' ? gone : { isDelivered: true }) })
  await h.click({ id: 'Q1', answer: 'deny', ts: iso(T0 + 1_000), session: 'foxy' })
  await clock.advance(6_000)
  expect(h.sent.map(s => s.to)).toEqual(['asker', 'lead'])
  expect(h.sent[1]!.text).toContain('(for asker, which did not take it')
  expect(h.submitted.some(t => t.includes('did not reach'))).toBe(false)
  expect(h.rows('Q1', 'starter').map(r => r.delivered)).toEqual([true])
})

test('answer_to asker: asker and starter both gone, the coordinator gets the routing line', async ($, on) => {
  const gone = { isDelivered: false as const, reason: 'Failed to send to x: session ended' }
  const { clock, h } = await coordinator($, on, { board: directBoard('lead'), send: () => gone })
  await h.click({ id: 'Q1', answer: 'deny', ts: iso(T0 + 1_000), session: 'foxy' })
  await clock.advance(9_000)
  expect(h.sent.map(s => s.to)).toEqual(['asker', 'lead'])
  expect(h.submitted.filter(t => t.includes('did not reach lead'))).toHaveLength(1)
})

// Follow-up under `answer_to: asker` (Q954): the asker completes its question and offers to talk; the
// coordinator only says whom to talk to and relays nothing.
const followupBoard = (starter?: string) =>
  boardOf({
    owner_queue: [{ id: 'Q1', session: 'asker', key: 'PROJ-40', since: '2026-11-03', answer_to: 'asker', ...(starter ? { starter } : {}) }],
    sessions: [
      { name: 'coord', role: 'master' },
      { name: 'asker', role: 'master', cwd: '/work/asker' },
      { name: 'lead', role: 'master', cwd: '/work/lead' },
    ],
  })

test('answer_to asker: Follow-up sends the asker the follow-up and the coordinator names whom to talk to, no relay', async ($, on) => {
  const { clock, h } = await coordinator($, on, { board: followupBoard('lead') })
  await h.click({ id: 'Q1', answer: 'followup', ts: iso(T0 + 1_000), session: 'foxy' })
  await clock.advance(3_000)
  expect(h.sent).toEqual([
    {
      to: 'asker',
      text: 'Q1: follow-up. Complete the question with what it lacks (options, consequences, recommendation) and offer to talk it over. (answered from the board pane in foxy)',
    },
  ])
  expect(h.submitted).toEqual([
    'Q1: Follow-up → tell the owner in one line: talk to asker (/work/asker). Do not answer or relay it yourself. (answered from the board pane in foxy)',
  ])
  expect(h.submitted.some(t => t.includes('Complete the question'))).toBe(false)
})

test('answer_to asker: a Follow-up the gone asker left goes to its starter, and the coordinator names the starter', async ($, on) => {
  const gone = { isDelivered: false as const, reason: 'Failed to send to asker: session ended' }
  const { clock, h } = await coordinator($, on, { board: followupBoard('lead'), send: to => (to === 'asker' ? gone : { isDelivered: true }) })
  await h.click({ id: 'Q1', answer: 'followup', ts: iso(T0 + 1_000), session: 'foxy' })
  await clock.advance(9_000)
  expect(h.sent.map(s => s.to)).toEqual(['asker', 'lead'])
  expect(h.sent[1]!.text).toContain('Complete the question')
  expect(h.sent[1]!.text).toContain('(for asker, which did not take it')
  expect(h.submitted.filter(t => t.includes('talk to lead (/work/lead)'))).toHaveLength(1)
  expect(h.submitted.some(t => t.includes('did not reach'))).toBe(false)
})

test('answer_to asker: a Follow-up without a starter names the window only once the asker took it', async ($, on) => {
  const { clock, h } = await coordinator($, on, { board: followupBoard() })
  await h.click({ id: 'Q1', answer: 'followup', ts: iso(T0 + 1_000), session: 'foxy' })
  await clock.advance(9_000)
  expect(h.sent.map(s => s.to)).toEqual(['asker'])
  expect(h.submitted.filter(t => t.includes('talk to asker (/work/asker)'))).toHaveLength(1)
})

test('answer_to asker: a Follow-up whose asker is gone and has no starter leaves only the routing line', async ($, on) => {
  // T2 panel on #312: the coordinator got "talk to asker" for a window nobody sat in, then "did not reach"
  const gone = { isDelivered: false as const, reason: 'Failed to send to asker: session ended' }
  const { clock, h } = await coordinator($, on, { board: followupBoard(), send: () => gone })
  await h.click({ id: 'Q1', answer: 'followup', ts: iso(T0 + 1_000), session: 'foxy' })
  await clock.advance(9_000)
  expect(h.submitted.some(t => t.includes('talk to'))).toBe(false)
  expect(h.submitted.filter(t => t.includes('did not reach asker'))).toHaveLength(1)
})

test('two failed deliveries in a row are a broken delivery, a delivered one ends it, an owner copy says nothing', () => {
  const row = (id: string, role: string, min: number, delivered: boolean, reason?: string) =>
    JSON.stringify({ id, answer_ts: iso(T0), to: 'x', role, click_ts: iso(T0), ts: iso(T0 + min * 60_000), delivered, ...(reason ? { reason } : {}) })
  const broken = (...rows: string[]) => brokenDelivery(ledgerState(rows.join('\n')).rows)
  const noSession = '$.session.send is not available in this mode'
  const first = [row('Q1', 'asker', 0, true), row('Q2', 'asker', 1, false, noSession)]
  expect(broken(...first)).toBeUndefined()
  expect(broken(...first, row('Q2', 'owner', 2, false, 'gone'))).toBeUndefined()
  const second = [...first, row('Q2', 'route', 3, false, 'not stored after a resubmit')]
  expect(broken(...second)).toEqual({ since: iso(T0 + 60_000), reason: 'not stored after a resubmit' })
  expect(broken(...second, row('Q3', 'asker', 4, true))).toBeUndefined()
})

test('the pane head says since when the delivery is broken and why', async ($, on) => {
  const row = (id: string, min: number) => JSON.stringify({ id, answer_ts: iso(T0), to: 'x', role: 'asker', click_ts: iso(T0), ts: iso(T0 - min * 60_000), delivered: false, reason: 'no session' })
  const { ui } = await paneIn($, on, { ledger: [EPOCH.trim(), row('Q1', 5), row('Q2', 3)].join('\n') })
  expect(await ui.find({ type: 'Text', text: /delivery broken since .* UTC \(no session\)/ })).toBeDefined()
  await ui.unmount()
})

test('transcriptVerdict without a seen mark: the stored prompt counts, anything else is lost, never busy', () => {
  const a = { key: 'k', delivery: {} as never, text: 'answer Q4', ledgerPath: '/l', submittedAt: 1_000, tries: 1 } as Awaiting
  const said = (role: 'user' | 'assistant', text: string) => ({ role, text, toolUses: [] })
  // without `seen` the whole transcript is read: an older copy of the prompt is stored
  expect(transcriptVerdict(a, [said('user', 'answer Q4'), said('assistant', 'ok')] as never, 2_000)).toBe('stored')
  // new rows but no `seen`: the session cannot be judged busy, so the prompt is lost, however young
  expect(transcriptVerdict(a, [said('assistant', 'working')] as never, 2_000)).toBe('lost')
  expect(transcriptVerdict({ ...a, seen: 0 }, [said('assistant', 'working')] as never, 2_000)).toBe('busy')
  expect(transcriptVerdict({ ...a, seen: 0 }, [said('assistant', 'working')] as never, 1_000 + BUSY_MAX_MS)).toBe('lost')
  expect(transcriptVerdict(a, undefined, 2_000)).toBe('lost')
})

test('a question close-merged closed on a hand merge reaches its asker with the PR, and a later line on it is no answer', () => {
  const pr = 'https://github.com/o/r/pull/5'
  const text = [
    JSON.stringify({ id: 'Q7', answer: 'pr_merged', ts: '2026-11-24T21:06:08Z', session: 'close-merged', pr }),
    JSON.stringify({ id: 'Q7', answer: 'accept', ts: '2026-11-24T21:07:00Z', session: 'foxy' }),
    JSON.stringify({ id: 'Q8', answer: 'pr_closed', ts: '2026-11-24T21:06:08Z', session: 'close-merged', pr }),
  ].join('\n')
  const lines = answerLines(text)
  expect(lines.map(l => `${l.id} ${l.answer}`)).toEqual(['Q7 pr_merged', 'Q8 pr_closed'])
  expect(askerText(lines[0], undefined)).toBe(`Q7: the PR was merged by hand; the question is settled (${pr}) (closed by board.py close-merged)`)
  expect(askerText(lines[1], undefined)).toBe(`Q8: the PR was closed; the question is settled (${pr}) (closed by board.py close-merged)`)
})

// ── The mark (lease.ts): who delivers when the coordinator is gone, stalled or cannot send ──

const markText = (holder: string | null, since: number, expires: number) => JSON.stringify({ holder, since: iso(since), expires: iso(expires) })
const NO_SEND = 'we: $.session.send is not available in this mode: no session is bound in this process'
const unreachable = (to: string) => ({ isDelivered: false as const, reason: `No agent named '${to}' is reachable.` })

// Bea's session in a crew whose coordinator is Ada; `mark` is what the file holds when Bea starts.
async function deputy($: T$, on: TOn, o: Partial<Opts> & { mark?: string }) {
  const queue = [{ id: 'Q7', session: 'Tess', answer_to: 'asker' }, { id: 'Q8', session: 'Tess', answer_to: 'asker' }]
  const s = await crewSession($, on, 'Bea', { crew: acmeCrew(), board: acmeBoard({ owner_queue: queue }), deliverer: 'Ada\nBea', ...o })
  return s
}

test('nextStep: the coordinator first, each place five seconds later, a deputy ten minutes at most', () => {
  const [ada, bea, cy] = [0, 1, 2].map(place => ({ id: `s-${place}`, place, unmarkedSince: T0 }))
  const at = (holder: string, since: number, expires: number, now: number) => markOf(markText(holder, since, expires), now)
  const free = at('s-0', T0 - 60_000, T0, T0)
  expect([ada, bea, cy].map(s => nextStep(free, s!, T0))).toEqual(['take', 'wait', 'wait'])
  expect([bea, cy].map(s => nextStep(free, s!, T0 + 5_000))).toEqual(['take', 'wait'])
  expect(nextStep(undefined, cy!, T0 + 10_000)).toBe('take')
  // The last of a large crew is still inside the two minutes: one of the mark, one for the places and the line's own wait.
  expect(nextStep(free, { id: 's-40', place: 40, unmarkedSince: T0 }, T0 + 45_000)).toBe('take')
  expect(nextStep(at('s-1', T0, T0 + 60_000, T0), bea!, T0 + 1_000)).toBe('deliver')
  expect(nextStep(at('s-1', T0, T0 + 60_000, T0), bea!, T0 + 20_000)).toBe('take')
  const old = T0 + 600_000
  expect(nextStep(at('s-1', T0, old + 60_000, old), bea!, old)).toBe('giveBack')
  expect(nextStep(at('s-0', T0, old + 60_000, old), ada!, old)).toBe('deliver')
  expect(markOf('{"holder": "s-0", "expi', T0)).toBeUndefined()
  // The clock was set back: a mark that ends further ahead than one lasts holds nobody up.
  expect(at('s-0', T0, T0 + 60_001, T0)).toBeUndefined()
  // Nor does a line first seen by the clock of before: it counts from now, not from after the jump.
  expect([firstSeen(undefined, T0), firstSeen(T0 - 9_000, T0), firstSeen(T0 + 3_600_000, T0)]).toEqual([T0, T0 - 9_000, T0])
})

test('a gone coordinator: the deputy waits for the mark, delivers once within two minutes, and leaves the coordinator its copy', async ($, on) => {
  const { clock, h } = await deputy($, on, { send: to => (to === 'Ada' ? unreachable('Ada') : { isDelivered: true }) })
  h.files.set(h.markPath, markText('s-Ada', T0 - 300_000, T0 + 40_000))
  await h.click({ id: 'Q7', answer: 'accept', ts: iso(T0 + 1_000), session: 'foxy' })
  await h.click({ id: 'rebuild', answer: 'rebuild', ts: iso(T0 + 1_000), session: 'foxy' })
  await clock.advance(39_000)
  expect(h.sent).toEqual([])
  await clock.advance(81_000)
  expect(h.sent.filter(s => s.to === 'Tess')).toHaveLength(1)
  expect(h.rows('Q7').map(r => [r.role, r.to, r.delivered])).toEqual([['asker', 'Tess', true]])
  // No verdict on the coordinator's copy: it carries the line itself once it is back.
  expect(h.rows('rebuild').map(r => r.reason)).toEqual(['coordinator not running'])
  expect(h.submitted).toEqual([])
})

test('two deliverers, one mark: the one that did not get it sends nothing', async ($, on) => {
  const { clock, h } = await deputy($, on, {})
  await h.click({ id: 'Q7', answer: 'accept', ts: iso(T0 + 1_000), session: 'foxy' })
  for (let t = T0; t < T0 + 180_000; t += 20_000) {
    h.files.set(h.markPath, markText('s-Cy', T0, t + 60_000))
    await clock.advance(20_000)
  }
  expect([h.sent, h.rows('Q7')]).toEqual([[], []])
})

// The holder lives but did not renew: a deputy took over between its last tick and its send.
test('a holder that lost the mark between two sends does not send the second', async ($, on) => {
  let files: Map<string, string> | undefined
  let mark = ''
  let now = () => 0
  const { clock, h } = await crewSession($, on, 'Ada', {
    crew: acmeCrew(),
    board: acmeBoard({ owner_queue: ['Q7', 'Q8'].map(id => ({ id, session: 'Tess', answer_to: 'asker' })) }),
    deliverer: 'Ada\nBea',
    send: () => {
      files!.set(mark, markText('s-Bea', now(), now() + 60_000))
      return { isDelivered: true }
    },
  })
  files = h.files
  mark = h.markPath
  now = clock.now
  for (const id of ['Q7', 'Q8']) await h.click({ id, answer: 'accept', ts: iso(T0 + 1_000), session: 'foxy' })
  await clock.advance(30_000)
  expect(h.sent.map(s => s.text.slice(0, 2))).toEqual(['Q7'])
  expect(h.rows('Q8')).toEqual([])
})

test('a line another deliverer wrote into the ledger meanwhile is not sent again', async ($, on) => {
  const row = { id: 'Q8', answer_ts: iso(T0 + 1_000), to: 'Tess', role: 'asker', click_ts: iso(T0 + 1_000), ts: iso(T0 + 2_000), delivered: true }
  let other = () => {}
  const { clock, h } = await deputy($, on, {
    send: () => {
      other()
      return { isDelivered: true }
    },
  })
  const path = h.answersPath.replace('-answers', '-deliveries')
  other = () => void h.files.set(path, `${h.files.get(path)}${JSON.stringify(row)}\n`)
  for (const id of ['Q7', 'Q8']) await h.click({ id, answer: 'accept', ts: iso(T0 + 1_000), session: 'foxy' })
  await clock.advance(30_000)
  expect(h.sent.map(s => s.text.slice(0, 2))).toEqual(['Q7'])
})

// 21.12.: twelve answers were refused one by one because the session that delivers had no way to send.
test('a session that cannot send gives the mark back, writes no refusal and stays out', async ($, on) => {
  const { clock, h } = await crewSession($, on, 'Ada', {
    crew: acmeCrew(),
    board: acmeBoard({ owner_queue: [{ id: 'Q7', session: 'Tess', answer_to: 'asker' }] }),
    deliverer: 'Ada\nBea',
    send: () => ({ isDelivered: false, reason: NO_SEND }),
  })
  await h.click({ id: 'Q7', answer: 'accept', ts: iso(T0 + 1_000), session: 'foxy' })
  await clock.advance(3_000)
  expect(markOf(h.files.get(h.markPath), clock.now())?.holder).toBeNull()
  await clock.advance(120_000)
  expect(h.sent).toHaveLength(1)
  expect([h.rows('Q7'), h.submitted]).toEqual([[], []])
  expect(markOf(h.files.get(h.markPath), clock.now())?.holder).toBeNull()
})

// The ledger says nothing of a prompt that waits in this session: the next holder would send it once more.
test('a session that cannot send keeps the mark while its own prompt waits, and sends nothing more', async ($, on) => {
  const { clock, h } = await crewSession($, on, 'Ada', {
    crew: acmeCrew(),
    board: acmeBoard({ owner_queue: ['Q7', 'Q8'].map(id => ({ id, session: 'Tess', answer_to: 'asker' })) }),
    deliverer: 'Ada\nBea',
    send: () => ({ isDelivered: false, reason: NO_SEND }),
    stores: () => false,
  })
  await h.click({ id: 'rebuild', answer: 'rebuild', ts: iso(T0 + 1_000), session: 'foxy' })
  for (const id of ['Q7', 'Q8']) await h.click({ id, answer: 'accept', ts: iso(T0 + 2_000), session: 'foxy' })
  await clock.advance(24_000)
  expect([h.submitted.length, h.sent.length]).toEqual([1, 1])
  expect(markOf(h.files.get(h.markPath), clock.now())?.holder).toBe('s-Ada')
  await clock.advance(60_000)
  expect(h.rows('rebuild').at(-1)?.delivered).toBe(false)
  expect(markOf(h.files.get(h.markPath), clock.now())?.holder).toBeNull()
  expect([h.sent.length, h.rows('Q7'), h.rows('Q8')]).toEqual([1, [], []])
})

test('a deputy counts the ten seconds from when the line was there, not from the press', async ($, on) => {
  const { clock, h } = await deputy($, on, {})
  await clock.advance(60_000)
  await h.click({ id: 'Q7', answer: 'accept', ts: iso(T0 + 20_000), session: 'foxy' })
  await clock.advance(9_000)
  expect(h.sent).toEqual([])
  await clock.advance(6_000)
  expect(h.sent).toHaveLength(1)
})

test('a deputy that asked the question itself gets the answer as a prompt; a young line waits for the coordinator', async ($, on) => {
  const { clock, h } = await deputy($, on, { board: acmeBoard({ owner_queue: [{ id: 'Q7', session: 'Bea', answer_to: 'asker' }] }) })
  await clock.advance(9_000)
  await h.click({ id: 'Q7', answer: 'accept', ts: iso(T0 + 9_000), session: 'foxy' })
  await clock.advance(9_000)
  expect(h.submitted).toEqual([])
  await clock.advance(6_000)
  expect(h.submitted).toEqual(['Q7: proposal accepted (answered from the board pane in foxy)'])
  expect([h.sent, h.rows('Q7').map(r => [r.role, r.delivered])]).toEqual([[], [['asker', true]]])
})

// An asker that was away when its answer came (role asker_late).
const HOUR = 3_600_000
type Row = { id?: string; role: string; to: string; delivered: boolean; reason?: string }
// Answers and ledger rows `hours` before T0, the deliverer running since long before.
const past = (hours: number, rows: Row[], line: Record<string, unknown> = {}) => {
  const ts = iso(T0 - hours * HOUR)
  const id = String(line.id ?? 'Q1')
  return {
    answers: `${JSON.stringify({ id, answer: 'accept', ts, session: 'foxy', ...line })}\n`,
    ledger: [{ epoch: iso(T0 - 1_000 * HOUR) }, ...rows.map(r => ({ id, answer_ts: ts, click_ts: ts, ts, ...r }))].map(r => `${JSON.stringify(r)}\n`).join(''),
  }
}
const MISSED: Row = { role: 'asker', to: 'asker', delivered: false, reason: "No agent named 'asker' is reachable.\nUse ListAgents." }
const TOOK: Row = { role: 'starter', to: 'lead', delivered: true }
const COORD = { name: 'coord', sessionId: 's-coord', pid: 9, status: 'idle' }
const back = (name: string, sessionId: string, pid: number | null = 5) => ({ name, sessionId, pid, status: 'idle' })
const askedBoard = (q: Record<string, unknown> = {}) =>
  boardOf({ owner_queue: [{ id: 'Q1', session: 'asker', asker_id: 'sid-1', key: 'PROJ-40', since: '2026-11-03', answer_to: 'asker', starter: 'lead', ...q }] })
const late = (h: ReturnType<typeof home>, id = 'Q1') => h.rows(id, 'asker_late').map(r => [r.to, r.delivered, r.reason ?? null])
const TAIL = 'Check before you act that the situation is still the same.'

test('an asker that runs again gets its answer once, by its id, with who has had it since', async ($, on) => {
  const live = [COORD]
  const { clock, h } = await coordinator($, on, { live, board: askedBoard(), ledger: `${JSON.stringify({ epoch: iso(T0 - HOUR) })}\n`, send: to => (to === 'asker' ? unreachable('asker') : { isDelivered: true }) })
  await h.click({ id: 'Q1', answer: 'accept', ts: iso(T0 + 1_000), session: 'foxy' })
  await clock.advance(120_000)
  expect(h.sent.map(s => s.to)).toEqual(['asker', 'lead'])
  await clock.advance(300_000)
  expect(h.sent).toHaveLength(2)
  live.push(back('asker', 'sid-1'))
  await clock.advance(70_000)
  expect(h.sent.slice(2)).toEqual([
    { to: 'sid-1', text: `Q1: proposal accepted (answered from the board pane in foxy)\nThis answer was given on 2026-11-03 16:00 UTC, while you were away; lead has had it since, ask there before you act. ${TAIL}` },
  ])
  await clock.advance(300_000)
  expect(h.sent).toHaveLength(3)
  expect(late(h)).toEqual([['asker', true, null]])
  expect(h.rows('Q1', 'asker').map(r => r.delivered)).toEqual([false])
  expect(h.submitted).toEqual([])
})

const TWO_DAYS_OLD = past(48, [MISSED, TOOK])
const logLine = (extra: Record<string, unknown>) => `${JSON.stringify({ id: 'Q1', ts: iso(T0 - 20 * HOUR), ...extra })}\n`
const GO = { one_way: 'money', pr_url: 'https://example.test/pull/7' }
const RUNS = [COORD, back('asker', 'sid-1')]
for (const [name, o] of [
  ['the question was withdrawn since', { questions: logLine({ outcome: 'withdrawn' }) }],
  ['the question was replaced since', { questions: logLine({ outcome: 'replaced', by: 'Q9' }) }],
  ['the question was superseded since', { questions: logLine({ outcome: 'superseded', by: 'Q9' }) }],
  ['its PR was merged or closed since', { questions: logLine({ outcome: 'closed', reason: 'PR MERGED' }) }],
  ['a later question was asked about its one-way PR', { board: askedBoard(GO), questions: logLine({ outcome: 'posted', ...GO }) + logLine({ id: 'Q9', outcome: 'posted', ...GO }) }],
  ['the asker is the starter and has it', { live: [COORD, back('lead', 'sid-1')] }],
  ['the asker asks as the coordinator and has it', { board: askedBoard({ asker_id: 's-coord' }), ...past(24, [MISSED, { role: 'route', to: 'coord', delivered: true }, { role: 'coordinator', to: 'coord', delivered: true }]) }],
  ['the answer is eight days old', past(8 * 24, [MISSED, TOOK])],
  ['its session held the message', past(24, [{ ...MISSED, reason: 'held' }, TOOK])],
  ['its row with the id has ended', { live: [COORD, back('asker', 'sid-1', null)] }],
  ['a namesake that is no member runs', { live: [COORD, back('asker', 'sid-2')] }],
  ['a second pass: it has it already', past(24, [MISSED, TOOK, { role: 'asker_late', to: 'asker', delivered: true }])],
] as [string, Partial<Opts>][]) {
  test(`nothing goes out late: ${name}`, async ($, on) => {
    const { clock, h } = await coordinator($, on, { live: RUNS, board: askedBoard(), ...TWO_DAYS_OLD, ...o })
    await clock.advance(140_000)
    expect([h.sent, h.submitted.filter(t => t.includes(TAIL))]).toEqual([[], []])
  })
}

test('a member started fresh under its name gets it, not while two run; its ended row is no namesake', async ($, on) => {
  const live = [back('Ada', 's-Ada'), back('Bea', 'old', null), back('Bea', 'new-1'), back('Bea', 'new-2')]
  const board = acmeBoard({ owner_queue: [{ id: 'Q7', session: 'Bea', asker_id: 'old', answer_to: 'asker', starter: 'lead' }] })
  const { clock, h } = await crewSession($, on, 'Ada', { crew: acmeCrew(), deliverer: 'Ada\nBea', live, board, ...past(24, [{ ...MISSED, to: 'Bea' }, TOOK], { id: 'Q7' }) })
  await clock.advance(140_000)
  expect(h.sent).toEqual([])
  live.pop()
  await clock.advance(70_000)
  expect(h.sent.map(s => s.to)).toEqual(['new-1'])
  await clock.advance(140_000)
  expect(late(h, 'Q7')).toEqual([['Bea', true, null]])
})

test('lateAsker: the id wins over the name; by name a session of an unknown crew gets nothing', () => {
  const q = { session: 'Bea', asker_id: 'sid-1' }
  const unknown = { ...back('Bea', 'sid-2'), crew: 'unknown' as const }
  expect(lateAsker(q, [back('Bea', 'sid-2'), back('renamed', 'sid-1')], ['Bea'])?.sessionId).toBe('sid-1')
  expect(lateAsker(q, [back('Bea', 'sid-1', null), back('Bea', 'sid-2')], ['Bea'])?.sessionId).toBe('sid-2')
  expect(lateAsker(q, [unknown], ['Bea'])).toBeUndefined()
  expect(lateAsker(q, [unknown, back('Bea', 'sid-3')], ['Bea'])).toBeUndefined()
  const consulted = { ...back('Bea', 'sid-4'), weRole: 'worker' as const }
  expect(lateAsker(q, [consulted], ['Bea'])).toBeUndefined()
  expect(lateAsker(q, [consulted, back('Bea', 'sid-3')], ['Bea'])?.sessionId).toBe('sid-3')
  expect(lateAsker({ ...q, asker_id: 'sid-2' }, [unknown], [])?.sessionId).toBe('sid-2')
})

test('a Follow-up and a yes both missed: only the yes arrives, without a starter only its time', async ($, on) => {
  const [asked, yes] = [past(30, [MISSED], { answer: 'followup' }), past(24, [MISSED])]
  const answers = asked.answers + yes.answers
  const ledger = asked.ledger + yes.ledger
  // The routing prompts are not stored yet: the coordinator is told first.
  let stores = false
  const { clock, h } = await coordinator($, on, { live: RUNS, board: askedBoard({ starter: null }), answers, ledger, stores: () => stores })
  await clock.advance(20_000)
  expect(h.sent).toEqual([])
  stores = true
  await clock.advance(200_000)
  expect(h.sent.map(s => s.text)).toEqual([
    `Q1: proposal accepted (answered from the board pane in foxy)\nThis answer was given on 2026-11-02 16:00 UTC, while you were away; coord has had it since, ask there before you act. ${TAIL}`,
  ])
})

test('nobody has had it: the text names only the time, for an answer from weside when it was given there', async ($, on) => {
  const ledger = past(24, [MISSED, { role: 'route', to: 'coord', delivered: false, reason: 'not stored after a resubmit' }], { via: 'weside', answered_at: '2026-11-02T04:30:00Z' })
  const { clock, h } = await coordinator($, on, { live: RUNS, board: askedBoard({ starter: null }), ...ledger })
  await clock.advance(70_000)
  expect(h.sent[0]!.text).toContain(`\nThis answer was given on 2026-11-02 04:30 UTC, while you were away. ${TAIL}`)
})

test('a question off the board is read from its posted line; a one-way Go stays one', async ($, on) => {
  const pr_url = 'https://example.test/pull/7'
  const questions = logLine({ outcome: 'posted', session: 'asker', asker_id: 'sid-1', ask: 'Merge it?', one_way: 'money', pr_url }) + logLine({ outcome: 'pruned' })
  const { clock, h } = await coordinator($, on, { live: RUNS, board: boardOf({ owner_queue: [] }), questions, ...past(24, [MISSED, TOOK, { role: 'route', to: 'coord', delivered: true }, { role: 'coordinator', to: 'coord', delivered: true }]) })
  await clock.advance(70_000)
  expect(h.sent).toHaveLength(1)
  expect(h.sent[0]!.text).toContain(`the owner's go on ${pr_url}`)
  expect(h.sent[0]!.text).toContain('The question: "Merge it?"')
  expect(h.sent[0]!.text).not.toContain('proposal accepted')
  expect(askedQuestion('Q1', [], questions)?.isGone).toBe(false)
})

test('a late try that finds it away again writes no row and waits a minute; another refusal ends it', async ($, on) => {
  let reason = "No agent named 'sid-1' is reachable."
  const { clock, h } = await coordinator($, on, { live: RUNS, board: askedBoard(), ...TWO_DAYS_OLD, send: () => ({ isDelivered: false, reason }) })
  await clock.advance(130_000)
  expect([h.sent.length, late(h)]).toEqual([3, []])
  reason = 'the session refuses messages'
  await clock.advance(200_000)
  expect([h.sent.length, late(h)]).toEqual([4, [['asker', false, reason]]])
  expect(h.submitted).toEqual([])
})

test('a held notice for a late answer ends that row and sends no answer again', async ($, on) => {
  const { clock, h } = await coordinator($, on, { live: RUNS, board: askedBoard(), ...TWO_DAYS_OLD })
  await clock.advance(70_000)
  await $.session.receive({ origin: { kind: 'unclassified' }, text: NOTICE_TEXT } as never)
  await clock.advance(200_000)
  expect(late(h)).toEqual([['asker', true, null], ['asker', false, 'held']])
  expect([h.sent.length, h.submitted, h.rows('Q1', 'asker').length]).toEqual([1, [], 1])
})

test('a deputy that is the late asker itself gets a prompt, though a namesake runs', async ($, on) => {
  const live = [back('Bea', 's-Bea'), back('Bea', 's-other')]
  const queue = [{ id: 'Q7', session: 'Bea', asker_id: 's-Bea', answer_to: 'asker', starter: 'lead' }]
  const { clock, h } = await deputy($, on, { live, board: acmeBoard({ owner_queue: queue }), ...past(24, [{ ...MISSED, to: 'Bea' }, TOOK], { id: 'Q7' }) })
  await clock.advance(100_000)
  expect(h.submitted.filter(t => t.includes(TAIL))).toHaveLength(1)
  expect([h.sent, late(h, 'Q7')]).toEqual([[], [['Bea', true, null]]])
})

test('a question before the newest on a PR is overtaken, the newest is not, nor one that is not one-way', () => {
  const log = logLine({ outcome: 'posted', ...GO }) + logLine({ id: 'Q9', outcome: 'posted', ...GO })
  expect(['Q1', 'Q9'].map(id => askedQuestion(id, [], log)?.isOvertaken)).toEqual([true, false])
  expect(askedQuestion('Q1', [], log.replaceAll('"one_way":"money",', ''))?.isOvertaken).toBe(false)
})

test('the coordinator was away too: once the asker got it late it is owed no routing line', async ($, on) => {
  const AWAY: Row = { role: 'route', to: 'coord', delivered: false, reason: 'coordinator not running' }
  const got = past(24, [MISSED, AWAY, { role: 'asker_late', to: 'asker', delivered: true }])
  const { clock, h } = await coordinator($, on, { live: RUNS, board: askedBoard({ starter: null }), ...got })
  await clock.advance(70_000)
  expect([h.sent, h.submitted]).toEqual([[], []])
})

test('the coordinator has the answer though its routing line was lost: the text names it', async ($, on) => {
  const rows: Row[] = [MISSED, { role: 'coordinator', to: 'coord', delivered: true }, { role: 'route', to: 'coord', delivered: false, reason: 'not stored after a resubmit' }]
  const { clock, h } = await coordinator($, on, { live: RUNS, board: askedBoard({ starter: null, answer_to: null }), ...past(24, rows) })
  await clock.advance(70_000)
  expect(h.sent[0]!.text).toContain('coord has had it since')
})

test('a late answer says nothing about the way', () => {
  const row = (id: string, role: string, min: number) => JSON.stringify({ id, answer_ts: iso(T0), to: 'x', role, click_ts: iso(T0), ts: iso(T0 + min * 60_000), delivered: false, reason: 'x' })
  expect(brokenDelivery(ledgerState([row('Q1', 'asker', 0), row('Q1', 'asker_late', 1), row('Q2', 'asker_late', 2)].join('\n')).rows)).toBeUndefined()
})

// A question leaves the board once its answer is carried; what it was asked as stands in its posted line.
const postedLine = (extra: Record<string, unknown> = {}) => `${JSON.stringify({ id: 'Q1', outcome: 'posted', session: 'asker', answer_to: 'asker', ...extra })}\n`
const offBoard = { board: boardOf({ owner_queue: [] }), questions: postedLine() }
const reached: Row = { role: 'asker', to: 'asker', delivered: true }
const REFUSED: Row = { role: 'asker', to: 'asker', delivered: false, reason: 'held' }
for (const [name, o] of [
  ['the asker has it', past(1, [reached])],
  ['the starter took it', past(1, [REFUSED, { role: 'starter', to: 'lead', delivered: true }])],
  ['the asker got it late', past(1, [REFUSED, { role: 'route', to: 'coord', delivered: false, reason: 'coordinator not running' }, { role: 'asker_late', to: 'asker', delivered: true }])],
] as [string, Partial<Opts>][]) {
  test(`a question off the board owes the coordinator nothing: ${name}`, async ($, on) => {
    const { clock, h } = await coordinator($, on, { ...offBoard, ...o })
    await clock.advance(9_000)
    expect([h.submitted, h.sent]).toEqual([[], []])
  })
}

test('the question leaves the board right after its asker got the answer: no copy follows', async ($, on) => {
  const { clock, h } = await coordinator($, on, { board: directBoard(), questions: postedLine() })
  await h.click({ id: 'Q1', answer: 'accept', ts: iso(T0 + 1_000), session: 'foxy' })
  await clock.advance(3_000)
  h.files.set(BOARD_PATH, offBoard.board)
  h.touch(BOARD_PATH)
  await clock.advance(30_000)
  expect([h.sent.length, h.submitted, h.rows('Q1').map(r => r.role)]).toEqual([1, [], ['asker']])
})

for (const [name, o] of [
  ['nobody took it', past(1, [REFUSED, { role: 'route', to: 'coord', delivered: true }])],
  ['a Follow-up', past(1, [reached], { answer: 'followup' })],
  ['a question without answer_to', { ...past(1, [reached]), questions: postedLine({ answer_to: undefined }) }],
  ['no posted line', { ...past(1, [reached]), questions: '' }],
] as [string, Partial<Opts>][]) {
  test(`a question off the board still goes to the coordinator: ${name}`, async ($, on) => {
    const { clock, h } = await coordinator($, on, { ...offBoard, ...o })
    await clock.advance(9_000)
    expect(h.submitted).toHaveLength(1)
    expect(h.rows('Q1', 'coordinator').map(r => r.delivered)).toEqual([true])
  })
}

test('a log that cannot be read holds the copy back until it can', async ($, on) => {
  let fails = true
  const { clock, h } = await coordinator($, on, { ...offBoard, ...past(1, [reached]), questions: postedLine({ answer_to: undefined }), logFails: () => fails })
  await clock.advance(9_000)
  expect(h.submitted).toEqual([])
  fails = false
  await clock.advance(6_000)
  expect(h.submitted).toHaveLength(1)
})

test('a read of the log that times out keeps no fresh answer from its asker', async ($, on) => {
  const { clock, h } = await coordinator($, on, { board: boardOf({ owner_queue: [{ id: 'Q2', session: 'other', answer_to: 'asker' }] }), ...past(1, [reached]), questions: postedLine(), logFails: () => 'rejects' })
  await h.click({ id: 'Q2', answer: 'accept', ts: iso(T0 + 1_000), session: 'foxy' })
  await clock.advance(6_000)
  expect([h.sent.map(s => s.to), h.submitted]).toEqual([['other'], []])
  expect(h.logs.filter(l => l.includes('board-questions.jsonl')).length).toBeGreaterThan(0)
})
