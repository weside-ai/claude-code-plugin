// Pure logic of the Zentrale pane: the lines of each section and the swimlanes. It renders what
// `scripts/command_center/zentrale.py --json` and `scripts/flow_intervals.py --json` print; every
// age arrives as text (`age`, crew_view.py age_text), so the pane formats none of its own.
import type { CompanionLine, CrewEntry, ZentraleDoc, ZentraleRow } from '../../types'
import { clip } from './board'

export type Line = { key: string; text: string; indent?: number; color?: string; bold?: boolean; dim?: boolean; isWhole?: boolean }

// The sections in display order with their labels (Pia 20.11.: what lies with the owner first).
export const SECTIONS = [
  ['owner', 'With the owner'],
  ['red', 'Red'],
  ['waiting', 'Waiting'],
  ['working', 'Working'],
  ['ci', 'CI'],
  ['accounts', 'Accounts'],
] as const

// Where rows and lanes come from, in at most two lines: what the reader can do stands on the second;
// (the pane indents it by two); without it a line too long for the pane breaks there, so its reason at the end stays readable.
export const wesideLines = (w: NonNullable<ZentraleDoc['weside']>, width: number): string[] => {
  const line = `${w.ok ? '' : '⚠ '}${w.line}`
  if (w.detail) return [clip(line, width), clip(w.detail, width - 2)]
  const at = line.length > width ? line.lastIndexOf(' · ', width) : -1
  return at > 0 ? [line.slice(0, at), clip(line.slice(at + 3), width - 2)] : [clip(line, width)]
}

// Among weside's rows the machine's own say so, so a local value never reads as weside's.
const mark = (r: { local?: boolean }) => (r.local ? ['this machine'] : [])

// `Q4 · owner · for ABC-12-fix (alpha-7) · 0h50 · title`
export const rowLine = (r: ZentraleRow) =>
  [
    r.item,
    r.holder,
    ...(r.for ? [`for ${r.for}${r.master ? ` (${r.master})` : ''}`] : r.master ? [`(${r.master})`] : []),
    r.since === 'unknown' ? 'since ?' : `${r.age ?? '?'}${r.since_note ? ` ${r.since_note}` : ''}`,
    ...(r.classes.length ? [r.classes.join(', ')] : []),
    ...(r.title ? [r.title] : []),
    ...mark(r),
  ].join(' · ')

// `samu · coordinator · Q-Triage PROJ-31 · since 0h12 · waits: human · 9.14.0`
export const crewLine = (e: CrewEntry) =>
  [
    e.name,
    e.role,
    e.doing ?? '-',
    `since ${e.age ?? '?'}`,
    ...(e.waits ? [`waits: ${e.waiting_on ?? '?'}${e.blocked_kind ? ` (${e.blocked_kind})` : ''}`] : []),
    e.plugin,
    ...(e.model ? [e.model] : []),
    ...mark(e),
  ].join(' · ')

const pct = (v: number | null) => (v === null ? '?' : `${Math.round(v)} %`)

const nothing = (key: string): Line => ({ key: `${key}-nothing`, text: 'nothing', indent: 2, dim: true })

// What a companion entered in weside, line by line and never cut: a sentence about an answer counts whole.
const companionLines = (lines: readonly CompanionLine[] | undefined, key: string): Line[] =>
  (lines ?? []).map((l, i) => ({ key: `${key}-${i}`, text: l.text, indent: 2 + l.indent, color: l.tone ?? undefined, isWhole: true }))

// Every line of the pane below its header, section by section; an empty section is one line "nothing".
export const sectionLines = (doc: ZentraleDoc): Line[] => {
  const out: Line[] = []
  for (const [key, label] of SECTIONS) {
    out.push({ key: `h-${key}`, text: label, bold: true })
    const body: Line[] = []
    if (key === 'ci' && doc.companions?.entries.length) {
      out.splice(-1, 0, { key: 'h-companions', text: 'From weside', bold: true }, ...companionLines(doc.companions.entries, 'companion'))
    }
    if (key === 'owner' || key === 'red' || key === 'waiting') {
      if (key === 'owner') body.push(...companionLines(doc.companions?.owner, 'companion-owner'))
      for (const r of doc.sections[key]) {
        body.push({ key: `${key}-${r.kind}-${r.item}`, text: rowLine(r), indent: 2, color: key === 'red' ? 'error' : key === 'owner' ? 'warning' : undefined })
      }
    } else if (key === 'working') {
      for (const e of doc.sections.working) {
        body.push({ key: `w-${e.session_id || e.name}`, text: `${e.role === 'worker' ? '└ ' : ''}${crewLine(e)}`, indent: 2, color: e.waits ? 'warning' : undefined })
      }
    } else if (key === 'ci') {
      for (const repo of doc.sections.ci.repos) {
        body.push({ key: `ci-${repo.repo}`, text: `${repo.repo}: ${repo.default_head}`, indent: 2 })
        for (const c of repo.checks) body.push({ key: `ci-${repo.repo}-${c.pr}-${c.name}`, text: `#${c.pr} ${c.name} ${c.status.toLowerCase()} · ${c.age ?? '?'}`, indent: 4 })
      }
      if (body.length) body.push({ key: 'ci-locks', text: doc.sections.ci.locks, indent: 2 })
    } else {
      for (const a of doc.sections.accounts) {
        const state = a.stale ? 'stale' : a.status
        body.push({
          key: `acc-${a.name}`,
          indent: 2,
          text: `${a.name}${a.active ? ' (active)' : ''}${a.in_rotation ? '' : ' (off)'} · 5h ${pct(a.five_hour.pct)} · 7d ${pct(a.seven_day.pct)}${a.threshold !== null ? ` · limit ${Math.round(a.threshold)} %` : ''} · ${state}`,
          color: a.red ? 'error' : a.stale ? 'warning' : undefined,
        })
      }
    }
    out.push(...(body.length ? body : [nothing(key)]))
  }
  return out
}

