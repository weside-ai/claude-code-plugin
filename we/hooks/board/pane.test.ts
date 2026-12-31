import { expect, mock, test } from 'claude-code/testing'

import { paint } from './paint'

const URL5 = 'https://github.com/o/r/pull/5'
const ONE_WAY_YES = 'Go'
const BOARD = JSON.stringify({
  updated: '2026-10-30T18:10:00+01:00',
  updated_by: 'Orchestrator',
  news: [
    { id: 'N1', kind: 'gate', title: 'Prod still on v2.4.0', body: 'the rollout hung', ts: '2026-10-30' },
    { id: 'N2', title: 'Kernel runs on its own' },
  ],
  notes: 'older free text\nsecond line',
  owner_queue: [
    { id: 'Q1', session: 'lead', key: 'PROJ-40', ask: 'Live test AC 16', since: '2026-10-30', recommendation: 'tonight' },
    { id: 'Q2', session: 'marketing', key: 'PROJ-41', ask: 'Storyline S1–S3', since: '2026-10-21', recommendation: '' },
  ],
  sessions: [
    { name: 'CTA', role: 'master', companion: null, parent: null, keys: ['PROJ-55'], topic: 'Bugs', now: 'three workers', state: 'build', pr: null, priority: null, direction: null },
    { name: 'chip', role: 'worker', parent: 'CTA', keys: ['PROJ-57'], topic: 'Chip', now: 'CI', state: 'ci', pr: 5560 },
    { name: 'onboarding', role: 'master', parent: null, keys: [], topic: 'Onboarding', state: 'build', note: 'WE_ROLE missing' },
    { name: 'lead', role: 'master', companion: 'Lead', parent: null, keys: ['PROJ-40'], topic: 'Handoff', state: 'wait-owner', priority: 2, direction: 'test live' },
  ],
})

const PROBE = JSON.stringify({
  sessions: [
    { name: 'CTA', pid: 1, status: 'idle', weRole: 'master', profile: '3-me_example.com', envRead: true, mode: 'bypassPermissions' },
    { name: 'chip', pid: 2, status: 'busy', weRole: 'worker', profile: null, envRead: true, mode: 'bypassPermissions' },
    { name: 'onboarding', pid: 3, status: 'waiting', weRole: null, profile: null, envRead: true, mode: 'bypassPermissions' },
    { name: 'stray', pid: 4, status: 'idle', envRead: true, mode: 'auto' },
  ],
})

// the board's own reads: /board also opens the Flow pane, whose reads (focus file, its repo's files) are its own
const boardReads = (reads: string[]) => reads.filter(r => r.startsWith('/home/me/') && !r.includes('/we-focus/'))

const RUN = (stdout: string) => ({ value: { exitCode: 0, stdout, stderr: '', isStdoutTruncated: false, isStderrTruncated: false } })

