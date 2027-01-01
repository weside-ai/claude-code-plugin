// /board: a pane with the workspace board an orchestrator session keeps (~/.claude/we-state/board.json;
// the crew's resolved board, else option boardFile), the live state of each session and a start-mode lamp. Never writes the board file; a
// question's Accept, Deny, Follow-up or Update, and a news item's Read, append one line to the answers file beside it (<stem>-answers.jsonl).
// An answer to a companion's question from weside goes into a file of its own (scripts/command_center/crew_terminal_answers.py).
// In the orchestrator's own session, or a deputy's, the module is also the deliverer of those lines (deliver.ts, lease.ts), pane open or not.
import { atom, read, update } from 'claude-code'
import type { EngineInterface, PluginOptions, Register, RenderChildren } from 'claude-code'

type On = Parameters<Register>[0]

import type {
  BoardAnswerKind, BoardAnswersView, BoardDeliveriesView, BoardDelivery, BoardLogItem, BoardNewsItem, BoardNewsKind, BoardQueueItem, BoardSession, BoardView,
  BoardWork, CompanionQuestion, CompanionsDoc, CompanionsView, FlowPhase, LimitsView, LiveView, WorkNode,
} from '../../types'
import {
  acceptVariantOf, ageDays, answersPathOf, clip, countBoard, deliveriesPathOf, freshness, groupSessions, isClosed, isMasterOf, isResting, lampOf, lastAnswers,
  limitsLine, liveByName, majorityMode, ownName, pack, parseBoard, sessionAge, shelveNews, shownAnswer, stagingLines, startModeOf, waitingQueue,
  wrapTitle,
} from './board'
import type { Lamp, Liveness, SessionGroup, StartMode } from './board'
import {
  NOTICE, NOT_RUNNING, REBUILD_ID, RESUBMITTED, STUCK_MS, answerLines, askedQuestion, askerName, brokenDelivery, stuckAnswers, deliveryLine, isMissed, keyOf, ledgerState, markerRows, isFinal, isLateRetry, lateLines, missedLines, noticeMatches, offBoardTaken, pendingLines, rebuildWaits, rowOf, textOf,
  storedHits, transcriptVerdict, versionAtLeast,
} from './deliver'
import type { AnswerLine, Awaiting, Delivery, Ledger, Seen } from './deliver'
import { DEPUTY_WAITS_MS, cannotSend, firstSeen, isHeldBy, markOf, markPathOf, nextStep } from './lease'
import { buildWork, groupKeys, layoutWork, storiesInScope, storyKey, storyPhase, widthOf, workOf } from './work'
import type { Part } from './work'
import { matchesKey } from '../flow/phase'
import { openFlow } from '../flow/register'
import { openZentrale } from './zentrale-pane'
import { ALL_PLANS, defaultBranch, git, loadPrs, parsePlanFiles, planGrep } from '../plans/plans'

const PANE = 'we-board'
const DEFAULT_FILE = '~/.claude/we-state/board.json'
const WATCH_MS = 3_000
const REFRESH_MS = 60_000
// The work trees refresh like /flow: every two minutes, one fetch per repo.
const WORK_MS = 120_000

const view = atom({ plugin: 'we', key: 'boardView' } as const, null, { shape: 'board-view-1' })
const live = atom({ plugin: 'we', key: 'boardLive' } as const, null, { shape: 'board-live-1' })
const limits = atom({ plugin: 'we', key: 'boardLimits' } as const, null, { shape: 'board-limits-1' })
// The limits command runs at most once a minute, one run at a time; the script ends its command before this wait.
const LIMITS_MS = 60_000
const LIMITS_WAIT_MS = 20_000
const answers = atom({ plugin: 'we', key: 'boardAnswers' } as const, null, { shape: 'board-answers-1' })
const deliveries = atom({ plugin: 'we', key: 'boardDeliveries' } as const, null, { shape: 'board-deliveries-1' })
const companions = atom({ plugin: 'we', key: 'boardCompanions' } as const, null, { shape: 'board-companions-1' })
const isOpen = atom({ plugin: 'we', key: 'boardOpen' } as const, false)
const isRestOpen = atom({ plugin: 'we', key: 'boardRestOpen' } as const, false)
const isNotesOpen = atom({ plugin: 'we', key: 'boardNotesOpen' } as const, false)
const isLogOpen = atom({ plugin: 'we', key: 'boardLogOpen' } as const, false)
// How many log lines the open fold shows, newest first.
const LOG_SHOWN = 20
const work = atom({ plugin: 'we', key: 'boardWork' } as const, null, { shape: 'board-work-1' })
// The masters whose work tree is open, by name; every box starts closed.
const workOpen = atom({ plugin: 'we', key: 'boardWorkOpen' } as const, [], { shape: 'board-work-open-1' })

type $ = EngineInterface

const LAMP: Record<Lamp, { glyph: string; color: string; label: string }> = {
  runs: { glyph: '●', color: 'success', label: 'runs' },
  waits: { glyph: '◉', color: 'warning', label: 'waits for the owner' },
  quiet: { glyph: '○', color: 'inactive', label: 'rests' },
  unknown: { glyph: '?', color: 'inactive', label: 'unknown' },
}

const LIVE: Record<Liveness, { label: string; color: string }> = {
  busy: { label: 'busy', color: 'success' },
  waiting: { label: 'waiting', color: 'warning' },
  blocked: { label: 'blocked', color: 'warning' },
  idle: { label: 'idle', color: 'inactive' },
  gone: { label: 'gone', color: 'inactive' },
}

const ANSWER: Record<BoardAnswerKind, { label: string; color: string }> = {
  accept: { label: 'accepted', color: 'success' },
  deny: { label: 'denied', color: 'error' },
  followup: { label: 'follow-up asked', color: 'warning' },
  update: { label: 'update asked', color: 'suggestion' },
  withdraw: { label: 'withdrawn', color: 'inactive' },
  read: { label: 'read', color: 'inactive' },
  rebuild: { label: 'rebuild asked', color: 'inactive' },
  pr_merged: { label: 'PR merged', color: 'success' },
  pr_closed: { label: 'PR closed', color: 'inactive' },
  stale_head: { label: 'PR has changed, will be asked again', color: 'warning' },
}

const NEWS: Record<BoardNewsKind, { glyph: string; color: string }> = {
  info: { glyph: '•', color: 'suggestion' },
  gate: { glyph: '⚑', color: 'error' },
  todo: { glyph: '◉', color: 'warning' },
}

const START: Record<StartMode['level'], string> = { ok: 'success', warn: 'warning', bad: 'error', none: 'inactive' }

const option = (options: PluginOptions, name: string): string | undefined => {
  const value = options[name]
  return typeof value === 'string' && value.trim() ? value.trim() : undefined
}

// `~/…` and a relative path both count from the home folder.
async function boardPath($: $, file: string) {
  if (file.startsWith('/')) return file
  const home = (await $.env.get('HOME')) ?? ''
  return `${home}/${file.replace(/^~\/?/, '')}`
}

// The file's mtime is the watch: a stat every few seconds, a read only when it moved.
async function loadBoard($: $, file: string, force = false) {
  const path = await boardPath($, file)
  try {
    if (!(await $.fs.exists(path))) {
      const readAt = await $.clock.now()
      await update($, view, () => ({ path, mtimeMs: 0, readAt, isMissing: true }))
      return
    }
    const stat = await $.fs.stat(path)
    const before = await read($, view)
    if (!force && before && before.mtimeMs === stat.mtimeMs && !before.error && !before.isMissing) return
    const board = parseBoard(String(await $.fs.read(path)))
    const next: BoardView = { path, board, mtimeMs: stat.mtimeMs, readAt: await $.clock.now() }
    await update($, view, () => next)
  } catch (err) {
    const error = err instanceof Error ? err.message : String(err)
    const readAt = await $.clock.now()
    await update($, view, v => ({ ...(v ?? { mtimeMs: 0 }), path, readAt, isMissing: false, error }))
  }
}

// The answers file, re-read only when its mtime moved; a missing file is no answer yet.
async function loadAnswers($: $, file: string, force = false) {
  const path = answersPathOf(await boardPath($, file))
  try {
    if (!(await $.fs.exists(path))) {
      const before = await read($, answers)
      if (!before || before.mtimeMs !== 0 || before.path !== path) await update($, answers, () => ({ path, mtimeMs: 0, byId: {} }))
      return
    }
    const stat = await $.fs.stat(path)
    const before = await read($, answers)
    if (!force && before && before.path === path && before.mtimeMs === stat.mtimeMs) return
    const next: BoardAnswersView = { path, mtimeMs: stat.mtimeMs, byId: lastAnswers(String(await $.fs.read(path))) }
    await update($, answers, () => next)
  } catch (err) {
    $.ui.log(`board: answers file ${path}: ${err instanceof Error ? err.message : String(err)}`)
  }
}

// The delivery ledger as the pane shows it, re-read only when its mtime moved.
async function loadDeliveries($: $, file: string, force = false) {
  const path = deliveriesPathOf(await boardPath($, file))
  try {
    if (!(await $.fs.exists(path))) {
      const before = await read($, deliveries)
      if (!before || before.mtimeMs !== 0 || before.path !== path) await update($, deliveries, () => ({ path, mtimeMs: 0, rows: {} }))
      return
    }
    const stat = await $.fs.stat(path)
    const before = await read($, deliveries)
    if (!force && before && before.path === path && before.mtimeMs === stat.mtimeMs) return
    const ledger = ledgerState(String(await $.fs.read(path)))
    const next: BoardDeliveriesView = { path, mtimeMs: stat.mtimeMs, epoch: ledger.epoch, rows: ledger.rows }
    await update($, deliveries, () => next)
  } catch (err) {
    $.ui.log(`board: ledger ${path}: ${err instanceof Error ? err.message : String(err)}`)
  }
}

// What the companions entered in weside and what became of an answer given here. The script owns every
// text and names the paths to watch; it runs only when one of them moved, or on a refresh, which also
// finds a circle named since. Without a crew no process runs. A read asked for while one runs follows it.
const reading = { isBusy: false, isOwed: false }
const COMPANIONS_WAIT_MS = 20_000

