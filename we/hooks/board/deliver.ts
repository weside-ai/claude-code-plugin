// Delivery of the board's answers (docs/board.md § Answers), the pure half: which answer lines still
// owe whom a message, how the ledger folds, which notice means a hold. register.tsx wires the events.
//
// One deliverer at a time, the session that holds the mark (lease.ts): the coordinator (its live name is
// the board's `updated_by`, while that is empty the first name `crew.py deliverer` prints for this
// machine), and while it is gone or cannot send the next companion session of that list, its deputy. It
// carries each answer line to up to three recipients and writes one ledger row per recipient; before each
// send it reads mark and ledger again. What goes to the deliverer's own session is a prompt, what goes to
// another a message, whatever the role: from a deputy the coordinator's copy travels by `$.session.send`,
// and one it does not take stays owed (`coordinator not running`) until the coordinator is back.
//   coordinator  `$.prompt.submit` as the person; delivered once its user row is stored. No row after 30 s idle since the submit: submit once more,
//                row `resubmitted`; still none: `delivered: false`. A turn that ends meanwhile is no
//                miss: the prompt may wait in the queue behind it, and a resubmit then lands twice.
//   asker        `$.session.send` to the live name of the question's `asker_id` (`askerName`), else the
//                name it asked under (a name several sessions hold: again to `asker_id`); `isDelivered: false` (no such name, gone) or a held notice
//                later: `delivered: false` with the reason, and a routing prompt to the coordinator
//                (role `route`, confirmed like the coordinator's).
//   owner        the question's `owner` (`board.py ask --owner/--component`), `$.session.send` like the
//                asker; a refusal is a ledger row, no routing line. Skipped when it is the coordinator,
//                the asker or the session that wrote the line.
//   starter      on a question stamped `answer_to: asker`: the asker's starter, `$.session.send`, once the
//                asker refused or was not reached; the routing prompt follows only when the starter
//                refuses too. On such a question the coordinator gets nothing while the asker is reached;
//                on Follow-up the asker gets `followup` (complete the question, offer to talk) and the
//                coordinator `followup_route` (tell the owner whom to talk to), and when the starter took
//                it, a second `followup_route` naming the starter (role `route`). Without a starter that
//                `followup_route` waits for the asker's delivery: an asker not reached leaves only the
//                routing line, never a window nobody sits in.
//   asker_late   an asker that was away when its answer came and runs again within LATE_MS: the asker's text
//                with who has had it since, to the session's id (`lateLines`). Its own row; the asker's stays refused,
//                since the turn of starter and coordinator hangs on it.
// Every text names where the answer was written (`writerNote`): transparency, no gate.
// Without a running coordinator a pane writes one marker row per answer older than 60 s; the
// deliverer delivers it anyway, its newer row superseding the marker.
import type { BoardAcceptVariant, BoardAnswer, BoardAnswerKind, BoardDeliveredKind, BoardDelivery, BoardDeliveryRole, BoardPromptKind, BoardQueueItem, LiveSession } from '../../types'
import { CLOSING, acceptVariantOf, answerKindOf, answerPrompt } from './board'
import { cannotSend } from './lease'

const DELIVERED: readonly BoardDeliveredKind[] = ['accept', 'deny', 'followup', 'update', 'withdraw', 'rebuild', 'pr_merged', 'pr_closed']

// How long a pane waits for any ledger row of an answer before it marks the coordinator not running.
export const MARK_AFTER_MS = 60_000
// How long a submitted prompt may wait in an idle session for its row before it counts as lost.
export const IDLE_MS = 30_000
export const NOT_RUNNING = 'coordinator not running'
export const RESUBMITTED = 'resubmitted'
// A row with one of these reasons is no verdict: the deliverer still carries the line.
const PENDING: readonly string[] = [NOT_RUNNING, RESUBMITTED]

export type AnswerLine = {
  id: string
  answer: BoardDeliveredKind
  ts: string
  session: string | null
  via?: string
  quote?: string
  // The question the line answers, verbatim (`board.py answer` writes them; a pane line takes them
  // from the board item at delivery): a bare "Q7: Accept" was read the wrong way round.
  ask?: string
  recommendation?: string
  // The PR a `pr_merged`/`pr_closed` line closed its question on (`board.py close-merged`).
  pr?: string
  // On a yes to a merge question the head it was asked on.
  head?: string
  // `already_merged`: the PR was merged before the yes (answer.py `apply`).
  detail?: string
  // The id weside gave the answer (`via: weside`).
  entryId?: string
  // The companion that passed the owner's words on, as `answer.py` cleaned its name.
  through?: string
  // When it was given in weside; `ts` is when it took effect here.
  answeredAt?: string
}

const str = (v: unknown) => (typeof v === 'string' && v ? v : undefined)

