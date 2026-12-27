// Who delivers the board's answers right now: one mark beside the board (`<stem>-deliverer.json`), held for
// MARK_MS and renewed while its holder lives. register.tsx reads it each tick and before each send,
// deliveries.py `mark` writes it under the board's lock, so of two sessions that want it one gets it.
//
// The coordinator holds it. While nobody does, the crew's companion sessions try one after the other in the
// order `crew.py deliverer` prints. A session the engine gives no `$.session.send` hands the mark back
// and stays out, and a deputy hands it back after DEPUTY_MAX_MS, so the coordinator gets it again.
//
// Not promised: a holder that dies between a send and its ledger row leaves an answer the next holder
// sends once more (deliver.ts says in the text how to tell).

export const MARK_MS = 60_000
export const RENEW_MS = 20_000
export const PLACE_MS = 5_000
// The last places wait no longer than this: an expired mark is taken within two minutes in a crew of any size.
export const PLACE_MAX_MS = 45_000
export const DEPUTY_MAX_MS = 600_000
// A deputy leaves a line alone until it has seen it this long. A coordinator still running a plugin version without the mark
// delivers within one tick and holds none, so the two would send the same line. This wait goes once no
// session of the crew has such a version loaded (`session_refresh.py list`).
export const DEPUTY_WAITS_MS = 10_000

// When a line was first seen; a time that lies ahead is from before the clock was set back.
export const firstSeen = (seen: number | undefined, now: number) => Math.min(seen ?? now, now)

export type Mark = { holder: string | null; since: string; expires: string }

export const markPathOf = (deliveriesPath: string) => deliveriesPath.replace(/-deliveries\.jsonl$/, '-deliverer.json')

// A file that does not parse is no mark, nor is one that ends further ahead than a mark lasts (the clock was
// set back since): the next `take` replaces it.
export const markOf = (text: string | undefined, now: number): Mark | undefined => {
  try {
    const m = JSON.parse(text ?? '') as Partial<Mark> | null
    if (!m || typeof m.since !== 'string' || typeof m.expires !== 'string' || !(Date.parse(m.expires) <= now + MARK_MS)) return undefined
    return { holder: typeof m.holder === 'string' ? m.holder : null, since: m.since, expires: m.expires }
  } catch {
    return undefined
  }
}

export const isHeldBy = (mark: Mark | undefined, id: string, now: number) => mark?.holder === id && Date.parse(mark.expires) > now

// `place` 0 is the coordinator; `unmarkedSince` is when this session first saw no mark at all.
export type Seat = { id: string; place: number; unmarkedSince: number }

// `deliver`: the mark is mine and fresh. `take`: write it, for the first time or again. `giveBack`: a deputy's time is up.
export type Step = 'deliver' | 'take' | 'giveBack' | 'wait'

export const nextStep = (mark: Mark | undefined, seat: Seat, now: number): Step => {
  if (isHeldBy(mark, seat.id, now)) {
    if (seat.place > 0 && now - Date.parse(mark!.since) >= DEPUTY_MAX_MS) return 'giveBack'
    return Date.parse(mark!.expires) - now <= MARK_MS - RENEW_MS ? 'take' : 'deliver'
  }
  if (mark?.holder && Date.parse(mark.expires) > now) return 'wait'
  const freeSince = mark ? Date.parse(mark.expires) : seat.unmarkedSince
  return now - freeSince >= Math.min(seat.place * PLACE_MS, PLACE_MAX_MS) ? 'take' : 'wait'
}

// The engine's words when the process holds no session to send from (a background job): no recipient is
// at fault, so the answer is another session's to carry and no row says it was refused.
export const cannotSend = (reason: string | undefined) => /\$\.session\.send is not available/.test(reason ?? '')