async function companionStamps($: $, watch: readonly string[]): Promise<string> {
  const stamps: number[] = []
  for (const path of watch) stamps.push((await $.fs.exists(path)) ? (await $.fs.stat(path)).mtimeMs : 0)
  return stamps.join(' ')
}

async function loadCompanions($: $, force = false) {
  if (!crewFile) return
  if (reading.isBusy) {
    reading.isOwed ||= force
    return
  }
  reading.isBusy = true
  let stamps = ''
  try {
    const before = await read($, companions)
    if (!force && before?.off) return
    // The first read learns the paths: its stamps stay empty, so the next look reads once more.
    stamps = await companionStamps($, before?.doc?.watch ?? [])
    if (!force && before && before.stamps === stamps) return
    const run = await $.process.run(['python3', '-I', `${$.plugin.root}/scripts/command_center/crew_terminal_answers.py`, 'view', '--crew', crewFile], { timeoutMs: COMPANIONS_WAIT_MS })
    if (run.exitCode !== 0) throw new Error(run.stderr.trim() || `crew_terminal_answers.py exit ${run.exitCode}`)
    const out = JSON.parse(run.stdout || '{}') as Partial<CompanionsDoc>
    const doc = out.watch && out.questions ? (out as CompanionsDoc) : undefined
    await update($, companions, () => (doc ? { doc, stamps } : { off: true, stamps: '' }))
  } catch (err) {
    const error = err instanceof Error ? err.message : String(err)
    $.ui.log(`board: companions: ${error}`)
    await update($, companions, v => ({ ...v, stamps, error }))
  } finally {
    reading.isBusy = false
    if (reading.isOwed) {
      reading.isOwed = false
      $.clock.after(0, () => void loadCompanions($, true))
    }
  }
}

// The questions a press runs for: a second press of a card before its answer shows does nothing.
const pressed = new Set<string>()

// A press on a companion's question: one answer laid down for weside, for the version this card shows.
async function answerCompanion($: $, q: CompanionQuestion, kind: 'accept' | 'deny' | 'followup' | 'update') {
  if (!crewFile || pressed.has(q.id)) return
  pressed.add(q.id)
  try {
    const run = await $.process.run(
      ['python3', '-I', `${$.plugin.root}/scripts/command_center/crew_terminal_answers.py`, 'answer', q.id, kind, ...(q.written_at ? ['--seen', q.written_at] : []), '--crew', crewFile],
      { timeoutMs: COMPANIONS_WAIT_MS },
    )
    // Exit 4: the answer was not taken (the question has changed or is settled); the note says why.
    if (run.exitCode === 4) $.ui.toast(`board: ${run.stderr.trim()}`)
    else if (run.exitCode !== 0) throw new Error(run.stderr.trim() || `crew_terminal_answers.py exit ${run.exitCode}`)
    await loadCompanions($, true)
  } catch (err) {
    $.ui.toast(`board: answer ${q.id} not saved: ${err instanceof Error ? err.message : String(err)}`)
  } finally {
    pressed.delete(q.id)
  }
}

// The one row a pane writes: per answer a minute old with no ledger row while the orchestrator's session
// does not run (the live column names it gone or not at all), the marker `coordinator not running`.
async function markStale($: $, file: string) {
  try {
    const v = await read($, view)
    const l = await read($, live)
    const coordinator = coordinatorFor(v?.board)
    if (!coordinator || !v?.path || !l || l.error) return
    if ((liveByName(l.sessions).get(coordinator)?.liveness ?? 'gone') !== 'gone') return
    const ledgerPath = deliveriesPathOf(v.path)
    const ledger = ledgerState((await readText($, ledgerPath)) ?? '')
    const lines = answerLines((await readText($, answersPathOf(v.path))) ?? '')
    const rows = markerRows(lines, ledger, coordinator, await $.clock.now())
    if (rows.length && (await appendRows($, ledgerPath, rows))) await loadDeliveries($, file, true)
  } catch (err) {
    $.ui.log(`board: marker: ${err instanceof Error ? err.message : String(err)}`)
  }
}

// This session's name, from the live column; probed once more when the column does not know it yet.
async function selfName($: $): Promise<string | undefined> {
  const id = await $.session.id()
  const known = ownName((await read($, live))?.sessions ?? [], id)
  if (known) return known
  await probe($)
  return ownName((await read($, live))?.sessions ?? [], id)
}

// A press of Accept, Deny, Follow-up, Update, Withdraw or Read: one appended line. The pane sends nothing:
// the deliverer in the orchestrator's session carries the line, at once when that is this session.
async function answerQuestion($: $, file: string, id: string, answer: BoardAnswerKind) {
  try {
    const path = answersPathOf(await boardPath($, file))
    const me = await selfName($)
    const ts = new Date(await $.clock.now()).toISOString()
    const run = await $.process.run(
      ['python3', '-I', `${$.plugin.root}/hooks/board/answer.py`, path, id, answer, ts, ...(me ? [me] : [])],
      // Longer than answer.py's own waits (the PR's head and the go comment, GH_TIMEOUT_S each, and the
      // board's lock): a kill mid-post would toast a saved answer as lost and could post the comment twice.
      { timeoutMs: 80_000 },
    )
    // Exit 3: the line is saved, but the go comment a skipped Codex finding needs failed to post (answer.py).
    if (run.exitCode === 3) $.ui.toast(`board: ${run.stderr.trim() || `${id}: the go comment on the PR failed`}`)
    // Exit 4: the press did not count (the question was settled before, or its PR has changed); the note says why.
    else if (run.exitCode === 4) $.ui.toast(`board: ${run.stderr.trim() || `${id} is already settled`}`)
    else if (run.exitCode !== 0) throw new Error(run.stderr.trim() || `answer.py exit ${run.exitCode}`)
    await loadAnswers($, file, true)
    if (answer !== 'read' && delivery.isOn) $.clock.after(0, () => void deliverTick($, file))
  } catch (err) {
    $.ui.toast(`board: answer ${id} not saved: ${err instanceof Error ? err.message : String(err)}`)
  }
}

// One probe at a time; a caller that needs its result awaits the one in flight.
let probing: Promise<void> | undefined
function probe($: $): Promise<void> {
  probing ??= probeOnce($).finally(() => {
    probing = undefined
  })
  return probing
}

async function probeOnce($: $) {
  try {
    const argv = ['python3', '-I', `${$.plugin.root}/hooks/board/probe.py`, ...(crewFile ? ['--crew', crewFile] : [])]
    const run = await $.process.run(argv, { timeoutMs: 25_000 })
    const out = JSON.parse(run.stdout || '{}') as { sessions?: LiveView['sessions']; error?: string }
    const next: LiveView = {
      sessions: out.sessions ?? [],
      at: await $.clock.now(),
      error: run.exitCode !== 0 ? `probe exit ${run.exitCode}` : out.error,
    }
    await update($, live, () => next)
  } catch (err) {
    const error = err instanceof Error ? err.message : String(err)
    await update($, live, v => ({ sessions: v?.sessions ?? [], at: v?.at ?? 0, error }))
  }
}

// The header's load line (limits.py runs the crew's board.limits_command). Without a crew no
// process runs: the setting lives in the crew file. A failed run replaces the reading with its error.
let limiting: Promise<void> | undefined
function loadLimits($: $, force = false): Promise<void> {
  limiting ??= limitsOnce($, force).finally(() => {
    limiting = undefined
  })
  return limiting
}

async function limitsOnce($: $, force: boolean) {
  const at = await $.clock.now()
  if (!crewFile) {
    await update($, limits, () => ({ at, off: true }))
    return
  }
  const before = await read($, limits)
  if (!force && before && at - before.at < LIMITS_MS) return
  let next: LimitsView
  try {
    const run = await $.process.run(['python3', '-I', `${$.plugin.root}/hooks/board/limits.py`, '--crew', crewFile], { timeoutMs: LIMITS_WAIT_MS })
    const out = JSON.parse(run.stdout || '{}') as { off?: boolean; load?: LimitsView['load']; error?: string }
    next = out.off ? { at, off: true } : out.load && run.exitCode === 0 ? { at, load: out.load } : { at, error: out.error ?? `limits.py exit ${run.exitCode}` }
  } catch (err) {
    next = { at, error: err instanceof Error ? err.message : String(err) }
  }
  if (next.error && next.error !== before?.error) $.ui.log(`board: limits: ${next.error}`)
  await update($, limits, () => next)
}

// ── The deliverer (deliver.ts) ───────────────────────────────────────────────────────────────────
// Runs in every session from session.start on the floor build and acts only in the one that holds the
// mark (lease.ts): the coordinator (coordinatorFor), else one of the crew's other sessions. Its state
// lives with the module: a restart forgets what waits, and the ledger names again what is still owed.
const FLOOR = '2.1.312'
// A session whose name the live column does not know is probed again at most this often.
const NAME_PROBE_MS = 300_000
// How long a deputy leaves a coordinator that did not take its copy alone, and the pace of the looks for
// an asker that is back.
const COPY_RETRY_MS = 60_000
// How many questions one read of their log asks for: its output stays far below what a process may print.
const LOG_IDS = 40

const delivery = {
  isOn: false,
  isBusy: false,
  nameAt: Number.NEGATIVE_INFINITY,
  // Prompts submitted and not yet seen stored, oldest first; the keys an asker send holds while it runs.
  awaiting: [] as Awaiting[],
  sending: new Set<string>(),
  // The main loop's turns: when the running one started, when the last one ended.
  runningSince: undefined as number | undefined,
  lastEndedAt: undefined as number | undefined,
  // When this session first saw no mark; whether the engine gave it no way to send, and whether it is out
  // for that (only once no prompt of its own waits); when a deputy first saw a line, per line;
  // when a deputy may try the coordinator again, per key.
  unmarkedSince: undefined as number | undefined,
  isMute: false,
  isOut: false,
  retryAt: new Map<string, number>(),
  seenAt: new Map<string, number>(),
  // When the live column was last asked for an asker that is back, and whether its answer is in.
  lateAt: Number.NEGATIVE_INFINITY,
  isLateReady: false,
  // Of a question off the board, by its id: whether its answer went to the asker directly (`answer_to`).
  wasDirect: new Map<string, boolean>(),
}