// The lines a deliverer may carry, in file order; a retired Discuss or Info line reads as Follow-up
// (`answerKindOf`). A line whose kind is no delivered kind (Read, a legacy free kind) is skipped, as is every line on an id after its first Accept or Deny: that id is
// closed, and a later line on it changes nothing.
export const answerLines = (text: string): AnswerLine[] => {
  const out: AnswerLine[] = []
  const closed = new Set<string>()
  for (const raw of text.split('\n')) {
    if (!raw.trim()) continue
    let a: Record<string, unknown>
    try {
      a = JSON.parse(raw) as Record<string, unknown>
    } catch {
      continue
    }
    if (!a || typeof a !== 'object' || typeof a.id !== 'string' || typeof a.ts !== 'string') continue
    a.answer = answerKindOf(a.answer)
    if (closed.has(a.id)) continue
    if (CLOSING.includes(a.answer as BoardAnswerKind)) closed.add(a.id)
    if (!DELIVERED.includes(a.answer as BoardDeliveredKind)) continue
    out.push({
      id: a.id,
      answer: a.answer as BoardDeliveredKind,
      ts: a.ts,
      session: str(a.session) ?? null,
      ...(str(a.via) ? { via: str(a.via) } : {}),
      ...(str(a.quote) ? { quote: str(a.quote) } : {}),
      ...(str(a.ask) ? { ask: str(a.ask) } : {}),
      ...(str(a.recommendation) ? { recommendation: str(a.recommendation) } : {}),
      ...(str(a.pr) ? { pr: str(a.pr) } : {}),
      ...(str(a.head) ? { head: str(a.head) } : {}),
      ...(str(a.detail) ? { detail: str(a.detail) } : {}),
      ...(str(a.entry_id) ? { entryId: str(a.entry_id) } : {}),
      ...(str(a.through) ? { through: str(a.through) } : {}),
      ...(str(a.answered_at) ? { answeredAt: str(a.answered_at) } : {}),
    })
  }
  return out
}

export const keyOf = (id: string, answerTs: string, role: BoardDeliveryRole) => `${id}|${answerTs}|${role}`

export type Ledger = { epoch?: string; rows: Record<string, BoardDelivery> }

const ROLES: readonly BoardDeliveryRole[] = ['coordinator', 'asker', 'owner', 'starter', 'route', 'asker_late']

// Folds the ledger: per key the row with the newest `ts`, a later line winning a tie, so two equal
// marker rows read as one. The first epoch row is the deliverer's start; a torn line is skipped.
export const ledgerState = (text: string): Ledger => {
  const out: Ledger = { rows: {} }
  for (const raw of text.split('\n')) {
    if (!raw.trim()) continue
    let r: Record<string, unknown>
    try {
      r = JSON.parse(raw) as Record<string, unknown>
    } catch {
      continue
    }
    if (!r || typeof r !== 'object') continue
    if (typeof r.epoch === 'string') {
      out.epoch ??= r.epoch
      continue
    }
    if (typeof r.id !== 'string' || typeof r.answer_ts !== 'string' || typeof r.ts !== 'string') continue
    if (!ROLES.includes(r.role as BoardDeliveryRole) || typeof r.delivered !== 'boolean') continue
    const row = r as unknown as BoardDelivery
    const key = keyOf(row.id, row.answer_ts, row.role)
    const had = out.rows[key]
    if (!had || Date.parse(row.ts) >= Date.parse(had.ts)) out.rows[key] = row
  }
  return out
}

// A verdict: delivered, or refused for a reason the deliverer wrote. A marker or a resubmit is none.
export const isFinal = (row: BoardDelivery | undefined) => !!row && (row.delivered || !PENDING.includes(row.reason ?? ''))

export type Recipient = { role: BoardDeliveryRole; to: string }

// Who a line goes to: the coordinator unless the line came from its own chat; the asker unless the line
// was written in the asker's session or the asker is the coordinator (its prompt carries the answer
// already). A question no longer on the board, or without `session`, has no asker.
// The asker's live name: the session whose transcript id is the question's `asker_id` (a session
// renamed since it asked keeps its id), else the name it asked under.
export const askerName = (
  q: { session?: string | null; asker_id?: string | null } | undefined,
  live: readonly { name?: string | null; sessionId?: string | null }[],
): string | undefined => {
  const byId = q?.asker_id ? live.find(s => s.sessionId === q.asker_id && !!s.name)?.name : undefined
  return byId ?? q?.session ?? undefined
}

export const recipientsOf = (line: AnswerLine, coordinator: string, asker: string | undefined, owner?: string): Recipient[] => [
  ...(line.via === 'chat' && line.session === coordinator ? [] : [{ role: 'coordinator' as const, to: coordinator }]),
  ...(asker && asker !== coordinator && line.session !== asker ? [{ role: 'asker' as const, to: asker }] : []),
  ...(owner && owner !== coordinator && owner !== asker && line.session !== owner ? [{ role: 'owner' as const, to: owner }] : []),
]

const after = (ts: string, epoch: string) => Date.parse(ts) > Date.parse(epoch)

// The question an Accept answers, when that Accept means "I do it myself" (`acceptVariantOf` in board.ts):
// its variant and, for a hand merge, the PR link.
export type AcceptAs = { as: BoardAcceptVariant; pr?: string }

