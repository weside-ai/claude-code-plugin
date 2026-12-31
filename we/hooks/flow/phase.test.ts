import { expect, test } from 'claude-code/testing'

import * as phaseModule from './phase'
import { checksPhase, parsePlans, phaseOf } from './phase'
import type { Pr } from './phase'

const pr = (state: Pr['state'], checks: Pr['statusCheckRollup'] = []): Pr => ({
  number: 1, state, headRefName: 'feat/PROJ-1-x', title: 'x', autoMergeRequest: null, statusCheckRollup: checks,
})

test('phase follows the master state table, first match wins', async () => {
  expect(phaseOf({ prs: [], aheadBranches: [] })).toBe('idea')
  expect(phaseOf({ plan: { key: 'PROJ-1', title: '' }, prs: [], aheadBranches: [] })).toBe('draft')
  expect(phaseOf({ plan: { key: 'PROJ-1', title: '', status: 'approved' }, prs: [], aheadBranches: [] })).toBe('refined')
  expect(phaseOf({ prs: [], aheadBranches: ['feat/PROJ-1-x'] })).toBe('dev')
  expect(phaseOf({ prs: [pr('OPEN', [{ name: 'CI Summary', status: 'IN_PROGRESS', conclusion: null }])], aheadBranches: [] })).toBe('ci')
  expect(phaseOf({ prs: [pr('CLOSED'), pr('MERGED')], aheadBranches: ['feat/PROJ-1-x'] })).toBe('merged')
})

test('an open follow-up PR outranks the merged ones before it', async () => {
  const prs = [pr('MERGED'), { ...pr('OPEN', [{ name: 'CI Summary', status: 'IN_PROGRESS', conclusion: null }]), number: 3 }]
  expect(phaseOf({ prs, aheadBranches: [] })).toBe('ci')
  const stages = phaseModule.stagesOf({ prs, aheadBranches: [], ahead: 2 })
  expect(stages.find(s => s.name === 'PR')?.note).toBe('#3 · earlier #1 ✓')
  expect(stages.find(s => s.name === 'Merge')?.light).toBe('todo')
})

test('a red Codex Review is advisory, any other red check is not', async () => {
  expect(checksPhase([{ name: 'Codex Review', status: 'COMPLETED', conclusion: 'FAILURE' }, { name: 'CI Summary', status: 'COMPLETED', conclusion: 'SUCCESS' }])).toBe('ready')
  expect(checksPhase([{ name: 'Claude Review', status: 'COMPLETED', conclusion: 'FAILURE' }])).toBe('ci-red')
  expect(checksPhase([{ context: 'legacy', state: 'PENDING' }])).toBe('ci')
})

test('parsePlans reads key, status and title from git grep output', async () => {
  const out = [
    'origin/main:docs/plans/PROJ-12-story.md:story: PROJ-12',
    'origin/main:docs/plans/PROJ-12-story.md:epic: PROJ-10',
    'origin/main:docs/plans/PROJ-12-story.md:status: approved',
    'origin/main:docs/plans/PROJ-12-story.md:# Plan: Discord groups like Telegram',
  ].join('\n')
  expect(parsePlans(out)).toEqual([{ key: 'PROJ-12', title: 'Discord groups like Telegram', status: 'approved', epic: 'PROJ-10' }])
})

test('stages: a story on an open PR with red CI and a green Claude review', async () => {
  const stages = phaseModule.stagesOf({
    plan: { key: 'PROJ-1', title: '', status: 'approved' },
    prs: [{ ...pr('OPEN', [
      { name: 'CI Summary', status: 'COMPLETED', conclusion: 'FAILURE' },
      { name: 'Claude Review', status: 'COMPLETED', conclusion: 'SUCCESS' },
      { name: 'Codex Review', status: 'COMPLETED', conclusion: 'FAILURE' },
    ]), autoMergeRequest: { enabledAt: 'x' } }],
    aheadBranches: ['feat/PROJ-1-x'],
    ahead: 3,
  })
  expect(stages.map(s => `${s.name}:${s.light}`)).toEqual([
    'Plan:done', 'Approval:done', 'Build:done', 'PR:done', 'CI:red', 'Review:done', 'Merge:active',
  ])
  expect(stages[4]?.note).toContain('CI Summary')
  expect(stages[5]?.note).toContain('Codex ✗ (advisory)')
})

test('stages: a draft plan waits for approval, nothing built yet', async () => {
  const stages = phaseModule.stagesOf({ plan: { key: 'PROJ-1', title: '', status: 'draft' }, prs: [], aheadBranches: [], ahead: 0 })
  expect(stages.map(s => s.light)).toEqual(['done', 'active', 'todo', 'todo', 'todo', 'todo', 'todo'])
})

test('keysIn finds each ticket key once, in order', async () => {
  expect(phaseModule.keysIn('feat/PROJ-12-discord and PROJ-10, PROJ-12')).toEqual(['PROJ-12', 'PROJ-10'])
  expect(phaseModule.keysIn('main, utf-8')).toEqual([])
  expect(phaseModule.keysIn('feat/MY_APP-3-x, AB2-7')).toEqual(['MY_APP-3', 'AB2-7'])
  expect(phaseModule.keysIn('feat/proj-12-x', 'PROJ')).toEqual(['PROJ-12'])
})

// The master's refine lane sets `status: approved` in the commit that puts the plan on the
// default branch (pinned in prose by scripts/test_l0_lines.py, row R1): /flow then shows Build next.
test('stages: a plan the master lane committed waits for Build, not Approval', async () => {
  const out = [
    'origin/main:docs/plans/PROJ-7-story.md:story: PROJ-7',
    'origin/main:docs/plans/PROJ-7-story.md:status: approved',
    'origin/main:docs/plans/PROJ-7-story.md:# Plan: x',
  ].join('\n')
  const [plan] = parsePlans(out)
  expect(phaseOf({ plan, prs: [], aheadBranches: [] })).toBe('refined')
  const stages = phaseModule.stagesOf({ plan, prs: [], aheadBranches: [], ahead: 0 })
  expect(stages.slice(0, 3).map(s => `${s.name}:${s.light}`)).toEqual(['Plan:done', 'Approval:done', 'Build:todo'])
  expect(stages[2]?.note).toBe('ready; no worker started yet')
})