const isoOf = (ms: number) => new Date(ms).toISOString()
const isInFlight = (key: string) => delivery.sending.has(key) || delivery.awaiting.some(a => a.key === key)

// The awaiting prompts one stored row confirms: taken out at once, so no check counts them lost.
function takeStored(content: readonly { type: string; text?: string }[]): Awaiting[] {
  const hits = storedHits(delivery.awaiting, content)
  const taken = hits.map(i => delivery.awaiting[i]!)
  delivery.awaiting = delivery.awaiting.filter((_, i) => !hits.includes(i))
  return taken
}

async function readText($: $, path: string): Promise<string | undefined> {
  if (!(await $.fs.exists(path))) return undefined
  return String(await $.fs.read(path))
}

// One write through deliveries.py (O_APPEND); a failure is logged and the rows count as unwritten.
async function appendRows($: $, path: string, rows: readonly (BoardDelivery | { epoch: string })[]): Promise<boolean> {
  try {
    const run = await $.process.run(
      ['python3', '-I', `${$.plugin.root}/hooks/board/deliveries.py`, 'append', path, ...rows.map(r => JSON.stringify(r))],
      { timeoutMs: 10_000 },
    )
    if (run.exitCode === 0) return true
    $.ui.log(`board: ledger ${path}: ${run.stderr.trim() || `deliveries.py exit ${run.exitCode}`}`)
  } catch (err) {
    $.ui.log(`board: ledger ${path}: ${err instanceof Error ? err.message : String(err)}`)
  }
  return false
}

type Deliverer = {
  board: NonNullable<BoardView['board']>
  id: string
  name: string
  coordinator: string
  // 0 is the coordinator, then the crew's other sessions in the order they step in.
  place: number
  boardPath: string
  ledgerPath: string
  answersPath: string
}

// This session as one that may deliver: undefined in a worker's, in one of another crew, and in one that
// cannot send.
async function delivererOf($: $, file: string): Promise<Deliverer | undefined> {
  if (delivery.isOut) return undefined
  await loadBoard($, file)
  const v = await read($, view)
  const board = v?.board
  const coordinator = coordinatorFor(board)
  if (!board || !coordinator || !v?.path) return undefined
  const id = await $.session.id()
  let me = ownName((await read($, live))?.sessions ?? [], id)
  const now = await $.clock.now()
  if (!me && now - delivery.nameAt >= NAME_PROBE_MS) {
    delivery.nameAt = now
    await probe($)
    me = ownName((await read($, live))?.sessions ?? [], id)
  }
  if (!me) return undefined
  const place = [coordinator, ...deputiesOf(coordinator)].indexOf(me)
  if (place < 0) return undefined
  return { board, id, name: me, coordinator, place, boardPath: v.path, ledgerPath: deliveriesPathOf(v.path), answersPath: answersPathOf(v.path) }
}

// deliveries.py `mark` under the board's lock; false when another session holds it, or on a failure.
async function moveMark($: $, c: Deliverer, verb: 'take' | 'drop'): Promise<boolean> {
  try {
    const run = await $.process.run(['python3', '-I', `${$.plugin.root}/hooks/board/deliveries.py`, 'mark', verb, c.boardPath, c.id], { timeoutMs: 15_000 })
    if (run.exitCode === 0) return true
    if (run.exitCode !== 3) $.ui.log(`board: mark: ${run.stderr.trim() || `deliveries.py exit ${run.exitCode}`}`)
  } catch (err) {
    $.ui.log(`board: mark: ${err instanceof Error ? err.message : String(err)}`)
  }
  return false
}

// Whether this session delivers in this tick, taking, renewing or handing back the mark on the way.
async function holdsMark($: $, c: Deliverer): Promise<boolean> {
  const text = await readText($, markPathOf(c.ledgerPath))
  const now = await $.clock.now()
  const mark = markOf(text, now)
  if (delivery.isMute && !delivery.awaiting.length) {
    delivery.isOut = true
    if (isHeldBy(mark, c.id, now)) await moveMark($, c, 'drop')
    return false
  }
  delivery.unmarkedSince = mark ? undefined : (delivery.unmarkedSince ?? now)
  const step = nextStep(mark, { id: c.id, place: c.place, unmarkedSince: delivery.unmarkedSince ?? now }, now)
  if (step === 'wait' || step === 'deliver') return step === 'deliver'
  // What this session still waits to see stored would be sent again by the next holder.
  if (step === 'giveBack' && !delivery.awaiting.length) {
    await moveMark($, c, 'drop')
    return false
  }
  return moveMark($, c, 'take')
}

// The last look before a send: the mark is still this session's and no verdict on the key was written
// meanwhile. A session that stalled past its mark finds here that another one has taken over.
async function maySend($: $, ledgerPath: string, key: string): Promise<boolean> {
  const text = await readText($, markPathOf(ledgerPath))
  const now = await $.clock.now()
  if (!isHeldBy(markOf(text, now), await $.session.id(), now)) return false
  return !isFinal(ledgerState((await readText($, ledgerPath)) ?? '').rows[key])
}

// Submits a prompt to this session and waits for its row; registered first, as the row may be stored
// before the submit resolves.
async function submitAwaited($: $, ledgerPath: string, d: Delivery, text: string, tries: number) {
  const key = keyOf(d.line.id, d.line.ts, d.role)
  const seen = (await transcript($))?.length
  delivery.awaiting.push({ key, delivery: d, text, ledgerPath, submittedAt: await $.clock.now(), tries, ...(seen === undefined ? {} : { seen }) })
  try {
    await $.prompt.submit({ text, asUser: true })
  } catch (err) {
    $.ui.log(`board: prompt for ${d.line.id} not submitted: ${err instanceof Error ? err.message : String(err)}`)
  }
}

// One recipient of one line: this session by prompt, any other by peer message; a refusal is a row, and
// the asker's is answered with the routing line to the coordinator.
async function deliverOne($: $, c: Deliverer, d: Delivery) {
  const key = keyOf(d.line.id, d.line.ts, d.role)
  if (delivery.isMute || isInFlight(key) || !(await maySend($, c.ledgerPath, key))) return
  const text = textOf(d, c.board.answerPrompts)
  if (d.sessionId ? d.sessionId === c.id : d.to === c.name) return submitAwaited($, c.ledgerPath, d, text, 1)
  // From a deputy the coordinator's copy is a message, and only its delivery is a verdict.
  const isCopy = d.role === 'coordinator' || d.role === 'route'
  if (isCopy && (delivery.retryAt.get(key) ?? 0) > (await $.clock.now())) return
  delivery.sending.add(key)
  try {
    let sent: { isDelivered: boolean; reason?: string }
    try {
      sent = await $.session.send({ to: d.sessionId ? { sessionId: d.sessionId } : d.to, text })
      // Two sessions of the asker's name: the question's `asker_id` says which one asked.
      const sessionId = d.role === 'asker' ? c.board.queue.find(q => q.id === d.line.id)?.asker_id : undefined
      if (!sent.isDelivered && sessionId && /agents are named/.test(sent.reason ?? '')) {
        sent = await $.session.send({ to: { sessionId }, text })
      }
    } catch (err) {
      sent = { isDelivered: false, reason: err instanceof Error ? err.message : String(err) }
    }
    const now = await $.clock.now()
    if (!sent.isDelivered && cannotSend(sent.reason) && deputiesOf(c.coordinator).length) {
      // The mark goes back at once, or once no prompt of this session waits: the ledger says nothing of
      // one that does, and the next holder would send it again.
      delivery.isMute = true
      $.ui.log(`board: this session cannot send, the answers go out through another one: ${sent.reason}`)
      await holdsMark($, c)
      return
    }
    if (isCopy && !sent.isDelivered) {
      const isFirst = !delivery.retryAt.has(key)
      delivery.retryAt.set(key, now + COPY_RETRY_MS)
      if (isFirst) await appendRows($, c.ledgerPath, [rowOf(d, isoOf(now), false, NOT_RUNNING)])
      return
    }
    // Away again: no row, the next look finds it or not.
    if (d.role === 'asker_late' && !sent.isDelivered && isLateRetry(sent.reason)) return
    const row = rowOf(d, isoOf(now), sent.isDelivered, sent.isDelivered ? undefined : sent.reason || 'not delivered')
    if (!(await appendRows($, c.ledgerPath, [row])) || row.delivered || d.role === 'owner' || d.role === 'asker_late') return
    // A refused asker with a starter waits for the starter's turn (pendingLines) before any route.
    if (d.role === 'asker' && d.hasStarter) return
    await deliverOne($, c, { role: 'route', to: c.coordinator, line: d.line, about: row })
  } finally {
    delivery.sending.delete(key)
  }
}

// A prompt counted lost: submitted once more with a `resubmitted` row, or after the second time a
// refusal row and a toast in this session. Without the mark it is the new holder's to send.
async function settleMissed($: $, a: Awaiting) {
  if (!(await maySend($, a.ledgerPath, a.key))) return
  const now = await $.clock.now()
  if (a.tries < 2) {
    if (await appendRows($, a.ledgerPath, [rowOf(a.delivery, isoOf(now), false, RESUBMITTED)])) {
      await submitAwaited($, a.ledgerPath, a.delivery, a.text, a.tries + 1)
    }
    return
  }
  const reason = 'not stored after a resubmit'
  await appendRows($, a.ledgerPath, [rowOf(a.delivery, isoOf(now), false, reason)])
  $.ui.toast(`board: ${a.delivery.line.id} did not reach this session (${reason})`)
}

// The session's transcript, undefined when the engine gives none.
async function transcript($: $): Promise<Seen[] | undefined> {
  try {
    return (await $.session.messages()).map(m => ({ role: m.role, text: m.text }))
  } catch {
    return undefined
  }
}