// One recipient of one line; a routing line carries the asker row it reports (`about`), an Accept the
// variant of its question (`accept`); `asker` names the asker of a Follow-up that went to it directly; `hasStarter` on an asker
// delivery: a refusal goes to the starter next, not to the routing line.
// `window` is where
// the owner finds the session a Follow-up names (its board line's `cwd`).
export type Delivery = Recipient & {
  line: AnswerLine
  about?: BoardDelivery
  accept?: AcceptAs
  asker?: string
  hasStarter?: boolean
  window?: string
  // `asker_late` only: the session it goes to, whatever its name, and who has had the answer since.
  sessionId?: string
  since?: string
}

// How a question's answer travels (`board.py ask` stamps both): `asker` straight to the asker; the
// starter when the asker is gone, the coordinator only when neither is reached. Absent: the coordinator carries it.
// The windows are the asker's and the starter's board lines (`cwd`), named by a Follow-up.
export type AnswerRoute = { answerTo?: 'asker'; starter?: string; askerWindow?: string; starterWindow?: string }

// board.py PRUNE_AFTER_H: an answer its asker has not taken by then goes to the coordinator as a
// routing line, so board.py prune never drops an answer nobody received.
export const ROUTE_AFTER_MS = 24 * 3600_000

// Whether the line was taken where the coordinator stands back (`answer_to: asker`): by the asker, at once or
// late, or by its starter.
const isTaken = (line: AnswerLine, ledger: Ledger) =>
  (['asker', 'asker_late', 'starter'] as const).some(role => ledger.rows[keyOf(line.id, line.ts, role)]?.delivered)

// The taken lines whose question has left the board: only its `posted` line still says whether the coordinator
// is owed a copy. A Follow-up is the coordinator's in any case.
export const offBoardTaken = (lines: readonly AnswerLine[], ledger: Ledger, isOnBoard: (id: string) => boolean): AnswerLine[] =>
  lines.filter(line => {
    if (!ledger.epoch || !after(line.ts, ledger.epoch) || line.answer === 'followup' || isOnBoard(line.id) || !isTaken(line, ledger)) return false
    const row = (role: BoardDeliveryRole) => ledger.rows[keyOf(line.id, line.ts, role)]
    return !isFinal(row('coordinator')) || (!row('asker')?.delivered && !isFinal(row('route')))
  })

// What the deliverer still owes: every recipient of a line newer than the epoch whose key holds no
// verdict, and the coordinator's routing line for an asker refused, or not reached ROUTE_AFTER_MS
// after the answer, without one yet. A line of `settled` (offBoardTaken, asked with `answer_to: asker`) owes
// nothing. Without an epoch nothing is owed: the deliverer writes one first.
export const pendingLines = (
  lines: readonly AnswerLine[],
  ledger: Ledger,
  coordinator: string,
  askerOf: (id: string) => string | undefined,
  ownerOf: (id: string) => string | undefined,
  now: number,
  acceptOf: (id: string) => AcceptAs | undefined = () => undefined,
  routeOf: (id: string) => AnswerRoute | undefined = () => undefined,
  settled: ReadonlySet<AnswerLine> = new Set(),
): Delivery[] => {
  const epoch = ledger.epoch
  if (!epoch) return []
  const owed = (d: Delivery) => !isFinal(ledger.rows[keyOf(d.line.id, d.line.ts, d.role)])
  return lines
    .filter(line => after(line.ts, epoch) && !settled.has(line))
    .flatMap(line => {
      const asker = askerOf(line.id)
      const accept = line.answer === 'accept' ? acceptOf(line.id) : undefined
      const how = routeOf(line.id)
      const direct = how?.answerTo === 'asker' && !!asker && asker !== coordinator && line.session !== asker
      // A gone asker's starter takes the answer before the coordinator is asked to route it.
      const starter = direct && how?.starter && how.starter !== coordinator && how.starter !== asker ? how.starter : undefined
      const refused = ledger.rows[keyOf(line.id, line.ts, 'asker')]
      // A Follow-up without a starter names the asker's window only once the asker took it.
      // Any other answer that goes to its asker directly owes the coordinator nothing.
      const spare = direct && (line.answer !== 'followup' || (!starter && !refused?.delivered))
      const own: Delivery[] = recipientsOf(line, coordinator, asker, ownerOf(line.id))
        .filter(r => !(spare && r.role === 'coordinator'))
        .map(r => ({
        ...r,
        line,
        ...(accept ? { accept } : {}),
        ...(direct && r.role === 'coordinator' ? { asker, ...(how?.askerWindow ? { window: how.askerWindow } : {}) } : {}),
        ...(starter && r.role === 'asker' ? { hasStarter: true } : {}),
        }))
      const overdue: BoardDelivery | undefined =
        asker && line.session !== asker && asker !== coordinator && !refused?.delivered && now - Date.parse(line.ts) >= ROUTE_AFTER_MS
          ? { id: line.id, answer_ts: line.ts, to: asker, role: 'asker', click_ts: line.ts, ts: line.ts, delivered: false, reason: 'not reached within 24 h' }
          : undefined
      const missed = refused && isFinal(refused) && !refused.delivered ? refused : overdue
      const byStarter = starter ? ledger.rows[keyOf(line.id, line.ts, 'starter')] : undefined
      const toStarter: Delivery[] =
        missed && starter ? [{ role: 'starter', to: starter, line, about: missed, asker, ...(accept ? { accept } : {}) }] : []
      // A Follow-up the starter took: the coordinator names the starter as the one to talk to.
      const tookFollowup = line.answer === 'followup' && !!byStarter?.delivered
      const about = !missed ? undefined : !starter ? missed : byStarter && isFinal(byStarter) && (!byStarter.delivered || tookFollowup) ? byStarter : undefined
      const window = about?.delivered && how?.starterWindow ? { window: how.starterWindow } : {}
      // An asker that got it late after all needs nobody to wake it or to act for it.
      const isLate = !!ledger.rows[keyOf(line.id, line.ts, 'asker_late')]?.delivered
      const route: Delivery[] = about && !isLate ? [{ role: 'route', to: coordinator, line, about, ...window }] : []
      return [...own, ...toStarter, ...route]
    })
    .filter(owed)
}

