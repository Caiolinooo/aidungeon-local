import assert from 'node:assert/strict'
import test from 'node:test'
import {
  effectView,
  ladderSteps,
  outcomeView,
  presentHud,
  presentTurn,
} from '../src/components/turnResultView.js'

test('cartão do turno ignora kind desconhecido e chaves fora do contrato', () => {
  const view = presentTurn({
    turn: 12,
    outcome: { tier: 'success', name: 'Sucesso', success: true, rank: 6, ladder: 8 },
    effects: [
      { kind: 'hp', tone: 'bad', label: '-4 PV', delta: -4, detail: '11/15' },
      { kind: 'segredo', tone: 'good', label: 'não deve aparecer' },
      { kind: 'xp', tone: 'estranho', label: '+25 XP' },
      { kind: 'gold', tone: 'good', label: '' },
    ],
    block: 'texto do narrador',
    flags: { oculto: true },
  })
  assert.equal(view.turn, 12)
  assert.equal(view.outcome.name, 'Sucesso')
  assert.equal(view.outcome.rank, 6)
  assert.deepEqual(view.effects.map((e) => e.kind), ['hp', 'xp'])
  assert.equal(view.effects[0].icon, 'Heart')
  assert.equal(view.effects[0].detail, '11/15')
  assert.equal(view.effects[1].tone, 'neutral')
  assert.equal(JSON.stringify(view).includes('narrador'), false)
  assert.equal(JSON.stringify(view).includes('oculto'), false)
})

test('sem desfecho e sem efeitos não há cartão', () => {
  assert.equal(presentTurn(null), null)
  assert.equal(presentTurn({ steps: [{ text: 'x' }], outcome: null }), null)
  assert.equal(presentTurn({ effects: [{ kind: 'nada', label: 'x' }] }), null)
})

test('rank ausente vem do tier; escala marca a faixa atual', () => {
  const outcome = outcomeView({ tier: 'critical_failure', name: 'Falha crítica', success: false })
  assert.equal(outcome.rank, 2)
  assert.equal(outcome.ladder, 8)
  const steps = ladderSteps(2, 8)
  assert.equal(steps.length, 8)
  assert.deepEqual(steps.filter((s) => s.current).map((s) => s.index), [2])
  assert.deepEqual(steps.filter((s) => s.reached).map((s) => s.index), [1, 2])
  assert.equal(steps[0].colorClass, 'bg-danger-700')
  assert.equal(steps[7].colorClass, 'bg-accent-gld')
})

test('desfecho sem nome é descartado e rank é limitado à escala', () => {
  assert.equal(outcomeView({ tier: 'success' }), null)
  assert.equal(outcomeView({ name: 'X', rank: 99, ladder: 8 }).rank, 8)
})

test('rótulos longos são cortados', () => {
  const view = effectView({ kind: 'item_gained', tone: 'good', label: 'a'.repeat(100), detail: 'b'.repeat(200) })
  assert.equal(view.label.length, 60)
  assert.equal(view.detail.length, 80)
  assert.equal(view.prefix, 'Obtido')
})

test('hud sem motor ou indisponível não mostra widgets do motor', () => {
  assert.equal(presentHud(null), null)
  assert.equal(presentHud({ engine: false, turn: 3 }), null)
})

test('hud com motor monta PV, nível, ouro e missão', () => {
  const view = presentHud({
    engine: true,
    turn: 12,
    actor: { name: 'Ana', hp: 3, hp_max: 15, down: false, level: 3, xp: 300, next_xp: 600, gold: 42, currency: 'Ouro' },
    here: { card_id: 'abc', title: 'Porto Velho', region: 'Costa' },
    quest: { id: 'q1', title: 'O farol apagado', status: 'accepted', progress: { value: 2, target: 3 } },
    quests_open: 2,
    foes: [{ name: 'Bandido', hp: 3, hp_max: 9 }],
    ended: null,
  })
  assert.equal(view.turn, 12)
  assert.equal(view.here, 'Porto Velho')
  assert.equal(view.hp.low, true)
  assert.equal(view.level.pct, 0.5)
  assert.equal(view.gold.value, 42)
  assert.equal(view.quest.progress, '2/3')
  assert.deepEqual(view.foes, ['Bandido'])
  assert.equal(view.ended, false)
})

test('hud sem personagem no motor não inventa números', () => {
  const view = presentHud({ engine: true, turn: 0, actor: null, here: null, quest: null })
  assert.equal(view.turn, null)
  assert.equal(view.hp, null)
  assert.equal(view.level, null)
  assert.equal(view.gold, null)
  assert.equal(view.quest, null)
})

test('hud com PV, XP e ouro nulos (Modo Vida sem pack) não mostra 0/0', () => {
  const view = presentHud({
    engine: true,
    turn: 4,
    actor: { name: 'Ana', hp: null, hp_max: null, level: 3, xp: 340, next_xp: null, gold: null },
  })
  assert.equal(view.hp, null)
  assert.equal(view.gold, null)
  assert.equal(view.level.next, null)
  assert.equal(view.level.pct, null)
})