// A prompt the turn clock counts lost is checked against the transcript first (deliver.ts
// transcriptVerdict): stored means delivered, a busy session keeps waiting from now.
async function checkAwaiting($: $) {
  const now = await $.clock.now()
  const missed = delivery.awaiting.filter(a => isMissed(a, now, delivery))
  if (!missed.length) return
  delivery.awaiting = delivery.awaiting.filter(a => !missed.includes(a))
  const messages = await transcript($)
  for (const a of missed) {
    const verdict = transcriptVerdict(a, messages, now)
    if (verdict === 'stored') await recordStored($, a)
    else if (verdict === 'busy') delivery.awaiting.push({ ...a, submittedAt: now, seen: messages!.length, firstAt: a.firstAt ?? a.submittedAt })
    else await settleMissed($, a)
  }
}

async function recordStored($: $, a: Awaiting) {
  await appendRows($, a.ledgerPath, [rowOf(a.delivery, isoOf(await $.clock.now()), true)])
}

// One pass: the epoch on a first start, then every recipient the ledger still owes, then the waits.
async function deliverTick($: $, file: string) {
  if (delivery.isBusy) return
  delivery.isBusy = true
  try {
    const c = await delivererOf($, file)
    if (!c || !(await holdsMark($, c))) return
    const ledger: Ledger = ledgerState((await readText($, c.ledgerPath)) ?? '')
    if (!ledger.epoch) {
      // A first start (or a ledger with no start row): nothing older than now is ever sent.
      await appendRows($, c.ledgerPath, [{ epoch: isoOf(await $.clock.now()) }])
      return
    }
    const lines = answerLines((await readText($, c.answersPath)) ?? '').map(l => {
      const q = c.board.queue.find(x => x.id === l.id)
      return {
        ...l,
        ...(!l.ask && q?.ask ? { ask: q.ask } : {}),
        ...(!l.recommendation && q?.recommendation ? { recommendation: q.recommendation } : {}),
      }
    })
    const sessions = (await read($, live))?.sessions ?? []
    const askerOf = (id: string) => askerName(c.board.queue.find(q => q.id === id), sessions)
    const ownerOf = (id: string) => c.board.queue.find(q => q.id === id)?.owner ?? undefined
    const windowOf = (name: string | null | undefined) => (name ? c.board.sessions.find(s => s.name === name)?.cwd ?? undefined : undefined)
    const routeOf = (id: string) => {
      const q = c.board.queue.find(x => x.id === id)
      if (q?.answer_to !== 'asker') return undefined
      const [askerWindow, starterWindow] = [windowOf(q.session), windowOf(q.starter)]
      return {
        answerTo: 'asker' as const,
        ...(q.starter ? { starter: q.starter } : {}),
        ...(askerWindow ? { askerWindow } : {}),
        ...(starterWindow ? { starterWindow } : {}),
      }
    }
    const acceptOf = (id: string) => {
      const q = c.board.queue.find(x => x.id === id)
      const as = acceptVariantOf(q)
      return as ? { as, ...(q?.pr_url ? { pr: q.pr_url } : {}) } : undefined
    }
    const now = await $.clock.now()
    const taken = offBoardTaken(lines, ledger, id => c.board.queue.some(q => q.id === id))
    await learnDirect($, c.boardPath, taken.map(l => l.id))
    // Not known, as the log could not be read: nobody is sent a copy that may not be owed.
    const settled = new Set(taken.filter(l => delivery.wasDirect.get(l.id) ?? true))
    const owedBy = (l: Ledger) => pendingLines(lines, l, c.coordinator, askerOf, ownerOf, now, acceptOf, routeOf, settled)
    for (const d of owedBy(ledger)) {
      const line = keyOf(d.line.id, d.line.ts, '')
      delivery.seenAt.set(line, firstSeen(delivery.seenAt.get(line), now))
      if (c.place === 0 || now - delivery.seenAt.get(line)! >= DEPUTY_WAITS_MS) await deliverOne($, c, d)
    }
    await deliverLate($, c, lines, ledger, owedBy)
    await checkAwaiting($)
  } catch (err) {
    $.ui.log(`board: delivery: ${err instanceof Error ? err.message : String(err)}`)
  } finally {
    delivery.isBusy = false
  }
}

// The askers that were away when their answer came and run again (deliver.ts lateLines). Only a fresh
// listing tells, so while an answer waits for its asker one is asked for per COPY_RETRY_MS; the tick after
// it came does the sending, and no other answer waits for the listing.
async function deliverLate($: $, c: Deliverer, lines: readonly AnswerLine[], before: Ledger, owedBy: (ledger: Ledger) => Delivery[]) {
  const now = await $.clock.now()
  if (!missedLines(lines, before, now).length) return
  if (!delivery.isLateReady) {
    if (now - delivery.lateAt < COPY_RETRY_MS) return
    delivery.lateAt = now
    void probe($).then(() => {
      delivery.isLateReady = true
    })
    return
  }
  delivery.isLateReady = false
  const listed = await read($, live)
  if (!listed || listed.error) return
  // Read again: this tick's own sends are in it.
  const ledger = ledgerState((await readText($, c.ledgerPath)) ?? '')
  const missed = missedLines(lines, ledger, now)
  const ids = missed.map(line => line.id)
  const own = await questionLines($, c.boardPath, ids)
  if (own === undefined) return
  // A later question about the same PR stands under an id of its own.
  const urls = ids.flatMap(id => askedQuestion(id, c.board.queue, own)?.pr_url ?? [])
  const log = urls.length ? await questionLines($, c.boardPath, [...ids, ...urls]) : own
  if (log === undefined) return
  const members = crewBoard ? crewDeliverers : []
  const questionOf = (id: string) => askedQuestion(id, c.board.queue, log)
  for (const d of lateLines(missed, ledger, questionOf, listed.sessions, members, owedBy(ledger))) await deliverOne($, c, d)
}

// Reads once per id from its `posted` line how a question that has left the board was asked.
async function learnDirect($: $, boardPath: string, ids: readonly string[]) {
  const unknown = [...new Set(ids)].filter(id => !delivery.wasDirect.has(id))
  for (let i = 0; i < unknown.length; i += LOG_IDS) {
    const some = unknown.slice(i, i + LOG_IDS)
    const log = await questionLines($, boardPath, some)
    if (log === undefined) return
    for (const id of some) delivery.wasDirect.set(id, askedQuestion(id, [], log)?.answer_to === 'asker')
  }
}

// The lines of board-questions.jsonl that hold one of these values; the log only grows, so grep reads it. Undefined
// when it cannot be read: then nobody knows whether a question was withdrawn.
async function questionLines($: $, boardPath: string, values: readonly string[]): Promise<string | undefined> {
  const path = boardPath.replace(/\.json$/, '-questions.jsonl')
  try {
    if (!(await $.fs.exists(path))) return ''
    const run = await $.process.run(['grep', '-F', ...values.flatMap(v => ['-e', JSON.stringify(v)]), '--', path], { timeoutMs: 10_000 })
    if (run.exitCode <= 1 && !run.isStdoutTruncated) return run.stdout
    $.ui.log(`board: ${path}: ${run.stderr.trim() || `grep exit ${run.exitCode}`}`)
  } catch (err) {
    $.ui.log(`board: ${path}: ${err instanceof Error ? err.message : String(err)}`)
  }
  return undefined
}

// A held notice for one of our asker messages: that row turns `held`, and the next pass gives the answer
// to the asker's starter, else the coordinator its routing line (deliver.ts pendingLines); a late one only ends.
async function heldNotice($: $, file: string, text: string) {
  const c = await delivererOf($, file)
  if (!c) return
  const ledger = ledgerState((await readText($, c.ledgerPath)) ?? '')
  const hit = noticeMatches(text, ledger)
  const line = hit && answerLines((await readText($, c.answersPath)) ?? '').find(l => l.id === hit.id && l.ts === hit.answer_ts)
  if (!hit || !line) return
  const row: BoardDelivery = { ...hit, ts: isoOf(await $.clock.now()), delivered: false, reason: 'held' }
  if (await appendRows($, c.ledgerPath, [row])) $.clock.after(0, () => void deliverTick($, file))
}

// The engine's version against the floor: below it (or unreadable) a toast and a log line, no deliverer.
async function startDelivery($: $, file: string) {
  let version: string | undefined
  try {
    const v = await $.session.version()
    version = v.base ?? v.version
  } catch {
    version = undefined
  }
  if (!versionAtLeast(version, FLOOR)) {
    const line = `board: delivery needs Claude Code ≥ ${FLOOR}, this is ${version ?? 'an older build'}`
    $.ui.log(line)
    $.ui.toast(line)
    return
  }
  delivery.isOn = true
  $.clock.after(0, () => void deliverTick($, file))
  $.clock.every(WATCH_MS, () => void deliverTick($, file))
}

const fetchedAt = new Map<string, number>()
let isLoadingWork = false
let pendingWork: Set<string> | undefined
// A Refresh pressed while a load runs keeps its fetch for the re-run.
let pendingFresh = false

const textLines = (out: string) => out.split('\n').map(l => l.trim()).filter(Boolean)