// How long after an answer its asker still gets it late.
export const LATE_MS = 7 * 24 * 3600_000

const isAway = (reason: string | undefined) => ['not reachable', 'gone'].includes(shortReason(reason))
// A try that says nothing about the asker: it is away again, or this session cannot send.
export const isLateRetry = (reason: string | undefined) => isAway(reason) || cannotSend(reason)

// The lines an asker missed while it was away: the newest of their question, at most LATE_MS old, the
// asker's row refused because nobody was there. Any other refusal is its session's word.
export const missedLines = (lines: readonly AnswerLine[], ledger: Ledger, now: number): AnswerLine[] => {
  const epoch = ledger.epoch
  if (!epoch) return []
  const newest = new Map(lines.map(line => [line.id, line]))
  return [...newest.values()].filter(line => {
    const row = ledger.rows[keyOf(line.id, line.ts, 'asker')]
    return (
      after(line.ts, epoch) && now - Date.parse(line.ts) <= LATE_MS &&
      !!row && isFinal(row) && !row.delivered && isAway(row.reason) &&
      !isFinal(ledger.rows[keyOf(line.id, line.ts, 'asker_late')])
    )
  })
}

// A question as the late answer needs it: the board's item, else its `posted` line; `isGone` once it
// was replaced, superseded, withdrawn or closed with its PR, `isOvertaken` once a later question was asked about
// the PR of a one-way one: a yes from before is no go any more.
export type AskedQuestion = Pick<BoardQueueItem, 'session' | 'asker_id' | 'answer_to' | 'ask' | 'recommendation' | 'one_way' | 'pr_url' | 'kind'> & { isGone?: boolean; isOvertaken?: boolean }

const GONE: readonly unknown[] = ['replaced', 'superseded', 'withdrawn', 'closed']
export const askedQuestion = (id: string, queue: readonly BoardQueueItem[], log: string): AskedQuestion | undefined => {
  const rows = log.split('\n').flatMap(raw => {
    try {
      const r = JSON.parse(raw) as (AskedQuestion & { id?: unknown; outcome?: unknown }) | null
      return r ? [r] : []
    } catch {
      return [] // a torn line
    }
  })
  const at = rows.findLastIndex(r => r.id === id && r.outcome === 'posted')
  const q = queue.find(x => x.id === id) ?? rows[at]
  return q && {
    ...q,
    isGone: rows.some(r => r.id === id && GONE.includes(r.outcome)),
    isOvertaken: !!q.one_way && !!q.pr_url && rows.slice(at + 1).some(r => r.id !== id && r.outcome === 'posted' && r.pr_url === q.pr_url),
  }
}

// The running session that asked: the one with the `asker_id`, else the only one under the asker's name
// when that name is a member's (`members`), since a member is started fresh under its name and any other
// name is used again by somebody else. Running means it has a pid: the listing keeps ended sessions.
// By name a session whose crew is not known is never the one, but it counts as a namesake; a worker under
// the name (a consultation) is neither.
export const lateAsker = (q: AskedQuestion, live: readonly LiveSession[], members: readonly string[]): LiveSession | undefined => {
  const running = live.filter(s => !!s.pid && !!s.sessionId)
  const byId = q.asker_id ? running.find(s => s.sessionId === q.asker_id) : undefined
  if (byId || !q.session || !members.includes(q.session)) return byId
  const named = running.filter(s => s.name === q.session && s.weRole !== 'worker' && s.role !== 'worker')
  return named.length === 1 && named[0]!.crew !== 'unknown' ? named[0] : undefined
}