test('/board draws the queue oldest first, masters with workers, live and start-mode lamps', { options: { masterProfile: 'me_example.com' } }, async ($, on) => {
  const clock = mock.clock(on)
  mock.store(on)
  on('env.get', () => ({ value: '/home/me' }))
  on('fs.exists', () => ({ value: true }))
  on('fs.stat', () => ({ value: { kind: 'file', size: 1, mtimeMs: 1, isLink: false } }))
  const reads: string[] = []
  on('fs.read', (_$, e) => {
    reads.push(String((e as { path?: unknown }).path))
    return { value: BOARD }
  })
  // /board opens the flow pane for the branch's key too; its git and gh reads answer empty.
  on('process.run', (_$, e) => RUN(e.argv[0] === 'python3' ? PROBE : e.argv.join(' ') === 'git branch --show-current' ? 'feat/PROJ-9-x' : ''))
  on('session.id', () => ({ value: 's1' }))
  on('ui.status', () => ({ value: undefined }))
  on('ui.log', () => ({ value: undefined }))
  const opened: string[] = []
  on('ui.open', (_$, e) => {
    opened.push(String((e as { id?: unknown }).id))
    return { value: { isPlaced: true } }
  })

  const answer = await $.command.run({ command: 'board', args: '', origin: { kind: 'composer' } } as never)
  expect(answer.text).toBe('Board pane opened.')
  await clock.settle()
  expect(boardReads(reads)).toEqual([
    '/home/me/.claude/we-state/board.json',
    '/home/me/.claude/we-state/board-answers.jsonl',
    '/home/me/.claude/we-state/board-deliveries.jsonl',
  ])

  for (const surface of ['terminal', 'desktop'] as const) {
    const ui = await $.ui.mount({ plugin: 'we', surface, component: 'Pane', requestId: 'we-board', props: { bodyColumns: 80 } as never })
    expect(await ui.find({ type: 'Text', text: /Waiting for you \(2\)/ })).toBeDefined()
    expect(await ui.find({ type: 'Text', text: /as of .* ago \(Orchestrator\)/ })).toBeDefined()
    expect(await ui.find({ type: 'Text', text: /→ tonight/ })).toBeDefined()
    expect(await ui.find({ type: 'Text', text: /WE_ROLE missing — restart it as a master/ })).toBeDefined()
    expect(await ui.find({ type: 'Text', text: /P2 · test live/ })).toBeDefined()
    // A session that runs on no board is named in the open, not folded away with the resting ones.
    expect(await ui.find({ type: 'Text', text: /⚠ Live, not on the board: stray/ })).toBeDefined()
    expect(await ui.find({ type: 'Text', text: /#5560/ })).toBeDefined()
    expect(await ui.find({ type: 'Text', text: /⚠ WE_ROLE missing/ })).toBeDefined()
    expect(await ui.find({ type: 'Button', text: /^Flow$/ })).toBeUndefined()
    await ui.unmount()
  }
  await clock.settle()
  // The Flow pane is the Board's neighbour tab: /board opens it, the Board last so it lands in front.
  expect(opened).toEqual(['we-flow', 'we-board'])
})

test('without masterProfile no master is red; boardFile moves the file', { options: { boardFile: '~/boards/team.json' } }, async ($, on) => {
  const clock = mock.clock(on)
  mock.store(on)
  on('env.get', () => ({ value: '/home/me' }))
  on('fs.exists', () => ({ value: true }))
  on('fs.stat', () => ({ value: { kind: 'file', size: 1, mtimeMs: 1, isLink: false } }))
  const reads: string[] = []
  on('fs.read', (_$, e) => {
    reads.push(String((e as { path?: unknown }).path))
    return { value: BOARD }
  })
  on('process.run', () => RUN(PROBE))
  on('ui.open', () => ({ value: { isPlaced: true } }))

  await $.command.run({ command: 'board', args: '', origin: { kind: 'composer' } } as never)
  await clock.settle()
  expect(boardReads(reads)).toEqual(['/home/me/boards/team.json', '/home/me/boards/team-answers.jsonl', '/home/me/boards/team-deliveries.jsonl'])
  const ui = await $.ui.mount({ plugin: 'we', surface: 'terminal', component: 'Pane', requestId: 'we-board', props: { bodyColumns: 80 } as never })
  expect(await ui.find({ type: 'Text', text: /restart it as a master/ })).toBeUndefined()
  expect(await ui.find({ type: 'Text', text: /Waiting for you \(2\)/ })).toBeDefined()
  await ui.unmount()
})

test('the crew file of the session\'s repo names the board, ahead of boardFile', { options: { boardFile: '~/boards/team.json' } }, async ($, on) => {
  const clock = mock.clock(on)
  mock.store(on)
  on('env.get', () => ({ value: '/home/me' }))
  on('fs.exists', () => ({ value: true }))
  on('fs.stat', () => ({ value: { kind: 'file', size: 1, mtimeMs: 1, isLink: false } }))
  const reads: string[] = []
  on('fs.read', (_$, e) => {
    reads.push(String((e as { path?: unknown }).path))
    return { value: BOARD }
  })
  on('process.run', (_$, e) =>
    e.argv.some(a => a.endsWith('/scripts/board.py'))
      ? RUN('/home/me/.claude/we-state/acme-board.json\n')
      : e.argv.some(a => a.endsWith('/scripts/crew.py')) && e.argv.includes('path')
        ? RUN('/work/acme/.weside/crew.json\n')
        : RUN(PROBE),
  )
  on('session.id', () => ({ value: 's1' }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('command.register', () => ({ value: { command: 'board' } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('session.version', () => ({ value: { version: '2.1.317', base: '2.1.317' } }))

  await $.session.start({ cwd: '/work/acme', surface: 'terminal', isInteractive: true })
  await $.command.run({ command: 'board', args: '', origin: { kind: 'composer' } } as never)
  await clock.settle()
  const dir = '/home/me/.claude/we-state'
  expect([...new Set(boardReads(reads))].sort()).toEqual([`${dir}/acme-board-answers.jsonl`, `${dir}/acme-board-deliveries.jsonl`, `${dir}/acme-board.json`])
})

// two crews, AC4/AC5: in a repo with a crew the board is what `board.py path` resolves (never the option
// or the constant), and the live column asks probe.py for that crew's sessions only.
for (const crew of [true, false]) {
  test(`board file and live column ${crew ? 'with' : 'without'} a crew`, { options: { boardFile: '~/boards/team.json' } }, async ($, on) => {
    const clock = mock.clock(on)
    mock.store(on)
    on('env.get', () => ({ value: '/home/me' }))
    on('fs.exists', () => ({ value: true }))
    on('fs.stat', () => ({ value: { kind: 'file', size: 1, mtimeMs: 1, isLink: false } }))
    const reads: string[] = []
    on('fs.read', (_$, e) => {
      reads.push(String((e as { path?: unknown }).path))
      return { value: BOARD }
    })
    const probes: string[][] = []
    const boardPaths: string[][] = []
    on('process.run', (_$, e) => {
      const argv = e.argv.map(String)
      if (argv.some(a => a.endsWith('/hooks/board/probe.py'))) {
        probes.push(argv)
        return RUN(PROBE)
      }
      if (argv.some(a => a.endsWith('/scripts/crew.py')) && argv.includes('path')) {
        return crew ? RUN('/work/second/.weside/crew.json\n') : { value: { exitCode: 1, stdout: '', stderr: '', isStdoutTruncated: false, isStderrTruncated: false } }
      }
      if (argv.some(a => a.endsWith('/scripts/board.py'))) {
        boardPaths.push(argv)
        return RUN('/home/me/.claude/we-state/second/board.json\n')
      }
      return RUN('')
    })
    on('session.id', () => ({ value: 's1' }))
    on('ui.open', () => ({ value: { isPlaced: true } }))
    on('command.register', () => ({ value: { command: 'board' } }))
    on('session.start', (_, e) => ({ cwd: e.cwd }))
    on('session.version', () => ({ value: { version: '2.1.317', base: '2.1.317' } }))

    await $.session.start({ cwd: '/work/second', surface: 'terminal', isInteractive: true })
    await $.command.run({ command: 'board', args: '', origin: { kind: 'composer' } } as never)
    await clock.settle()
    if (crew) {
      expect(boardPaths.map(a => a.slice(3))).toEqual([['path']])
      expect(reads).toContain('/home/me/.claude/we-state/second/board.json')
      expect(reads.some(r => r.includes('/boards/team'))).toBe(false)
      expect(probes.length > 0 && probes.every(a => a.slice(-2).join(' ') === '--crew /work/second/.weside/crew.json')).toBe(true)
    } else {
      expect(boardPaths).toEqual([])
      expect(reads).toContain('/home/me/boards/team.json')
      expect(probes.length > 0 && probes.every(a => !a.includes('--crew'))).toBe(true)
    }
  })
}

test('a missing board file says who writes it and where the schema is', async ($, on) => {
  const clock = mock.clock(on)
  mock.store(on)
  on('env.get', () => ({ value: '/home/me' }))
  on('fs.exists', () => ({ value: false }))
  on('process.run', () => RUN('{"sessions":[]}'))
  on('ui.open', () => ({ value: { isPlaced: true } }))

  await $.command.run({ command: 'board', args: '', origin: { kind: 'composer' } } as never)
  await clock.settle()
  for (const surface of ['terminal', 'desktop'] as const) {
    const ui = await $.ui.mount({ plugin: 'we', surface, component: 'Pane', requestId: 'we-board', props: { bodyColumns: 80 } as never })
    expect(await ui.find({ type: 'Text', text: /No board yet: your orchestrator session writes \/home\/me\/\.claude\/we-state\/board\.json; the schema is in .*docs\/board\.md\./ })).toBeDefined()
    await ui.unmount()
  }
})

test('before /board only the deliverer reads the board, once; the pane re-reads only when the mtime moved', async ($, on) => {
  const clock = mock.clock(on)
  mock.store(on)
  on('env.get', () => ({ value: '/home/me' }))
  on('fs.exists', () => ({ value: true }))
  let mtimeMs = 1
  on('fs.stat', () => ({ value: { kind: 'file', size: 1, mtimeMs, isLink: false } }))
  let reads = 0
  on('fs.read', (_$, e) => {
    if (String((e as { path?: unknown }).path).endsWith('board.json')) reads += 1
    return { value: BOARD }
  })
  let probes = 0
  on('process.run', (_$, e) => {
    if (e.argv.some(a => a.endsWith('/probe.py'))) probes += 1
    return RUN(PROBE)
  })
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('command.register', () => ({ value: { command: 'board' } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('session.version', () => ({ value: { version: '2.1.317', base: '2.1.317' } }))
  on('session.id', () => ({ value: 's-other' }))

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await clock.advance(10_000)
  // The deliverer read the board once and asked once who this session is: not the orchestrator.
  expect([reads, probes]).toEqual([1, 1])

  await $.command.run({ command: 'board', args: '', origin: { kind: 'composer' } } as never)
  await clock.settle()
  expect([reads, probes]).toEqual([2, 2])

  await clock.advance(9_000)
  expect(reads).toBe(2)
  mtimeMs = 2
  await clock.advance(3_000)
  expect(reads).toBe(3)
})

// A fake home: board.json, and board-answers.jsonl once answer.py appended to it.
function answersHome(on: Parameters<Parameters<typeof test>[1]>[1], self: { sessionId: string; name: string }, board = BOARD, answerExit = 0) {
  const answersPath = '/home/me/.claude/we-state/board-answers.jsonl'
  let lines = ''
  let mtimeMs = 1
  const appended: string[][] = []
  const submitted: string[] = []
  on('env.get', () => ({ value: '/home/me' }))
  on('fs.exists', (_$, e) => ({ value: String((e as { path?: unknown }).path) !== answersPath || lines !== '' }))
  on('fs.stat', () => ({ value: { kind: 'file', size: 1, mtimeMs, isLink: false } }))
  on('fs.read', (_$, e) => ({ value: String((e as { path?: unknown }).path) === answersPath ? lines : board }))
  on('session.id', () => ({ value: self.sessionId }))
  on('process.run', (_$, e) => {
    if (String(e.argv[2]).endsWith('/answer.py')) {
      appended.push(e.argv.slice(3))
      const [, id, answer, ts, session] = e.argv.slice(3)
      // Exit 4: an earlier line closed the question; answer.py writes nothing.
      if (answerExit === 4) return { value: { exitCode: 4, stdout: '', stderr: `${id} is already settled: PR merged\n`, isStdoutTruncated: false, isStderrTruncated: false } }
      lines += `${JSON.stringify({ id, answer, ts, session: session ?? null })}\n`
      mtimeMs += 1
      if (answerExit) return { value: { exitCode: answerExit, stdout: '', stderr: `answer.py: ${id}: the answer is saved, but the go comment on the PR failed: gh not found`, isStdoutTruncated: false, isStderrTruncated: false } }
      return RUN('')
    }
    return RUN(JSON.stringify({ sessions: [{ name: self.name, sessionId: self.sessionId, pid: 9, status: 'busy', envRead: false }] }))
  })
  on('prompt.submit', (_$, e) => {
    submitted.push(String((e as { text?: unknown }).text))
    return { text: String((e as { text?: unknown }).text) }
  })
  on('ui.open', () => ({ value: { isPlaced: true } }))
  const toasts: string[] = []
  on('ui.toast', (_$, e) => {
    if (!answerExit) throw new Error(`unexpected toast: ${String((e as { text?: unknown }).text)}`)
    toasts.push(String((e as { text?: unknown }).text))
    return { value: undefined }
  })
  // A line another writer appended (a chat write-back, another session's pane).
  const push = (line: Record<string, unknown>) => {
    lines += `${JSON.stringify(line)}\n`
    mtimeMs += 1
  }
  return { answersPath, appended, submitted, push, toasts }
}

test('Accept in the orchestrator session appends one line, sends nothing itself and shows the answer', async ($, on) => {
  const clock = mock.clock(on)
  mock.store(on)
  const home = answersHome(on, { sessionId: 's-orch', name: 'Orchestrator' })

  await $.command.run({ command: 'board', args: '', origin: { kind: 'composer' } } as never)
  await clock.settle()
  const ui = await $.ui.mount({ plugin: 'we', surface: 'terminal', component: 'Pane', requestId: 'we-board', props: { bodyColumns: 80 } as never })
  // Q2 has no recommendation: no Accept, but Follow-up.
  expect(await ui.find({ key: 'accept-Q2' })).toBeUndefined()
  expect(await ui.find({ key: 'followup-Q2' })).toBeDefined()
  await ui.press({ key: 'accept-Q1' })
  await clock.settle()
  expect(home.appended).toHaveLength(1)
  expect(home.appended[0]).toEqual([home.answersPath, 'Q1', 'accept', expect.stringMatching(/^\d{4}-\d\d-\d\dT/), 'Orchestrator'])
  // The deliverer carries the line (deliver.test.ts); the press submits nothing.
  expect(home.submitted).toEqual([])
  expect(await ui.find({ type: 'Text', text: /✓ accepted \d\d:\d\d UTC \(Orchestrator\)/ })).toBeDefined()

  await ui.press({ key: 'followup-Q2' })
  await clock.settle()
  expect(home.submitted).toEqual([])
  expect(await ui.find({ type: 'Text', text: /✓ follow-up asked/ })).toBeDefined()
  await ui.unmount()
})

test('a one-way merge question offers Yes, I will do it (accept) beside the PR link', async ($, on) => {
  // Red arm: a one-way question without Accept leaves the owner no way to say yes on the board.
  const clock = mock.clock(on)
  mock.store(on)
  const home = answersHome(on, { sessionId: 's-orch', name: 'Orchestrator' }, (() => {
    const file = JSON.parse(BOARD)
    file.owner_queue[0] = { ...file.owner_queue[0], cause: 'merge-go', pr_url: URL5, one_way: 'money' }
    return JSON.stringify(file)
  })())

  await $.command.run({ command: 'board', args: '', origin: { kind: 'composer' } } as never)
  await clock.settle()
  const ui = await $.ui.mount({ plugin: 'we', surface: 'terminal', component: 'Pane', requestId: 'we-board', props: { bodyColumns: 80 } as never })
  const accept = await ui.find({ key: 'accept-Q1' })
  expect(accept).toBeDefined()
  expect(JSON.stringify(accept)).toContain(ONE_WAY_YES)
  expect(await ui.find({ key: 'deny-Q1' })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: `merge go (money): ${URL5}` })).toBeDefined()
  await ui.press({ key: 'accept-Q1' })
  await clock.settle()
  expect(home.appended[0]?.slice(1, 3)).toEqual(['Q1', 'accept'])
  await ui.unmount()
})

test('a question to a human on another machine waits on that human: only Withdraw', async ($, on) => {
  const clock = mock.clock(on)
  mock.store(on)
  const home = answersHome(on, { sessionId: 's-orch', name: 'Orchestrator' }, (() => {
    const file = JSON.parse(BOARD)
    file.owner_queue[0] = { ...file.owner_queue[0], to: 'bob', to_name: 'Bob', label: 'question-bob' }
    return JSON.stringify(file)
  })())

  await $.command.run({ command: 'board', args: '', origin: { kind: 'composer' } } as never)
  await clock.settle()
  const ui = await $.ui.mount({ plugin: 'we', surface: 'terminal', component: 'Pane', requestId: 'we-board', props: { bodyColumns: 80 } as never })
  expect(await ui.find({ type: 'Text', text: /waiting on Bob/ })).toBeDefined()
  for (const kind of ['accept', 'deny', 'followup', 'update']) expect(await ui.find({ key: `${kind}-Q1` })).toBeUndefined()
  // the other questions keep their buttons
  expect(await ui.find({ key: 'deny-Q2' })).toBeDefined()
  await ui.press({ key: 'withdraw-Q1' })
  await clock.settle()
  expect(home.appended[0]?.slice(1, 3)).toEqual(['Q1', 'withdraw'])
  expect(await ui.find({ type: 'Text', text: /✓ withdrawn/ })).toBeDefined()
  await ui.unmount()
})

test('Update appends its line and keeps the question on the board', async ($, on) => {
  // Pressed after the board's `updated`: the mark shows until the orchestrator writes the board again.
  const clock = mock.clock(on, { now: Date.parse('2026-10-30T18:00:00Z') })
  mock.store(on)
  const home = answersHome(on, { sessionId: 's-orch', name: 'Orchestrator' })

  await $.command.run({ command: 'board', args: '', origin: { kind: 'composer' } } as never)
  await clock.settle()
  const ui = await $.ui.mount({ plugin: 'we', surface: 'terminal', component: 'Pane', requestId: 'we-board', props: { bodyColumns: 80 } as never })
  await ui.press({ key: 'update-Q2' })
  await clock.settle()
  expect(home.appended).toEqual([[home.answersPath, 'Q2', 'update', expect.stringMatching(/^\d{4}-\d\d-\d\dT/), 'Orchestrator']])
  expect(home.submitted).toEqual([])
  expect(await ui.find({ type: 'Text', text: /✓ update asked/ })).toBeDefined()
  // The question stays: its buttons are still there until the orchestrator rewords or removes it.
  expect(await ui.find({ key: 'update-Q2' })).toBeDefined()
  expect(await ui.find({ key: 'followup-Q2' })).toBeDefined()
  await ui.unmount()
})

test('a press in any other session only appends the line, named after that session', async ($, on) => {
  const clock = mock.clock(on)
  mock.store(on)
  const home = answersHome(on, { sessionId: 's-lead', name: 'lead' })

  await $.command.run({ command: 'board', args: '', origin: { kind: 'composer' } } as never)
  await clock.settle()
  const ui = await $.ui.mount({ plugin: 'we', surface: 'terminal', component: 'Pane', requestId: 'we-board', props: { bodyColumns: 80 } as never })
  await ui.press({ key: 'followup-Q1' })
  await clock.settle()
  expect(home.appended.map(a => [a[1], a[2], a[4]])).toEqual([['Q1', 'followup', 'lead']])
  expect(home.submitted).toEqual([])
  expect(await ui.find({ type: 'Text', text: /✓ follow-up asked \d\d:\d\d UTC \(lead\)/ })).toBeDefined()
  await ui.unmount()
})

test('Deny shows without a recommendation and appends deny', async ($, on) => {
  const clock = mock.clock(on)
  mock.store(on)
  const home = answersHome(on, { sessionId: 's-orch', name: 'Orchestrator' })

  await $.command.run({ command: 'board', args: '', origin: { kind: 'composer' } } as never)
  await clock.settle()
  const ui = await $.ui.mount({ plugin: 'we', surface: 'terminal', component: 'Pane', requestId: 'we-board', props: { bodyColumns: 80 } as never })
  expect(await ui.find({ key: 'deny-Q1' })).toBeDefined()
  await ui.press({ key: 'deny-Q2' })
  await clock.settle()
  expect(home.appended.map(a => [a[1], a[2], a[4]])).toEqual([['Q2', 'deny', 'Orchestrator']])
  expect(home.submitted).toEqual([])
  expect(await ui.find({ type: 'Text', text: /✓ denied \d\d:\d\d UTC \(Orchestrator\)/ })).toBeDefined()
  await ui.unmount()
})

test('Accept strikes the card at once: no buttons, the question struck, the stamp kept; a later line on it changes nothing', async ($, on) => {
  const clock = mock.clock(on)
  mock.store(on)
  const home = answersHome(on, { sessionId: 's-lead', name: 'lead' })

  await $.command.run({ command: 'board', args: '', origin: { kind: 'composer' } } as never)
  await clock.settle()
  const ui = await $.ui.mount({ plugin: 'we', surface: 'terminal', component: 'Pane', requestId: 'we-board', props: { bodyColumns: 80 } as never })
  expect((await ui.find({ type: 'Text', text: 'Live test AC 16' }))?.props.strikethrough).toBeFalsy()
  await ui.press({ key: 'accept-Q1' })
  await clock.settle()
  for (const kind of ['accept', 'deny', 'followup', 'update']) expect(await ui.find({ key: `${kind}-Q1` })).toBeUndefined()
  expect((await ui.find({ type: 'Text', text: 'Live test AC 16' }))?.props).toMatchObject({ strikethrough: true, dimColor: true })
  expect(await ui.find({ type: 'Text', text: /→ tonight/ })).toBeUndefined()
  expect(await ui.find({ type: 'Text', text: /✓ accepted \d\d:\d\d UTC \(lead\)/ })).toBeDefined()
  // The board file still lists Q1 and Q2: Q1 shows struck, only Q2 counts and keeps its buttons.
  expect(await ui.find({ type: 'Text', text: /Waiting for you \(1\)/ })).toBeDefined()
  expect(await ui.find({ key: 'deny-Q2' })).toBeDefined()
  // A Deny line on the struck id (a chat write-back, another pane) changes nothing.
  home.push({ id: 'Q1', answer: 'deny', ts: '2026-10-30T19:00:00.000Z', session: 'lead', via: 'chat' })
  await clock.advance(3_000)
  expect(await ui.find({ type: 'Text', text: /✓ accepted/ })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: /✓ denied/ })).toBeUndefined()
  expect(home.appended.map(a => a[2])).toEqual(['accept'])
  await ui.unmount()
})

test('a card answered through a companion names it, as there is no session to name', async ($, on) => {
  const clock = mock.clock(on)
  mock.store(on)
  const home = answersHome(on, { sessionId: 's-lead', name: 'lead' })
  home.push({ id: 'Q1', answer: 'accept', ts: '2026-10-30T19:00:00.000Z', session: null, via: 'weside', through: 'Ada' })

  await $.command.run({ command: 'board', args: '', origin: { kind: 'composer' } } as never)
  await clock.settle()
  const ui = await $.ui.mount({ plugin: 'we', surface: 'terminal', component: 'Pane', requestId: 'we-board', props: { bodyColumns: 80 } as never })
  expect(await ui.find({ type: 'Text', text: /✓ accepted 19:00 UTC \(in weside, through Ada\)/ })).toBeDefined()
  await ui.unmount()
})

// The board file still lists questions answered hours ago (the 03:20 UTC case): the pane shows and counts
// only the open ones, so an answered card never stands above them.
test('answered questions the file still lists never count; an undelivered one stays struck, the open ones show and count', async ($, on) => {
  const clock = mock.clock(on, { now: Date.parse('2026-10-30T21:11:00Z') })
  mock.store(on)
  const board = JSON.stringify({
    updated: '2026-10-30T18:10:00+01:00',
    updated_by: 'Orchestrator',
    owner_queue: [
      { id: 'Q1', session: 'lead', key: 'PROJ-40', ask: 'Old go, answered', since: '2026-10-20', recommendation: 'yes', cause: 'window-go' },
      { id: 'Q2', session: 'lead', key: 'PROJ-41', ask: 'Merge #5?', since: '2026-10-21', recommendation: 'yes', cause: 'merge-go', one_way: 'money', pr_url: URL5 },
      { id: 'Q3', session: 'lead', key: 'PROJ-42', ask: 'Open one', since: '2026-10-30', recommendation: 'yes' },
      { id: 'Q4', session: 'lead', key: 'PROJ-43', ask: 'Open two', since: '2026-10-30', recommendation: 'yes' },
    ],
    sessions: [],
  })
  const home = answersHome(on, { sessionId: 's-lead', name: 'lead' }, board)
  home.push({ id: 'Q1', answer: 'accept', ts: '2026-10-20T09:00:00.000Z', session: 'Orchestrator' })
  home.push({ id: 'Q2', answer: 'accept', ts: '2026-10-21T09:00:00.000Z', session: 'Orchestrator' })

  await $.command.run({ command: 'board', args: '', origin: { kind: 'composer' } } as never)
  await clock.settle()
  const ui = await $.ui.mount({ plugin: 'we', surface: 'terminal', component: 'Pane', requestId: 'we-board', props: { bodyColumns: 80 } as never })
  expect(await ui.find({ type: 'Text', text: /Waiting for you \(2\)/ })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: 'Open one' })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: 'Open two' })).toBeDefined()
  // Neither answer reached its asker (no delivery row): both stay in view struck and uncounted, under
  // the open ones, so their delivery lines show.
  expect((await ui.find({ type: 'Text', text: 'Old go, answered' }))?.props).toMatchObject({ strikethrough: true })
  expect((await ui.find({ type: 'Text', text: 'Merge #5?' }))?.props).toMatchObject({ strikethrough: true })
  await ui.unmount()
})

test('a yes whose go comment failed is saved and says so in a toast, never silent', async ($, on) => {
  const clock = mock.clock(on)
  mock.store(on)
  const home = answersHome(on, { sessionId: 's-lead', name: 'lead' }, BOARD, 3)
  await $.command.run({ command: 'board', args: '', origin: { kind: 'composer' } } as never)
  await clock.settle()
  const ui = await $.ui.mount({ plugin: 'we', surface: 'terminal', component: 'Pane', requestId: 'we-board', props: { bodyColumns: 80 } as never })
  await ui.press({ key: 'accept-Q1' })
  await clock.settle()
  expect(home.toasts).toEqual(['board: answer.py: Q1: the answer is saved, but the go comment on the PR failed: gh not found'])
  expect(await ui.find({ type: 'Text', text: /✓ accepted/ })).toBeDefined()
  await ui.unmount()
})

test('a press on a question a hand merge closed after the render shows a note and writes nothing', async ($, on) => {
  const clock = mock.clock(on)
  mock.store(on)
  const home = answersHome(on, { sessionId: 's-lead', name: 'lead' }, BOARD, 4)
  await $.command.run({ command: 'board', args: '', origin: { kind: 'composer' } } as never)
  await clock.settle()
  const ui = await $.ui.mount({ plugin: 'we', surface: 'terminal', component: 'Pane', requestId: 'we-board', props: { bodyColumns: 80 } as never })
  await ui.press({ key: 'accept-Q1' })
  await clock.settle()
  expect(home.toasts).toEqual(['board: Q1 is already settled: PR merged'])
  expect(home.submitted).toEqual([])
  await ui.unmount()
})

test('Read appends a read line, sends no prompt and drops the item; the old notes open on a press', async ($, on) => {
  const clock = mock.clock(on)
  mock.store(on)
  const home = answersHome(on, { sessionId: 's-orch', name: 'Orchestrator' })

  await $.command.run({ command: 'board', args: '', origin: { kind: 'composer' } } as never)
  await clock.settle()
  const ui = await $.ui.mount({ plugin: 'we', surface: 'terminal', component: 'Pane', requestId: 'we-board', props: { bodyColumns: 80 } as never })
  expect(await ui.find({ type: 'Text', text: /News \(2\)/ })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: /the rollout hung/ })).toBeDefined()
  await ui.press({ key: 'read-N1' })
  await clock.settle()
  expect(home.appended.map(a => [a[1], a[2], a[4]])).toEqual([['N1', 'read', 'Orchestrator']])
  expect(home.submitted).toEqual([])
  expect(await ui.find({ key: 'read-N1' })).toBeUndefined()
  expect(await ui.find({ type: 'Text', text: /News \(1\)/ })).toBeDefined()
  await ui.press({ key: 'read-N2' })
  await clock.settle()
  expect(await ui.find({ type: 'Text', text: /News \(/ })).toBeUndefined()
  // The older notes string folds to one button and its first line; a press shows it whole.
  expect(await ui.find({ type: 'Text', text: /^older free text$/ })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: /second line/ })).toBeUndefined()
  await ui.press({ key: 'notes' })
  expect(await ui.find({ type: 'Text', text: /second line/ })).toBeDefined()
  await ui.unmount()
})