// The trees of the boxes in one repo: one fetch (none when the last is younger than the refresh), one
// grep over every plan file on the default branch, the stories' PRs, and branches only for a story
// without a PR.
async function deriveWork($: $, cwd: string, keySets: string[][], fresh: boolean): Promise<WorkNode[][]> {
  const now = await $.clock.now()
  const last = fetchedAt.get(cwd)
  if (fresh || last === undefined || now - last >= WORK_MS - 5_000) {
    await git($, cwd, ['fetch', 'origin', '--quiet'], 60_000)
    fetchedAt.set(cwd, now)
  }
  const base = await defaultBranch($, cwd)
  const files = parsePlanFiles(await git($, cwd, planGrep(base, ALL_PLANS)))
  const storyKeys = storiesInScope([...new Set(keySets.flat())], files)
  const prs = storyKeys.length ? await loadPrs($, cwd, storyKeys) : []
  const bare = storyKeys.filter(k => !prs.some(pr => matchesKey(pr.headRefName, k) || matchesKey(pr.title, k)))
  const refs = bare.length ? textLines(await git($, cwd, ['for-each-ref', '--format=%(refname:short)', 'refs/heads', 'refs/remotes/origin'])) : []
  const phases: Record<string, FlowPhase> = {}
  for (const key of storyKeys) {
    const ahead: string[] = []
    for (const ref of bare.includes(key) ? refs.filter(r => matchesKey(r, key) && r !== 'origin/HEAD') : []) {
      if (Number((await git($, cwd, ['rev-list', '--count', `${base}..${ref}`])).trim()) > 0) ahead.push(ref)
    }
    phases[key] = storyPhase(key, files.find(f => f.kind === 'story' && storyKey(f) === key), prs, ahead)
  }
  return keySets.map(keys => buildWork(keys, files, phases))
}

// Derives the trees of the open boxes (or of `names`), grouped by the repo their master runs in. A
// box whose master carries `work` on the board needs nothing; one without `cwd` says so.
async function loadWork($: $, names?: string[], fresh = false) {
  if (isLoadingWork) {
    pendingWork ??= new Set()
    for (const n of names ?? (await read($, workOpen))) pendingWork.add(n)
    pendingFresh ||= fresh
    return
  }
  isLoadingWork = true
  try {
    const board = (await read($, view))?.board
    const wanted = names ?? (await read($, workOpen))
    if (!board || !wanted.length) return
    const byRepo = new Map<string, SessionGroup[]>()
    const noCwd: string[] = []
    for (const g of groupSessions(board.sessions)) {
      if (!g.head || !wanted.includes(g.head.name) || workOf(g.head.work) || !groupKeys(g).length) continue
      if (!g.head.cwd) noCwd.push(g.head.name)
      else byRepo.set(g.head.cwd, [...(byRepo.get(g.head.cwd) ?? []), g])
    }
    const at = await $.clock.now()
    const set = (name: string, next: (was: BoardWork | undefined) => BoardWork) =>
      update($, work, v => ({ ...(v ?? {}), [name]: next(v?.[name]) }))
    for (const name of noCwd) await set(name, () => ({ nodes: [], at, error: 'no cwd on the board' }))
    for (const [cwd, groups] of byRepo) {
      for (const g of groups) await set(g.head!.name, was => ({ nodes: was?.nodes ?? [], at: was?.at ?? 0, isLoading: true }))
      try {
        const trees = await deriveWork($, cwd, groups.map(groupKeys), fresh)
        const done = await $.clock.now()
        for (const [i, g] of groups.entries()) await set(g.head!.name, () => ({ nodes: trees[i] ?? [], at: done }))
      } catch (err) {
        const error = err instanceof Error ? err.message : String(err)
        $.ui.log(`board: work tree in ${cwd}: ${error}`)
        for (const g of groups) await set(g.head!.name, was => ({ nodes: was?.nodes ?? [], at: was?.at ?? 0, error }))
      }
    }
  } finally {
    isLoadingWork = false
    const next = pendingWork
    const nextFresh = pendingFresh
    pendingWork = undefined
    pendingFresh = false
    if (next?.size) $.clock.after(0, () => void loadWork($, [...next], nextFresh))
  }
}

// A press of a box's Work toggle; opening a box whose tree is missing or older than the refresh derives it.
async function toggleWork($: $, name: string) {
  const open = await read($, workOpen)
  const isOpening = !open.includes(name)
  await update($, workOpen, () => (isOpening ? [...open, name] : open.filter(n => n !== name)))
  if (!isOpening) return
  const was = (await read($, work))?.[name]
  if (!was || was.error || (await $.clock.now()) - was.at >= WORK_MS) $.clock.after(0, () => void loadWork($, [name]))
}

// The board this session shows: in a repo with a crew, the board `board.py path` resolves for it (the
// crew's board.file, else board.json in its state_dir; resolved once at session start, crewBoardOf);
// without a crew the option boardFile, else the default. pluginConfigs reach a plugin only from user or
// managed settings, so a crew names its board in its crew file, and the option never beats it (two crews, AC5).
let crewBoard: string | undefined
// The crew file of the session's repo (crew.py path, once at session start): the live column lists only
// this crew's sessions (probe.py --crew), so the deliverer's name match never reaches another crew.
let crewFile: string | undefined
// The crew's sessions that deliver on this machine, in the order they step in (crew.py deliverer, once at
// session start). The first is the coordinator when the board's `updated_by` is empty (a board.py write
// never sets that field), and all count only on the crew's own board: a crewless fallback board keeps one
// deliverer, the session `updated_by` names.
let crewDeliverers: readonly string[] = []
const coordinatorFor = (board: { updatedBy?: string } | undefined) => board?.updatedBy || (crewBoard ? crewDeliverers[0] : undefined)
const deputiesOf = (coordinator: string) => (crewBoard ? crewDeliverers.filter(name => name !== coordinator) : [])
const fileOf = (options: PluginOptions) => crewBoard ?? option(options, 'boardFile') ?? DEFAULT_FILE

// One absolute path printed by a plugin script, else undefined.
async function pathFrom($: $, argv: string[]): Promise<string | undefined> {
  try {
    const run = await $.process.run(argv, { timeoutMs: 10_000 })
    const out = run.stdout.trim()
    return run.exitCode === 0 && out.startsWith('/') && !out.includes('\n') ? out : undefined
  } catch {
    return undefined
  }
}

// crew.py path prints the crew file in force for the session's directory and exits 1 without one.
async function crewFileOf($: $): Promise<string | undefined> {
  return pathFrom($, ['python3', '-I', `${$.plugin.root}/scripts/crew.py`, 'path'])
}

// board.py path prints the board a verb without --board writes, the crew's resolved board.
async function crewBoardOf($: $): Promise<string | undefined> {
  if (!crewFile) return undefined
  return pathFrom($, ['python3', '-I', `${$.plugin.root}/scripts/board.py`, 'path'])
}

// crew.py deliverer prints one name per line and exits 1 without one.
async function crewDeliverersOf($: $): Promise<string[]> {
  try {
    const run = await $.process.run(['python3', '-I', `${$.plugin.root}/scripts/crew.py`, 'deliverer'], { timeoutMs: 10_000 })
    return run.exitCode === 0 ? textLines(run.stdout) : []
  } catch {
    return []
  }
}

function refreshAll($: $, file: string) {
  $.clock.after(0, () => {
    void loadBoard($, file, true)
    void loadAnswers($, file, true)
    void loadDeliveries($, file, true)
    void loadCompanions($, true)
    void probe($).then(() => markStale($, file))
    void loadLimits($, true)
    void loadWork($, undefined, true)
  })
}

// Refresh also asks the coordinator to rebuild the board: one `rebuild` answer line, which the deliverer
// carries like an answer (by prompt in the coordinator's own session, at once when that is this one).
// None while an earlier request is still owed (deliver.ts rebuildWaits).
async function askRebuild($: $, file: string) {
  try {
    await loadBoard($, file, true)
    const v = await read($, view)
    // Without a coordinator the pane already says so in red; nobody would carry the line.
    if (!coordinatorFor(v?.board) || !v?.path) return
    const lines = answerLines((await readText($, answersPathOf(v.path))) ?? '')
    const ledger = ledgerState((await readText($, deliveriesPathOf(v.path))) ?? '')
    if (rebuildWaits(lines, ledger, await $.clock.now())) return
    await answerQuestion($, file, REBUILD_ID, 'rebuild')
  } catch (err) {
    $.ui.log(`board: rebuild request: ${err instanceof Error ? err.message : String(err)}`)
  }
}

function refreshPressed($: $, file: string) {
  refreshAll($, file)
  $.clock.after(0, () => void askRebuild($, file))
}

// /board's work, also the flow pane's Board button: a plugin's own $.command.run does not reach its own hook.
// The Flow pane opens first as the Board's neighbour tab, so the Board lands in front; a Flow pane
// that fails to open never keeps the Board shut. The Flow pane's own Board button passes
// withFlow false, so the keys that pane shows stay.
export async function openBoard($: $, options: PluginOptions, withFlow = true): Promise<string> {
  if (withFlow) {
    try {
      await openFlow($, '')
    } catch {
      // the Board opens alone
    }
  }
  await update($, isOpen, () => true)
  const opened = await $.ui.open({ id: PANE, title: 'Board' })
  refreshAll($, fileOf(options))
  return opened.isPlaced ? 'Board pane opened.' : `Board pane waits undrawn: ${opened.reason}`
}

// Run from the module's one session.start hook (hooks/register.ts); everything it reaches with $
// is a function declaration, the only form the engine follows past an import.
export async function startBoard($: $, options: PluginOptions) {
  crewFile = await crewFileOf($)
  crewBoard = await crewBoardOf($)
  crewDeliverers = await crewDeliverersOf($)
  const file = fileOf(options)
  await $.command.register({ name: 'board', description: 'Workspace board: who works on what and what waits for the owner' })
  // The deliverer runs from here, pane or not; the pane's own timers read only once /board was opened.
  await startDelivery($, file)
  $.clock.every(WATCH_MS, () => {
    void read($, isOpen).then(open => {
      if (!open) return
      void loadBoard($, file)
      void loadAnswers($, file)
      void loadDeliveries($, file)
      void loadCompanions($)
    })
  })
  $.clock.every(REFRESH_MS, () => {
    void read($, isOpen).then(open => {
      if (!open) return
      void loadBoard($, file, true)
      void loadAnswers($, file, true)
      void loadDeliveries($, file, true)
      void loadCompanions($, true)
      void probe($).then(() => markStale($, file))
      void loadLimits($)
    })
  })
  $.clock.every(WORK_MS, () => {
    void read($, isOpen).then(open => {
      if (open) void loadWork($)
    })
  })
  if (await read($, isOpen)) void $.ui.open({ id: PANE, title: 'Board' })
  else if (await autoOpens($, options)) await openBoard($, options)
}