// The late deliveries due now. `owed` is what `pendingLines` still names: starter and coordinator come
// first, so the text can say who has the answer; a turn that has its marker waits for somebody who is away.
export const lateLines = (
  missed: readonly AnswerLine[],
  ledger: Ledger,
  questionOf: (id: string) => AskedQuestion | undefined,
  live: readonly LiveSession[],
  members: readonly string[],
  owed: readonly Delivery[],
): Delivery[] =>
  missed.flatMap(line => {
    const q = questionOf(line.id)
    const session = q && !q.isGone && !(q.isOvertaken && line.answer === 'accept') ? lateAsker(q, live, members) : undefined
    if (!q || !session) return []
    const to = session.name ?? q.session ?? session.sessionId!
    const row = (role: BoardDeliveryRole) => ledger.rows[keyOf(line.id, line.ts, role)]
    const turns = owed.filter(d => d.line.id === line.id && d.line.ts === line.ts)
    if (turns.some(d => d.to === to || ((d.role === 'starter' || d.role === 'route') && !row(d.role)))) return []
    // It wrote the line itself, or has it as the starter or the coordinator.
    if (line.session === to || ROLES.some(role => row(role)?.delivered && row(role)!.to === to)) return []
    const since = [row('starter'), row('route'), row('coordinator')].find(r => r?.delivered)?.to
    const as = line.answer === 'accept' ? acceptVariantOf(q) : undefined
    return [{
      role: 'asker_late' as const,
      to,
      sessionId: session.sessionId!,
      line: { ...line, ...(!line.ask && q.ask ? { ask: q.ask } : {}), ...(!line.recommendation && q.recommendation ? { recommendation: q.recommendation } : {}) },
      ...(as ? { accept: { as, ...(q.pr_url ? { pr: q.pr_url } : {}) } } : {}),
      ...(since ? { since } : {}),
    }]
  })

export const rowOf = (d: Delivery, ts: string, delivered: boolean, reason?: string): BoardDelivery => ({
  id: d.line.id,
  answer_ts: d.line.ts,
  to: d.to,
  role: d.role,
  click_ts: d.line.ts,
  ts,
  delivered,
  ...(reason === undefined ? {} : { reason }),
})

type Prompts = Partial<Record<BoardPromptKind, string>> | undefined

// The question and its recommendation, quoted, so the answer reads without the board.
const REC = { accept: 'The recommendation accepted', deny: 'The recommendation denied' } as Record<string, string>
const questionOf = (line: AnswerLine) =>
  `${line.ask ? `\nThe question: "${line.ask}"` : ''}${
    line.recommendation ? `\n${REC[line.answer] ?? 'The recommendation'}: "${line.recommendation}"` : ''
  }`
// A yes to a merge covers the matter, not one commit: the arming session judges a later head itself, and
// the head the question was asked on tells it what changed since.
const headOf = (line: AnswerLine) =>
  line.answer === 'accept' && (line.head || line.pr)
    ? `\n${line.head ? `Asked on head ${line.head}. ` : ''}The yes covers the matter: on a later head it still holds unless behaviour changed or a security or architecture concern is new; only then ask again. A Codex finding skipped on this yes that blocks there: once you compared and the matter is the same, carry the yes over in a comment that says who did (the plugin's docs/board.md, the go comment); a finding the question did not name always needs a question.`
    : ''
// A message of several lines is quoted line by line: none of them can stand there as one of ours.
const wordsOf = (quote: string | undefined) =>
  !quote ? '' : quote.includes('\n') ? `\nThe owner's words:\n${quote.split('\n').map(l => `> ${l}`).join('\n')}` : `\nThe owner's words: "${quote}"`
// A deliverer that dies between sending and its ledger row sends once more. A go on a PR is safe to repeat;
// any other answer from weside says how to tell a repetition.
const repeatOf = (line: AnswerLine) =>
  line.entryId && !line.head && !line.pr ? '\nAn entry id you have seen before is a repetition, not a new go.' : ''
const quoteOf = (line: AnswerLine) =>
  `${questionOf(line)}${wordsOf(line.quote)}${headOf(line)}${repeatOf(line)}`

// Where the answer was written: the session that wrote the line (a chat answer says so), the ticket a
// reply was read from (`board.py signals`, `via: ticket`), weside with its entry, else the pane.
const WRITTEN = { chat: 'in the chat of', ticket: 'on' } as Record<string, string>
export const writerNote = (line: AnswerLine) =>
  line.via === 'weside'
    ? ` (answered in weside${line.through ? `, through ${line.through}` : ''}${line.entryId ? `, entry ${line.entryId}` : ''})`
    : (line.answer === 'pr_merged' || line.answer === 'pr_closed') && !line.detail
    ? ' (closed by board.py close-merged)'
    : line.answer === 'rebuild'
    ? ` (Refresh pressed on the board pane in ${line.session ?? 'a session without a name'})`
    : ` (answered ${WRITTEN[line.via ?? ''] ?? 'from the board pane in'} ${line.session ?? 'a session without a name'})`

// The text kind of an answer: an Accept that means "I do it myself" takes its own (`accept`), never
// "proposal accepted", which a coordinator would read as a go to merge or to do the task.
const kindOf = (line: AnswerLine, accept?: AcceptAs): BoardPromptKind => (line.answer === 'accept' && accept ? accept.as : line.answer)