// --- swimlanes ---------------------------------------------------------------------------------

export type Interval = { who: string; kind: string; start: string; end: string }

// One glyph and colour per lane kind of `flow_intervals.py` (its `LANE_KINDS`; `test_lane_kinds.py`
// binds the two lists); `waiting:human` alone is `claude`, so waiting on the owner stands out, and a
// blocked session is `error`, so a stuck worker never draws as an empty cell.
const GLYPH: Record<string, { glyph: string; color?: string; label: string }> = {
  working: { glyph: '█', color: 'success', label: 'working' },
  'waiting:human': { glyph: '▓', color: 'claude', label: 'waits on the owner' },
  'waiting:<role>': { glyph: '▒', color: 'warning', label: 'waits on a session' },
  'waiting:ci': { glyph: '░', color: 'suggestion', label: 'waits on CI' },
  blocked: { glyph: '▚', color: 'error', label: 'blocked' },
  'idle-after-end': { glyph: '-', color: 'inactive', label: 'idle after its worker ended' },
  idle: { glyph: '·', color: 'inactive', label: 'idle' },
  parked: { glyph: '_', color: 'inactive', label: 'parked' },
  'no-data': { glyph: ' ', label: 'no data' },
}

// A time nothing is known of (weside's strips alone carry such times) has a form of its own: an
// empty cell says that nobody ran.
export const GAP = { glyph: '?', color: 'inactive', label: 'no data' }
export type Gap = { start: string; end: string }

export const glyphOf = (kind: string) => GLYPH[kind] ?? (kind.startsWith('waiting:') ? GLYPH['waiting:<role>']! : GLYPH['no-data']!)

export const LEGEND = Object.keys(GLYPH)
  .filter(k => k !== 'no-data')
  .map(k => `${GLYPH[k]!.glyph} ${GLYPH[k]!.label}`)
  .join('  ')

export type Lane = { who: string; cells: { glyph: string; color?: string }[] }

// One lane per session over the last `hours` before `now`, `width` columns: each column takes the
// kind that covers most of its slice (on a tie waiting:human wins, then blocked, a wait, working).
// Each of `gaps` stands in every lane; a `running` session has its lane also without an interval, and
// gaps without any session stand in a lane named `-`.
export const lanes = (intervals: readonly Interval[], now: number, hours: number, width: number, gaps: readonly Gap[] = [], running: readonly string[] = []): Lane[] => {
  const from = now - hours * 3_600_000
  const slice = (now - from) / width
  const rank = (k: string) => (k === 'waiting:human' ? 4 : k === 'blocked' ? 3 : k.startsWith('waiting:') ? 2 : k === 'working' ? 1 : 0)
  const inWindow = (iv: Gap) => Date.parse(iv.end) > from && Date.parse(iv.start) < now
  const byWho = new Map<string, Interval[]>(running.map(who => [who, []]))
  for (const iv of intervals) {
    if (iv.kind.startsWith('holding:') || iv.kind.startsWith('stage:')) continue
    if (!inWindow(iv)) continue
    byWho.set(iv.who, [...(byWho.get(iv.who) ?? []), iv])
  }
  if (!byWho.size && gaps.some(inWindow)) byWho.set('-', [])
  const unknown = gaps.map(g => ({ who: '', kind: 'gap', ...g }))
  return [...byWho.entries()]
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([who, ivs]) => ({
      who,
      cells: Array.from({ length: width }, (_, i) => {
        const a = from + i * slice
        const b = a + slice
        const cover = new Map<string, number>()
        for (const iv of [...ivs, ...unknown]) {
          const overlap = Math.min(b, Date.parse(iv.end)) - Math.max(a, Date.parse(iv.start))
          if (overlap > 0) cover.set(iv.kind, (cover.get(iv.kind) ?? 0) + overlap)
        }
        const best = [...cover.entries()].sort((x, y) => y[1] - x[1] || rank(y[0]) - rank(x[0]))[0]
        const g = best?.[0] === 'gap' ? GAP : glyphOf(best ? best[0] : 'no-data')
        return { glyph: g.glyph, ...(g.color ? { color: g.color } : {}) }
      }),
    }))
}