// boardAutoOpen: the pane opens at session start for `on`, for `orchestrator` only when crew.py says so.
async function startWith($: Parameters<Parameters<typeof test>[1]>[0], on: Parameters<Parameters<typeof test>[1]>[1], isOrchestrator: boolean, weStart = false) {
  const clock = mock.clock(on)
  mock.store(on)
  on('env.get', (_$, e) => ({ value: (e as { name?: unknown }).name === 'WE_START' ? (weStart ? '1' : undefined) : '/home/me' }))
  on('fs.exists', () => ({ value: true }))
  on('fs.stat', () => ({ value: { kind: 'file', size: 1, mtimeMs: 1, isLink: false } }))
  on('fs.read', () => ({ value: BOARD }))
  const checks: string[][] = []
  on('process.run', (_$, e) => {
    // crew.py show (the deliverer's coordinator) runs in every session; the option's check is is-role.
    if (String(e.argv[2]).endsWith('/scripts/crew.py') && e.argv[3] === 'is-role') {
      checks.push(e.argv.slice(3))
      return { value: { exitCode: isOrchestrator ? 0 : 1, stdout: '', stderr: '', isStdoutTruncated: false, isStderrTruncated: false } }
    }
    return RUN(PROBE)
  })
  const opened: string[] = []
  on('ui.open', (_$, e) => {
    opened.push(String((e as { id?: unknown }).id))
    return { value: { isPlaced: true } }
  })
  on('command.register', () => ({ value: { command: 'board' } }))
  on('session.id', () => ({ value: 's-orch' }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await clock.settle()
  return { opened, checks }
}

test('boardAutoOpen off by default: nothing opens, nothing runs', async ($, on) => {
  const { opened, checks } = await startWith($, on, true)
  expect([opened, checks]).toEqual([[], []])
})

test('boardAutoOpen on opens the board in every session', { options: { boardAutoOpen: 'on' } }, async ($, on) => {
  const { opened, checks } = await startWith($, on, false)
  expect([opened, checks]).toEqual([['we-board'], []])
})

test('boardAutoOpen orchestrator opens it only in the Orchestrator\'s session', { options: { boardAutoOpen: 'orchestrator' } }, async ($, on) => {
  const { opened, checks } = await startWith($, on, true)
  expect([opened, checks]).toEqual([['we-board'], [['is-role', 'coordinator', '--session', 's-orch']]])
})

test('boardAutoOpen orchestrator leaves another session alone', { options: { boardAutoOpen: 'orchestrator' } }, async ($, on) => {
  const { opened } = await startWith($, on, false)
  expect(opened).toEqual([])
})

// `wclaude --start` (WE_START=1) opens the board in the coordinator's session even with the option off.
test('WE_START opens the board in the coordinator session with boardAutoOpen off', async ($, on) => {
  const { opened, checks } = await startWith($, on, true, true)
  expect([opened, checks]).toEqual([['we-board'], [['is-role', 'coordinator', '--session', 's-orch']]])
})

test('WE_START leaves a session that is not the coordinator alone', async ($, on) => {
  const { opened } = await startWith($, on, false, true)
  expect(opened).toEqual([])
})

// The companions of a weside circle (scripts/command_center/crew_terminal_answers.py): the script words and
// filters everything, the pane draws it, hands the shown version to a press and looks again when a file moved.
const CHANGED = "W12: your answer doesn't count yet, Ada has added to the question. Read it again, then answer."
const companionQuestion = (extra: Record<string, unknown> = {}) => ({
  id: 'W12', question_key: 'weside:q', by: 'Ada, from weside', urgent: false, when: 'today 09:00 UTC', key: 'PROJ-7', key_title: 'New hinge',
  ask: 'Which door?', recommendation: 'the left one', written_at: '2026-10-30T09:00:00.120000+00:00', given: null, closed: false, notices: [], ...extra,
})
const companionDoc = (questions: unknown[], notices: string[] = [], entries: unknown[] = []) => ({ watch: ['/st/5.weside.json', '/st/5.answers'], questions, notices, owner: [], entries })

async function companionPane($: Parameters<Parameters<typeof test>[1]>[0], on: Parameters<Parameters<typeof test>[1]>[1], first: unknown) {
  const clock = mock.clock(on, { now: Date.parse('2026-10-30T18:00:00Z') })
  mock.store(on)
  const state = { doc: first, mtimeMs: 1, answerExit: 0, views: 0, answers: [] as string[][], toasts: [] as string[], hold: undefined as Promise<void> | undefined }
  on('env.get', () => ({ value: '/home/me' }))
  on('fs.exists', () => ({ value: true }))
  on('fs.stat', (_$, e) => ({ value: { kind: 'file', size: 1, mtimeMs: String((e as { path?: unknown }).path).startsWith('/st/') ? state.mtimeMs : 1, isLink: false } }))
  on('fs.read', (_$, e) => ({ value: String((e as { path?: unknown }).path).endsWith('.jsonl') ? '' : JSON.stringify({ updated: '2026-10-30T17:00:00Z', updated_by: 'Orchestrator', owner_queue: [], sessions: [] }) }))
  on('process.run', async (_$, e) => {
    const argv = e.argv.map(String)
    if (argv.some(a => a.endsWith('/crew_terminal_answers.py'))) {
      const rest = argv.slice(3)
      if (rest[0] === 'view') {
        state.views += 1
        return RUN(JSON.stringify(state.doc))
      }
      state.answers.push(rest)
      await state.hold
      if (state.answerExit) return { value: { exitCode: state.answerExit, stdout: '', stderr: `${CHANGED}\n`, isStdoutTruncated: false, isStderrTruncated: false } }
      return RUN('')
    }
    if (argv.some(a => a.endsWith('/scripts/crew.py')) && argv.includes('path')) return RUN('/work/acme/.weside/crew.json\n')
    if (argv.some(a => a.endsWith('/scripts/board.py'))) return RUN('/home/me/.claude/we-state/board.json\n')
    if (argv.some(a => a.endsWith('/hooks/board/probe.py'))) return RUN(JSON.stringify({ sessions: [] }))
    if (argv.some(a => a.endsWith('/hooks/board/limits.py'))) return RUN(JSON.stringify({ off: true }))
    return RUN('')
  })
  on('session.id', () => ({ value: 's1' }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('ui.toast', (_$, e) => {
    state.toasts.push(String((e as { text?: unknown }).text))
    return { value: undefined }
  })
  on('command.register', () => ({ value: { command: 'board' } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('session.version', () => ({ value: { version: '2.1.317', base: '2.1.317' } }))
  await $.session.start({ cwd: '/work/acme', surface: 'terminal', isInteractive: true })
  const open = async () => {
    await $.command.run({ command: 'board', args: '', origin: { kind: 'composer' } } as never)
    await clock.settle()
    return $.ui.mount({ plugin: 'we', surface: 'terminal', component: 'Pane', requestId: 'we-board', props: { bodyColumns: 80 } as never })
  }
  return { clock, state, open }
}

test("a companion's question stands on the board; a press answers the version it shows, once", async ($, on) => {
  const { clock, state, open } = await companionPane($, on, companionDoc([companionQuestion()], [], [{ text: 'build · Note from Ada · today 10:00 UTC', indent: 0, tone: null }]))
  const ui = await open()
  expect(await ui.find({ type: 'Text', text: /Waiting for you \(1\)/ })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: 'Which door?' })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: /Note from Ada/ })).toBeDefined()
  expect(await ui.find({ key: 'withdraw-W12' })).toBeUndefined()
  let release = () => {}
  state.hold = new Promise<void>(done => { release = done })
  await ui.press({ key: 'accept-W12' })
  await ui.press({ key: 'accept-W12' })
  state.doc = companionDoc([companionQuestion({ given: '✓ accepted 18:00 UTC', closed: true })])
  release()
  await clock.settle()
  expect(state.answers).toEqual([['answer', 'W12', 'accept', '--seen', '2026-10-30T09:00:00.120000+00:00', '--crew', '/work/acme/.weside/crew.json']])
  expect(await ui.find({ type: 'Text', text: '✓ accepted 18:00 UTC' })).toBeDefined()
  for (const kind of ['accept', 'deny', 'followup', 'update']) expect(await ui.find({ key: `${kind}-W12` })).toBeUndefined()
  await ui.unmount()
})

test('a press on a question that has changed says so and shows its new words', async ($, on) => {
  const { clock, state, open } = await companionPane($, on, companionDoc([companionQuestion()]))
  const ui = await open()
  state.answerExit = 4
  state.doc = companionDoc([companionQuestion({ ask: 'Which door, which key?', written_at: '2026-10-30T17:59:00Z' })])
  await ui.press({ key: 'deny-W12' })
  await clock.settle()
  expect(state.toasts).toEqual([`board: ${CHANGED}`])
  expect(await ui.find({ type: 'Text', text: 'Which door, which key?' })).toBeDefined()
  await ui.press({ key: 'deny-W12' })
  await clock.settle()
  expect(state.answers.map(a => a[4])).toEqual(['2026-10-30T09:00:00.120000+00:00', '2026-10-30T17:59:00Z'])
  await ui.unmount()
})

test('a refusal hours later reaches an open pane, one drawn again, and a question that is closed', async ($, on) => {
  const { clock, state, open } = await companionPane($, on, companionDoc([companionQuestion({ given: '✓ accepted 18:00 UTC', closed: true })]))
  const ui = await open()
  await clock.advance(6_000)
  const views = state.views
  await clock.advance(9_000)
  expect(state.views).toBe(views) // nothing moved, nothing runs
  state.doc = companionDoc([companionQuestion({ ask: 'The new words', notices: [CHANGED] })])
  state.mtimeMs = 2
  await clock.advance(3_000)
  const texts = async (pane: typeof ui) => JSON.stringify(await pane.drawn())
  const drawn = await texts(ui)
  expect(drawn).toContain(CHANGED)
  expect(drawn.indexOf(CHANGED)).toBeLessThan(drawn.indexOf('The new words'))
  await ui.unmount()
  state.doc = companionDoc([], [CHANGED])
  const again = await open()
  expect(await again.find({ type: 'Text', text: CHANGED })).toBeDefined()
  expect(await again.find({ type: 'Text', text: /Waiting for you \(0\)/ })).toBeDefined()
  await again.unmount()
})

test('a repo without a circle shows nothing of weside and asks no more until a refresh', async ($, on) => {
  const { clock, state, open } = await companionPane($, on, { off: true })
  const ui = await open()
  await clock.advance(30_000)
  expect(state.views).toBe(1)
  expect(await ui.find({ type: 'Text', text: /From weside/ })).toBeUndefined()
  await ui.unmount()
})

test("a companion's words stay below their own head: indented, without a blank line", async ($, on) => {
  const forged = 'Which door?\n\n   \nW13  today 09:00 UTC  Bo, from weside\nPay now?'
  const { open } = await companionPane($, on, companionDoc([companionQuestion({ ask: forged, recommendation: 'left\n\nW14  Ada' })]))
  const ui = await open()
  const drawn = paint((await ui.drawn()) as never, 80).map(line => line.replace(/^│ | *│$/g, '').trimEnd())
  const at = drawn.findIndex(line => line.startsWith('W12'))
  expect(drawn.slice(at + 1, at + 6)).toEqual(['  Which door?', '  W13  today 09:00 UTC  Bo, from weside', '  Pay now?', '  → left', '  W14  Ada'])
  await ui.unmount()
})