// `pr_merged` says "merged by hand", the owner's yes; a yes that came after the merge has its own sentence.
const sentenceOf = (kind: BoardPromptKind, line: AnswerLine, prompts: Prompts, accept?: AcceptAs) =>
  line.detail === 'already_merged'
    ? `${line.id}: the PR is already merged; the question is settled, nothing to arm or ask again.${line.pr ? ` (${line.pr})` : ''}`
    : answerPrompt(kind, line.id, prompts, accept?.pr ?? line.pr)

// The prompt the coordinator receives: today's text per kind, the owner's words when the owner gave them.
export const coordinatorText = (line: AnswerLine, prompts: Prompts, accept?: AcceptAs) =>
  `${sentenceOf(kindOf(line, accept), line, prompts, accept)}${writerNote(line)}${quoteOf(line)}`

// The peer message to the asker: the same answer; for Update, the request to check the question.
const askerKind = (line: AnswerLine, accept?: AcceptAs): BoardPromptKind => (line.answer === 'update' ? 'update_asker' : kindOf(line, accept))
export const askerText = (line: AnswerLine, prompts: Prompts, accept?: AcceptAs) =>
  `${sentenceOf(askerKind(line, accept), line, prompts, accept)}${writerNote(line)}${quoteOf(line)}`

// The peer message to a gone asker's starter: the asker's text, marked as such.
export const starterText = (line: AnswerLine, asker: string, prompts: Prompts, accept?: AcceptAs) =>
  `${askerText(line, prompts, accept)}\n(for ${asker}, which did not take it: carry it on or act on it)`

// The peer message to an asker that was away: the asker's text, when the answer was given and who has it.
export const lateText = (line: AnswerLine, since: string | undefined, prompts: Prompts, accept?: AcceptAs) => {
  const given = Date.parse(line.answeredAt ?? '') || Date.parse(line.ts)
  const at = new Date(given).toISOString()
  return `${askerText(line, prompts, accept)}\nThis answer was given on ${at.slice(0, 10)} ${hhmm(at)}, while you were away${
    since ? `; ${since} has had it since, ask there before you act` : ''
  }. Check before you act that the situation is still the same.`
}

// The coordinator's line on a Follow-up answered to its asker: tell the owner whom to talk to, and where.
export const followupRouteText = (line: AnswerLine, who: string, prompts: Prompts, window?: string) =>
  `${answerPrompt('followup_route', line.id, prompts, undefined, window ? `${who} (${window})` : who)}${writerNote(line)}`

// The peer message to the subject's owner: the answer as the coordinator gets it, marked as a copy.
export const ownerText = (line: AnswerLine, prompts: Prompts, accept?: AcceptAs) =>
  `${coordinatorText(line, prompts, accept)}\n(copy for the owner of this subject)`

const oneLine = (reason: string) => reason.replace(/\s+/g, ' ').trim()

// The coordinator's routing line when the asker was not reached.
export const routeText = (line: AnswerLine, asker: string, reason: string) =>
  `${line.id}: the owner's answer (${line.answer}) did not reach ${asker} (${oneLine(reason)}); wake that session or route the answer${headOf(line)}`

// The text of one delivery, by its recipient's role; to the coordinator the answer itself, or the routing line.
export const textOf = (d: Delivery, prompts: Prompts) =>
  d.role === 'asker'
    ? askerText(d.line, prompts, d.accept)
    : d.role === 'asker_late'
    ? lateText(d.line, d.since, prompts, d.accept)
    : d.role === 'starter'
    ? starterText(d.line, d.asker ?? '?', prompts, d.accept)
    : d.role === 'owner'
    ? ownerText(d.line, prompts, d.accept)
    : d.role === 'route'
    ? d.about?.delivered
      ? followupRouteText(d.line, d.about.to, prompts, d.window)
      : routeText(d.line, d.about?.to ?? '?', d.about?.reason ?? 'not delivered')
    : d.asker
      ? followupRouteText(d.line, d.asker, prompts, d.window)
      : coordinatorText(d.line, prompts, d.accept)

export const NOTICE = '[Cross-session delivery notice]'

// The asker row (`asker` or `asker_late`) a held notice names: a delivered one whose recipient the notice names, the one
// whose id it quotes first, else the newest. A notice naming no recipient of ours matches nothing.
export const noticeMatches = (text: string, ledger: Ledger): BoardDelivery | undefined => {
  if (!text.includes(NOTICE) || !/\bheld\b/.test(text)) return undefined
  const named = Object.values(ledger.rows).filter(r => (r.role === 'asker' || r.role === 'asker_late') && r.delivered && r.to && text.includes(r.to))
  const quoted = named.filter(r => new RegExp(`(^|[^\\w-])${r.id.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}([^\\w-]|$)`).test(text))
  const pool = quoted.length ? quoted : named
  return pool.sort((a, b) => Date.parse(b.ts) - Date.parse(a.ts))[0]
}