// Option boardAutoOpen: `on` opens /board in every session, `orchestrator` only in the session whose
// pin holds the crew's coordinator role (crew.py is-role reads the session's environment), else off;
// a session started by `wclaude --start` (WE_START=1) checks like `orchestrator`.
async function autoOpens($: $, options: PluginOptions): Promise<boolean> {
  const mode = option(options, 'boardAutoOpen')
  if (mode === 'on') return true
  // `wclaude --start` sets WE_START=1: the coordinator it starts opens the board whatever the option.
  const started = (await $.env.get('WE_START')) === '1'
  if (mode !== 'orchestrator' && !started) return false
  try {
    const session = await $.session.id()
    const run = await $.process.run(['python3', '-I', `${$.plugin.root}/scripts/crew.py`, 'is-role', 'coordinator', '--session', session], { timeoutMs: 10_000 })
    return run.exitCode === 0
  } catch {
    return false
  }
}

export const registerBoard = (on: On, options: PluginOptions) => {
  const masterProfile = option(options, 'masterProfile')

  on('command.run', { command: 'board' }, async $ => ({ text: await openBoard($, options) }))

  // The deliverer's carriers: a stored user row confirms a submitted prompt, a held notice refuses an
  // asker message, and the main loop's turns time a prompt that never shows.
  on('session.append', async ($, e, next) => {
    const stored = await next(e)
    if (delivery.awaiting.length && e.agentId === undefined && e.message.type === 'user') {
      for (const hit of takeStored(e.message.content)) $.clock.after(0, () => void recordStored($, hit))
    }
    return stored
  }).catch(($, e, next) => next(e))
  on('session.receive', ($, e, next) => {
    if (delivery.isOn && e.text.includes(NOTICE)) $.clock.after(0, () => void heldNotice($, fileOf(options), e.text))
    return next(e)
  }).catch(($, e, next) => next(e))
  on('turn.start', async ($, e, next) => {
    if (delivery.isOn && e.agentId === undefined) {
      delivery.runningSince = await $.clock.now()
    }
    return next(e)
  })
  on('turn.complete', async ($, e, next) => {
    if (delivery.isOn && e.agentId === undefined) {
      delivery.runningSince = undefined
      delivery.lastEndedAt = await $.clock.now()
      if (delivery.awaiting.length) $.clock.after(0, () => void checkAwaiting($))
    }
    return next(e)
  })

  on('ui.render', { component: 'Pane', requestId: PANE }, async ($, e) => {
    const { Box, Text, Button } = $.ui.resolve(e)
    const v = await read($, view)
    const l = await read($, live)
    const limitsView = await read($, limits)
    const given = (await read($, answers))?.byId ?? {}
    const deliveriesView = await read($, deliveries)
    const ledgerRows = deliveriesView?.rows ?? {}
    const weside = await read($, companions)
    const theirs = weside?.doc
    const restOpen = await read($, isRestOpen)
    const notesOpen = await read($, isNotesOpen)
    const logOpen = await read($, isLogOpen)
    const opened = await read($, workOpen)
    const trees = (await read($, work)) ?? {}
    const now = await $.clock.now()
    const width = Math.max(30, e.props.bodyColumns ?? e.viewport?.columns ?? 80)
    // Inside a frame: the border and one column of padding on each side.
    const inner = width - 4

    const file = fileOf(options)
    if (!v) return <Text dimColor>{`reading ${file} …`}</Text>

    const board = v.board
    const stuck = stuckAnswers(given, ledgerRows, deliveriesView?.epoch, now)
    const broken = brokenDelivery(ledgerRows)
    const fresh = freshness(board?.updated, now)
    const freshColor = fresh?.level === 'stale' ? 'error' : fresh?.level === 'warn' ? 'warning' : undefined
    const sessions = board?.sessions ?? []
    const liveMap = l ? liveByName(l.sessions) : undefined
    const majority = l ? majorityMode(l.sessions) : undefined
    const onBoard = new Set(sessions.map(s => s.name))
    const offBoard = l ? [...new Set(l.sessions.map(s => s.name).filter((n): n is string => !!n && !onBoard.has(n)))] : []

    // Segments packed into lines no wider than `room`; a segment wider than the room is clipped.
    const textLine = (line: Part[][], room: number, key: string, sep = '  ') => (
      <Text key={key}>
        {line.flatMap((seg, j) => {
          let left = room - (j ? sep.length : 0)
          return [
            ...(j ? [<Text key={`${j}-gap`} dimColor>{sep}</Text>] : []),
            ...seg.map((p, k) => {
              const text = clip(p.text, Math.max(0, left))
              left -= text.length
              return <Text key={`${j}-${k}`} color={p.color} bold={p.bold} dimColor={p.dim}>{text}</Text>
            }),
          ]
        })}
      </Text>
    )
    const lines = (segs: Part[][], room: number, key: string, sep = '  ') =>
      pack(segs.filter(seg => widthOf(seg) > 0), widthOf, room, sep.length).map((line, i) => textLine(line, room, `${key}-${i}`, sep))

    const frame = (key: string, color: string | undefined, children: RenderChildren[]) => (
      <Box key={key} flexDirection="column" borderStyle="round" borderColor={color} paddingX={1}>{children}</Box>
    )

    // An Accept or Deny strikes the card at once: dim, the question struck through, no buttons, the
    // stamp and the delivery line kept, below the open ones for STRUCK_SHOWN_MS, longer while its
    // answer is undelivered (waitingQueue).
    const queueCard = (q: BoardQueueItem, i: number) => {
      const days = ageDays(q.since ?? undefined, now)
      const last = q.id ? shownAnswer(given[q.id], board?.updated) : undefined
      const struck = isClosed(last)
      const delivered = deliveryLine(last, ledgerRows, coordinatorFor(board))
      const press = (answer: BoardAnswerKind) => () => {
        if (q.id) void answerQuestion($, file, q.id, answer)
      }
      const head: Part[][] = [
        q.id ? [{ text: q.id, bold: !struck, dim: struck }] : [],
        days !== undefined
          ? [{ text: days === 0 ? 'today' : `${days} d`, color: struck ? undefined : days >= 7 ? 'error' : days >= 2 ? 'warning' : undefined, bold: !struck && days >= 2, dim: struck }]
          : [],
        q.session ? [{ text: q.session, dim: struck }] : [],
        q.key ? [{ text: q.key, dim: true }] : [],
      ]
      // A one-way merge waits for the owner's go: the PR link, and Accept as Go (the asking session arms
      // with `arm_pr.sh <PR>`; board.py close-merged drops the question once the PR merged).
      const handMerge = q.one_way && q.pr_url ? `merge go (${q.one_way}): ${q.pr_url}` : undefined
      // A question sent to a human on another machine (board.py ask --to): its answer comes from the ticket, so
      // the local human only withdraws it.
      const remote = q.to ? `waiting on ${q.to_name || q.to}${q.label ? ` (label ${q.label})` : ''}` : undefined
      const acceptLabel = handMerge ? 'Go' : q.kind === 'task' ? 'Taken' : 'Accept'
      const buttons = q.id && !struck
        ? remote
          ? [{ key: `withdraw-${q.id}`, label: 'Withdraw', on: press('withdraw') }]
          : [
              ...(q.recommendation ? [{ key: `accept-${q.id}`, label: acceptLabel, on: press('accept') }] : []),
              { key: `deny-${q.id}`, label: 'Deny', on: press('deny') },
              { key: `followup-${q.id}`, label: 'Follow-up', on: press('followup') },
              { key: `update-${q.id}`, label: 'Update', on: press('update') },
            ]
        : []
      const answered = last
        ? `✓ ${q.kind === 'task' && last.answer === 'accept' ? 'taken' : ANSWER[last.answer].label} ${last.ts.slice(11, 16)} UTC${last.through ? ` (in weside, through ${last.through})` : last.session ? ` (${last.session})` : ''}`
        : undefined
      // Buttons and the last answer share a row while they fit; the answer moves under them when not.
      const row = [...buttons.map(b => ({ ...b, width: b.label.length + 4 })), ...(answered ? [{ key: 'answered', label: answered, width: answered.length }] : [])]
      return (
        <Box key={`q-${q.id ?? i}`} flexDirection="column" marginTop={i ? 1 : 0}>
          {lines(head, inner, `q-${i}-head`)}
          {q.ask && <Text dimColor={struck} strikethrough={struck}>{q.ask}</Text>}
          {q.source && !struck && <Text dimColor>{clip(`source: ${q.source}`, inner)}</Text>}
          {q.recommendation && !struck && <Text color="suggestion">{`→ ${q.recommendation}`}</Text>}
          {handMerge && !struck && <Text key={`hand-${q.id}`} color="warning">{handMerge}</Text>}
          {remote && !struck && <Text key={`remote-${q.id}`} color="suggestion">{clip(remote, inner)}</Text>}
          {pack(row, r => r.width, inner, 1).map((line, j) => (
            <Box key={`q-${i}-row-${j}`} flexDirection="row" gap={1}>
              {line.map(r =>
                'on' in r ? (
                  <Button key={r.key} label={r.label} onPress={r.on} />
                ) : (
                  <Text key={`answered-${q.id}`} color={last ? ANSWER[last.answer].color : undefined}>{clip(r.label, inner)}</Text>
                ),
              )}
            </Box>
          ))}
          {delivered && (
            <Text key={`delivery-${q.id}`} color={delivered.isDelivered ? 'inactive' : 'warning'}>{clip(delivered.text, inner)}</Text>
          )}
        </Box>
      )
    }

    // A companion's question: the sentences about an answer given here stand right above its words. It
    // has no Withdraw, as only its companion takes it back, and an answer that waits to be sent stays.
    const companionCard = (q: CompanionQuestion, i: number) => {
      const buttons = q.closed
        ? []
        : ([...(q.recommendation ? [['accept', 'Accept']] : []), ['deny', 'Deny'], ['followup', 'Follow-up'], ['update', 'Update']] as ['accept' | 'deny' | 'followup' | 'update', string][])
      const head: Part[][] = [
        [{ text: q.id, bold: true }],
        q.urgent ? [{ text: 'urgent', color: 'error', bold: true }] : [],
        q.when ? [{ text: q.when }] : [],
        [{ text: q.by }],
        q.key ? [{ text: q.key, dim: true }] : [],
        q.key_title ? [{ text: q.key_title, dim: true }] : [],
      ]
      // The companion's words: indented and without blank lines, so none of them can pass for a card's head.
      const words = [q.ask, q.recommendation ? `→ ${q.recommendation}` : ''].map(text => text.split('\n').filter(line => line.trim()))
      return (
        <Box key={`c-${q.id}`} flexDirection="column" marginTop={i ? 1 : 0}>
          {lines(head, inner, `c-${q.id}-head`)}
          {q.notices.map((n, j) => <Text key={`notice-${j}`} color="warning">{n}</Text>)}
          <Box key="words" flexDirection="column" paddingLeft={2}>
            {words.flatMap((part, j) => part.map((line, k) => <Text key={`w-${j}-${k}`} color={j ? 'suggestion' : undefined}>{line}</Text>))}
          </Box>
          {pack(buttons, ([, label]) => label.length + 4, inner, 1).map((row, j) => (
            <Box key={`c-${q.id}-row-${j}`} flexDirection="row" gap={1}>
              {row.map(([kind, label]) => <Button key={`${kind}-${q.id}`} label={label} onPress={() => void answerCompanion($, q, kind)} />)}
            </Box>
          ))}
          {q.given && <Text key={`given-${q.id}`}>{q.given}</Text>}
        </Box>
      )
    }

    const ageText = (ts: string | undefined) => {
      const days = ageDays(ts, now)
      return days === undefined ? '' : days === 0 ? 'today' : `${days} d`
    }

    // One news item: Read first so the buttons form a column, then kind glyph and the bold title on up to
    // two lines (cut at the end of the second), its age after the last; the body dimmed and indented
    // under it. No blank line between items.
    const newsItem = (n: BoardNewsItem) => {
      const kind = NEWS[n.kind ?? 'info']
      const age = ageText(n.ts)
      const read = { label: 'Read', width: 8 }
      const room = inner - read.width - 1
      const ageRoom = age ? age.length + 2 : 0
      const title = wrapTitle(n.title, Math.max(8, room - 2 - ageRoom))
      return (
        <Box key={`n-${n.id}`} flexDirection="column">
          <Box flexDirection="row" gap={1}>
            <Button key={`read-${n.id}`} label={read.label} onPress={() => void answerQuestion($, file, n.id, 'read')} />
            <Box flexDirection="column">
              {title.map((line, i) => {
                const parts: Part[] = [
                  ...(i ? [] : [{ text: `${kind.glyph} `, color: kind.color, bold: true }]),
                  { text: line, bold: true },
                  ...(age && i === title.length - 1 ? [{ text: `  ${age}`, dim: true }] : []),
                ]
                // A second line starts under the title's first letter, past the glyph.
                return i ? <Box key={`t-${i}`} paddingLeft={2}>{textLine([parts], room - 2, 't')}</Box> : textLine([parts], room, `t-${i}`)
              })}
            </Box>
          </Box>
          {n.body ? <Box paddingLeft={read.width + 3}><Text dimColor>{n.body}</Text></Box> : null}
        </Box>
      )
    }

    // One log line: kind, title cut to the line, age; no button.
    const logItem = (item: BoardLogItem, i: number) => {
      const age = ageText(item.ts)
      const head: Part[] = [{ text: item.kind ? `${item.kind} ` : '', dim: true }]
      // The fold sits outside a frame, indented by two.
      const line = width - 2
      const room = line - widthOf(head) - (age ? age.length + 2 : 0)
      return textLine([[...head, { text: clip(item.title, Math.max(8, room)) }, ...(age ? [{ text: `  ${age}`, dim: true }] : [])]], line, `l-${i}`)
    }

    const verdictOf = (s: BoardSession) => {
      const one = liveMap?.get(s.name)
      const liveness: Liveness | undefined = liveMap ? one?.liveness ?? 'gone' : undefined
      return { lamp: LAMP[lampOf(s.state)], liveness, start: startModeOf(s, isMasterOf(s, sessions), one, majority, masterProfile) }
    }

    // A line's age (`updated_at`, else `since`): dim while fresh, grey past the first threshold, red and
    // marked stale past the second (board.ts SESSION_AGE_HOURS, the board's `session_age_hours`).
    const ageOf = (s: BoardSession) => sessionAge(s, now, board?.sessionAgeHours)
    const ageParts = (s: BoardSession): Part[] => {
      const age = ageOf(s)
      if (!age) return []
      if (age.level === 'stale') return [{ text: `stale ${age.label}`, color: 'error', bold: true }]
      return [{ text: age.label, color: age.level === 'grey' ? 'inactive' : undefined, dim: age.level === 'ok' }]
    }

    const startReason = (start: StartMode, key: string, indent = 0) =>
      start.level === 'bad' || start.level === 'warn' ? (
        <Box key={key} paddingLeft={indent}><Text color={START[start.level]}>{start.reason}</Text></Box>
      ) : null

    // A worker in its master's frame: lamp, name, key, PR, live status, start lamp, age, then its tree and
    // starter (launcher marker) where they fit, and what it does, cut to the line.
    const workerLine = (w: BoardSession) => {
      const { lamp, liveness, start } = verdictOf(w)
      const keys = (w.keys ?? []).filter(Boolean).join(' ')
      const own = liveMap?.get(w.name)
      const tree = own?.tree ? own.tree.split('/').filter(Boolean).pop() : undefined
      const parts: Part[] = [
        { text: '└ ', dim: true },
        { text: lamp.glyph, color: lamp.color, bold: true },
        { text: ` ${w.name}`, bold: true },
        ...(keys ? [{ text: `  ${keys}`, dim: true }] : []),
        ...(typeof w.pr === 'number' ? [{ text: `  #${w.pr}`, color: 'suggestion' }] : []),
        ...(liveness ? [{ text: `  ${LIVE[liveness].label}`, color: LIVE[liveness].color }] : []),
        ...(start.level !== 'none' ? [{ text: '  ●', color: START[start.level] }] : []),
        ...ageParts(w).map(p => ({ ...p, text: `  ${p.text}` })),
      ]
      const marked: Part[] = [
        ...(tree ? [{ text: `  ⌂ ${tree}`, dim: true }] : []),
        ...(own?.starter ? [{ text: `  ← ${own.starter}`, dim: true }] : []),
      ]
      if (widthOf([...parts, ...marked]) <= inner - 2) parts.push(...marked)
      const room = inner - widthOf(parts) - 2
      if (w.now && room >= 8) parts.push({ text: `  ${clip(w.now, room)}`, dim: true })
      return (
        <Box key={`w-${w.name}`} flexDirection="column">
          {lines([parts], inner, `w-${w.name}`)}
          {startReason(start, `w-${w.name}-start`, 4)}
          {own?.overLimit?.length ? <Box paddingLeft={4}><Text color="warning">{`⚠ started past the limit: ${own.overLimit.join(', ')}`}</Text></Box> : null}
          {w.note && <Box paddingLeft={4}><Text color="warning">{`⚠ ${w.note}`}</Text></Box>}
        </Box>
      )
    }

    const groupFrame = (group: SessionGroup, i: number) => {
      if (!group.head) {
        return frame(`g-rest-${i}`, 'inactive', [
          <Text key="t" dimColor>— no master —</Text>,
          ...group.workers.map(workerLine),
        ])
      }
      const s = group.head
      const { lamp, liveness, start } = verdictOf(s)
      const over = liveMap?.get(s.name)?.overLimit ?? []
      const keys = (s.keys ?? []).filter(Boolean)
      const title: Part[][] = [
        [{ text: lamp.glyph, color: lamp.color, bold: true }, { text: ` ${s.name}`, bold: true }],
        s.companion ? [{ text: `[${s.companion}]`, color: 'claude' }] : [],
        keys.length ? [{ text: keys.join(' '), dim: true }] : [],
        typeof s.pr === 'number' ? [{ text: `#${s.pr}`, color: 'suggestion' }] : [],
        liveness ? [{ text: LIVE[liveness].label, color: LIVE[liveness].color }] : [],
        start.level !== 'none' ? [{ text: `● ${start.mode ?? '?'}`, color: START[start.level] }] : [],
        ageParts(s),
        // A bare priority rides in the title; with a direction it leads that line.
        typeof s.priority === 'number' && !s.direction ? [{ text: `P${s.priority}`, dim: true }] : [],
      ]
      // The Work toggle rides last in the title, on the line where it fits.
      const own = workOf(s.work)
      const hasWork = !!own?.length || groupKeys(group).length > 0
      const isWorkOpen = hasWork && opened.includes(s.name)
      const toggle = { label: `${isWorkOpen ? '▾' : '▸'} Work`, width: 10 }
      type TitleSeg = Part[] | typeof toggle
      const titleLines = pack<TitleSeg>(
        [...title.filter(seg => widthOf(seg) > 0), ...(hasWork ? [toggle] : [])],
        seg => ('label' in seg ? seg.width : widthOf(seg)),
        inner,
      ).map((line, i) => {
        const segs = line.filter((seg): seg is Part[] => !('label' in seg))
        if (segs.length === line.length) return textLine(segs, inner, `g-${s.name}-title-${i}`)
        const room = inner - toggle.width - (segs.length ? 2 : 0)
        return (
          <Box key={`g-${s.name}-title-${i}`} flexDirection="row" gap={2}>
            {segs.length ? textLine(segs, room, 't') : null}
            <Button key={`work-${s.name}`} label={toggle.label} onPress={() => void toggleWork($, s.name)} />
          </Box>
        )
      })
      const tree = isWorkOpen ? trees[s.name] : undefined
      const nodes = own ?? tree?.nodes ?? []
      const workBox = isWorkOpen ? (
        <Box key="work" flexDirection="column">
          {layoutWork(nodes, inner).map((line, i) => (
            <Box key={`g-${s.name}-work-${i}`} paddingLeft={2 * line.depth}>{textLine([line.parts], inner - 2 * line.depth, 't')}</Box>
          ))}
          {!own && !nodes.length && !tree?.error ? <Text dimColor>reading git and GitHub …</Text> : null}
          {!own && tree?.error ? <Text color="error">{`Work: ${tree.error}`}</Text> : null}
        </Box>
      ) : null
      const steer = s.direction ? [typeof s.priority === 'number' ? `P${s.priority}` : '', s.direction].filter(Boolean).join(' · ') : ''
      return frame(`g-${s.name}`, start.level === 'bad' ? 'error' : lamp.color, [
        ...titleLines,
        startReason(start, `g-${s.name}-start`),
        s.topic ? <Text key="topic" dimColor>{s.topic}</Text> : null,
        s.now ? <Text key="now">{s.now}</Text> : null,
        steer ? <Text key="steer" color="suggestion">{steer}</Text> : null,
        s.note ? <Text key="note" color="warning">{`⚠ ${s.note}`}</Text> : null,
        over.length ? <Text key="over" color="warning">{`⚠ started past the limit: ${over.join(', ')}`}</Text> : null,
        workBox,
        group.workers.length ? <Box key="workers" flexDirection="column" marginTop={1}>{group.workers.map(workerLine)}</Box> : null,
      ])
    }

    const groups = groupSessions(sessions, s => verdictOf(s).start.level === 'bad')
    const working = groups.filter(g => !isResting(g))
    const resting = groups.filter(isResting)
    const restCount = resting.reduce((n, g) => n + (g.head ? 1 : 0) + g.workers.length, 0)
    // A stale line folded into the rest is counted on the fold's button, never hidden without a trace.
    const restStale = resting.flatMap(g => [...(g.head ? [g.head] : []), ...g.workers]).filter(s => ageOf(s)?.level === 'stale').length

    const { news, log } = board ? shelveNews(board, given) : { news: [], log: [] }
    const queue = waitingQueue(board?.queue ?? [], given, board?.updated, now, new Set(stuck))
    const cards = [...queue.open, ...queue.struck]
    const asked = theirs?.questions ?? []
    const notices = theirs?.notices ?? []
    const openCount = queue.open.length + asked.filter(q => !q.closed).length
    const counts = countBoard(sessions)
    const barWidth = Math.min(20, counts.masters * 4, width - 2)
    const cells = (n: number) => (counts.masters ? Math.round((n / counts.masters) * barWidth) : 0)
    const runCells = cells(counts.runs)
    const waitCells = Math.min(barWidth - runCells, cells(counts.waits))
    const capacity = limitsLine(limitsView)
    // With the load line the masters counter leaves the header (AC4): its share counts every master on
    // the board, parked ones included, and says nothing about the limits; the waits and CI stay.
    const counter: Part[][] = [
      capacity
        ? []
        : [
            { text: '█'.repeat(runCells), color: LAMP.runs.color },
            { text: '█'.repeat(waitCells), color: LAMP.waits.color },
            { text: '░'.repeat(barWidth - runCells - waitCells), color: 'inactive' },
            { text: `  ${counts.runs + counts.waits}/${counts.masters} masters active`, bold: true },
          ],
      openCount ? [{ text: `${openCount} waiting for you`, color: 'warning', bold: true }] : [],
      counts.ci ? [{ text: `${counts.ci} in CI` }] : [],
    ]

    const stamp = (at: number) => (at ? new Date(at).toISOString().slice(11, 16) + ' UTC' : '–')
    const stampText = `file ${stamp(v.readAt)} · live ${stamp(l?.at ?? 0)} · watch 3 s, all 1 min`

    return (
      <Box flexDirection="column" width={width}>
        {lines(
          [
            [{ text: '◆ Board', bold: true }],
            fresh ? [{ text: `as of ${fresh.label} ago${board?.updatedBy ? ` (${board.updatedBy})` : ''}`, color: freshColor }] : [],
          ],
          width,
          'head',
        )}
        {capacity && lines(capacity, width, 'limits', ' · ')}
        {(capacity ? counter.some(seg => seg.length > 0) : counts.masters > 0) && lines(counter, width, 'count', ' · ')}
        {board?.priorities && <Text dimColor>{board.priorities}</Text>}
        {stagingLines(board?.staging, now).map((segs, i) => lines(segs, width, `staging-${i}`))}
        {news.length > 0 && (
          <Box flexDirection="column" marginTop={1}>
            {frame('news', 'inactive', [
              <Text key="t" bold>{`News (${news.length})`}</Text>,
              <Box key="items" flexDirection="column">{news.map(newsItem)}</Box>,
            ])}
          </Box>
        )}
        {log.length > 0 && (
          <Box flexDirection="column" marginTop={news.length ? 0 : 1}>
            <Box flexDirection="row">
              <Button key="log" label={`${logOpen ? '▾' : '▸'} Log (${log.length})`} onPress={() => void update($, isLogOpen, open => !open)} />
            </Box>
            {logOpen && (
              <Box flexDirection="column" paddingLeft={2}>
                {log.slice(0, LOG_SHOWN).map(logItem)}
                {log.length > LOG_SHOWN ? <Text dimColor>{`… ${log.length - LOG_SHOWN} older in board.json`}</Text> : null}
              </Box>
            )}
          </Box>
        )}
        {board?.notes && (
          <Box flexDirection="column" marginTop={1}>
            <Box flexDirection="row" gap={2}>
              <Button key="notes" label={`${notesOpen ? '▾' : '▸'} Notes`} onPress={() => void update($, isNotesOpen, open => !open)} />
              {!notesOpen && <Text dimColor>{clip(board.notes.split('\n')[0] ?? '', Math.max(0, width - 13))}</Text>}
            </Box>
            {notesOpen && <Text dimColor>{board.notes}</Text>}
          </Box>
        )}
        {v.isMissing && (
          <Text dimColor>{`No board yet: your orchestrator session writes ${v.path ?? file}; the schema is in ${$.plugin.root}/docs/board.md.`}</Text>
        )}
        {v.error && <Text color="error">{`File: ${v.error}`}</Text>}
        {board && !coordinatorFor(board) && (
          <Text color="error">{clip('⚠ No coordinator: the board has no updated_by and the crew file names no roles.coordinator; answers stay undelivered.', width)}</Text>
        )}
        {broken && (
          <Text color="error">{clip(`⚠ delivery broken since ${broken.since.slice(0, 10)} ${broken.since.slice(11, 16)} UTC (${broken.reason})`, width)}</Text>
        )}
        {stuck.length > 0 && (
          <Text color="error">
            {clip(`⚠ ${stuck.length} answer${stuck.length === 1 ? '' : 's'} undelivered for ${STUCK_MS / 60_000}+ min (${stuck.join(', ')}): is ${coordinatorFor(board) ?? 'the coordinator'} running?`, width)}
          </Text>
        )}

        {weside?.error && <Text color="error">{clip(`⚠ From weside: ${weside.error}`, width)}</Text>}

        {cards.length + asked.length + notices.length > 0 && (
          <Box flexDirection="column" marginTop={1}>
            {frame('queue', 'warning', [
              <Text key="t" color="warning" bold>{`Waiting for you (${openCount})`}</Text>,
              ...notices.map((n, i) => <Text key={`notice-${i}`} color="warning">{n}</Text>),
              <Box key="cards" flexDirection="column" marginTop={1}>
                {asked.map(companionCard)}
                {cards.map((q, i) => queueCard(q, i + asked.length))}
              </Box>,
            ])}
          </Box>
        )}

        {!!theirs?.entries.length && (
          <Box flexDirection="column" marginTop={1}>
            {frame('weside', 'inactive', [
              <Text key="t" bold>From weside</Text>,
              ...theirs.entries.map((l, i) => <Box key={`entry-${i}`} paddingLeft={l.indent}><Text dimColor={l.indent > 0}>{l.text}</Text></Box>),
            ])}
          </Box>
        )}

        {working.length > 0 && <Box flexDirection="column" marginTop={1}>{working.map(groupFrame)}</Box>}

        {restCount > 0 && (
          <Box flexDirection="column" marginTop={1}>
            <Box flexDirection="row">
              <Button
                key="rest"
                label={`${restOpen ? '−' : '+'} ${restCount} idle/other${restStale ? ` (${restStale} stale)` : ''}`}
                onPress={() => void update($, isRestOpen, open => !open)}
              />
            </Box>
            {restOpen && resting.map(groupFrame)}
          </Box>
        )}
        {offBoard.length > 0 && (
          <Text color="warning">{clip(`⚠ Live, not on the board: ${offBoard.join(', ')}`, width)}</Text>
        )}
        {l?.error && <Text color="warning">{`Live column: ${l.error}`}</Text>}

        {pack([{ key: 'refresh', width: 11 }, { key: 'zentrale', width: 18 }, { key: 'stamp', width: stampText.length }], b => b.width, width).map((line, i) => (
          <Box key={`foot-${i}`} flexDirection="row" gap={2} marginTop={i ? 0 : 1}>
            {line.map(b =>
              b.key === 'refresh' ? (
                <Button key="refresh" hotkey="r" label="Refresh" onPress={() => refreshPressed($, file)} />
              ) : b.key === 'zentrale' ? (
                <Button key="zentrale" label="Command centre" onPress={() => void openZentrale($, v?.path)} />
              ) : (
                <Text key="stamp" dimColor>{stampText}</Text>
              ),
            )}
          </Box>
        ))}
        {lines(
          [
            [{ text: '●', color: 'success' }, { text: ' runs', dim: true }],
            [{ text: '◉', color: 'warning' }, { text: ' waits for you', dim: true }],
            [{ text: '○', color: 'inactive' }, { text: ' rests', dim: true }],
            [{ text: '? unknown', dim: true }],
            [{ text: 'second ● = start mode', dim: true }],
          ],
          width,
          'legend',
        )}
      </Box>
    )
  })
}