// The marker rows a pane writes: per answer newer than the epoch and older than a minute that has no
// row at all while the coordinator does not run. Its `ts` is the click plus a minute, so two panes
// write equal rows; the deliverer's own row is newer and supersedes it.
// A line written in the coordinator's own chat owes it nothing (`recipientsOf`): no marker, or the
// answer the coordinator gave itself counts as never delivered.
export const markerRows = (lines: readonly AnswerLine[], ledger: Ledger, coordinator: string, now: number): BoardDelivery[] => {
  const epoch = ledger.epoch
  if (!epoch) return []
  const answered = new Set(Object.values(ledger.rows).map(r => `${r.id}|${r.answer_ts}`))
  return lines
    .filter(l => !(l.via === 'chat' && l.session === coordinator))
    .filter(l => after(l.ts, epoch) && now - Date.parse(l.ts) >= MARK_AFTER_MS && !answered.has(`${l.id}|${l.ts}`))
    .map(line =>
      rowOf({ line, role: 'coordinator', to: coordinator }, new Date(Date.parse(line.ts) + MARK_AFTER_MS).toISOString(), false, NOT_RUNNING),
    )
}

// Refresh's request to the coordinator to rebuild the board: one answer line with this id and kind
// `rebuild`, carried like any answer. A press writes none while one is still owed: a request newer
// than the epoch whose coordinator row holds no verdict (a coordinator that is busy or not running
// gets one request, not one per press), or, before the deliverer's first start, one younger than
// REBUILD_MS. A stored request, or a refused one, lets the next press ask again.
export const REBUILD_ID = 'rebuild'
export const REBUILD_MS = 600_000
export const rebuildWaits = (lines: readonly AnswerLine[], ledger: Ledger, now: number) => {
  const asked = lines.filter(l => l.id === REBUILD_ID && l.answer === 'rebuild')
  if (!ledger.epoch) return asked.some(l => now - Date.parse(l.ts) < REBUILD_MS)
  const epoch = ledger.epoch
  return asked.some(l => after(l.ts, epoch) && !isFinal(ledger.rows[keyOf(l.id, l.ts, 'coordinator')]))
}

// How long a pressed answer may wait without any delivered row before the pane says so.
export const STUCK_MS = 300_000

// The ids whose newest press in a pane (no `via`: a chat line was answered in its chat) or in weside has no verdict
// after STUCK_MS: no recipient delivered or refused (a refusal shows on its card already). Before the ledger's epoch nothing is ever sent, so
// such a line counts only while the deliverer has not started yet (no epoch).
export const stuckAnswers = (
  given: Record<string, BoardAnswer>,
  rows: Record<string, BoardDelivery>,
  epoch: string | undefined,
  now: number,
): string[] =>
  Object.values(given)
    .filter(a => DELIVERED.includes(a.answer as BoardDeliveredKind) && (!a.via || a.via === 'weside'))
    .filter(a => now - Date.parse(a.ts) >= STUCK_MS && (!epoch || after(a.ts, epoch)))
    .filter(a => !ROLES.some(role => isFinal(rows[keyOf(a.id, a.ts, role)])))
    .map(a => a.id)

// Deliveries failing one after the other: since when and why, from the second in a row on; a delivered
// row ends it. An owner's copy, a late answer and a resubmit say nothing about the way. `command_center/
// event_sources.py` `broken_delivery` reads the same rule for the poller's push.
export const brokenDelivery = (rows: Record<string, BoardDelivery>): { since: string; reason: string } | undefined => {
  const run: BoardDelivery[] = []
  const newest = Object.values(rows)
    .filter(r => r.role !== 'owner' && r.role !== 'asker_late' && r.reason !== RESUBMITTED)
    .sort((a, b) => Date.parse(b.ts) - Date.parse(a.ts))
  for (const r of newest) {
    if (r.delivered) break
    run.push(r)
  }
  return run.length < 2 ? undefined : { since: run[run.length - 1]!.ts, reason: shortReason(run[0]!.reason) }
}

// `2.1.312` ≥ `2.1.302`: numeric per part; a version that is no release counts as below.
export const versionAtLeast = (version: string | undefined, floor: string) => {
  const parts = (v: string) => v.split('.').map(Number)
  const m = version?.match(/^(\d+\.\d+\.\d+)/)
  if (!m) return false
  const [a, b] = [parts(m[1]!), parts(floor)]
  for (let i = 0; i < 3; i += 1) if (a[i]! !== b[i]!) return a[i]! > b[i]!
  return true
}

// A prompt the deliverer submitted and waits to see stored; `seen` is the transcript's length at the
// submit (undefined when the engine gave none), `firstAt` when a busy session first held it.
export type Awaiting = { key: string; delivery: Delivery; text: string; ledgerPath: string; submittedAt: number; tries: number; seen?: number; firstAt?: number }

// How long a busy session may hold a prompt before the old resubmit path runs: a prompt the engine
// really dropped is retried, at the price of a second copy in a queue longer than this.
export const BUSY_MAX_MS = 600_000

// The awaiting prompts one stored user row confirms, by index: a text block equal to the prompt, or the
// row's text containing it, as the engine may merge queued prompts into one user message.
export const storedHits = (awaiting: readonly Awaiting[], content: readonly { type: string; text?: string }[]) => {
  const blocks = content.filter(b => b.type === 'text').map(b => (b.text ?? '').trim())
  const whole = blocks.join('\n')
  return awaiting.flatMap((a, i) => {
    const text = a.text.trim()
    return text && (blocks.includes(text) || whole.includes(text)) ? [i] : []
  })
}

// The main loop's turns as the deliverer follows them: when the running one started, when the last one ended.
export type TurnClock = { runningSince?: number; lastEndedAt?: number }

// Lost: the session sat idle for IDLE_MS since the submit and since its last turn ended, with nothing
// started. A turn that ends without the row is no loss: a notification or message turn runs before
// the queued prompt, which is stored as the next turn starts (measured: a resubmit one second before
// the original was stored, the answer then delivered twice).
export const isMissed = (a: Awaiting, now: number, turn: TurnClock) =>
  turn.runningSince === undefined && now - Math.max(a.submittedAt, turn.lastEndedAt ?? 0) >= IDLE_MS

// One transcript message as `$.session.messages()` lists it.
export type Seen = { role: string; text: string }

// The transcript's word on a prompt the turn clock counts lost. `stored`: a user message since the
// submit carries its text; the append hook that confirms it can be skipped (another plugin's
// session.append hook ran first and sent the event on past ours). `busy`: the session stored messages
// since the submit, so its queue drains and the prompt may still wait in it; a resubmit then lands
// twice (Q891–Q893: each answer stored twice in a coordinator busy for two minutes), up to BUSY_MAX_MS
// after the submit. `lost` otherwise, and without a transcript the clock's verdict stands.
export const transcriptVerdict = (a: Awaiting, messages: readonly Seen[] | undefined, now: number): 'stored' | 'busy' | 'lost' => {
  if (!messages) return 'lost'
  const since = messages.slice(a.seen ?? 0)
  const text = a.text.trim()
  if (text && since.some(m => m.role === 'user' && m.text.includes(text))) return 'stored'
  const held = now - (a.firstAt ?? a.submittedAt) < BUSY_MAX_MS
  return a.seen !== undefined && since.length > 0 && held ? 'busy' : 'lost'
}

const SHORT_REASONS: readonly [RegExp, string][] = [
  [/^No agent named .* is reachable/, 'not reachable'],
  [/^\d+ agents are named /, 'name not unique'],
  [/^Failed to send to .*(ended|disconnected)/, 'gone'],
]

const shortReason = (reason: string | undefined) => {
  const first = (reason ?? 'not delivered').split('\n')[0]!.trim()
  const known = SHORT_REASONS.find(([pattern]) => pattern.test(first))
  return known ? known[1] : first.length > 40 ? `${first.slice(0, 39)}…` : first
}

export type DeliveryLine = { text: string; isDelivered: boolean }

const hhmm = (ts: string) => `${ts.slice(11, 16)} UTC`

// The line under a question's answer stamp: where its newest answer went, or with whom it stays.
// A refusal of either recipient wins over a delivery; a resubmit still waits and shows nothing. A
// delivered `route` row to another session than the coordinator is the coordinator's own delivery
// (`board.py delivered`: it woke the asker with the answer in its start brief) and wins over all.
export const deliveryLine = (
  answer: { id: string; ts: string } | undefined,
  rows: Record<string, BoardDelivery>,
  coordinator: string | undefined,
): DeliveryLine | undefined => {
  if (!answer) return undefined
  const row = (role: BoardDeliveryRole) => rows[keyOf(answer.id, answer.ts, role)]
  const [asker, own, starter, route] = [row('asker'), row('coordinator'), row('starter'), row('route')]
  if (route?.delivered && coordinator && route.to !== coordinator) {
    return { text: `→ delivered to ${route.to} ${hhmm(route.ts)} (${shortReason(route.reason ?? 'routed')})`, isDelivered: true }
  }
  const withCoordinator = (reason: string | undefined) => ({ text: `not delivered, with ${coordinator ?? 'the orchestrator'} (${shortReason(reason)})`, isDelivered: false })
  if (asker && !asker.delivered && isFinal(asker) && starter?.delivered) return { text: `→ delivered to ${starter.to} ${hhmm(starter.ts)} (${asker.to} gone)`, isDelivered: true }
  if (asker && !asker.delivered && isFinal(asker)) return withCoordinator(starter && isFinal(starter) ? starter.reason : asker.reason)
  if (own && !own.delivered && own.reason === NOT_RUNNING && !asker?.delivered) return withCoordinator('not running')
  if (own && !own.delivered && isFinal(own)) return withCoordinator(own.reason)
  const reached = asker?.delivered ? asker : own?.delivered ? own : undefined
  return reached ? { text: `→ delivered to ${reached.to} ${hhmm(reached.ts)}`, isDelivered: true } : undefined
}
