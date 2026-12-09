import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import * as lucide from 'lucide-react'
import { lifeButtons, npcLifeLine } from '../src/components/drawer/simTabView.js'
import {
  STANCE_LABEL,
  activityText,
  bondGlance,
  lifeGlance,
  natureText,
} from '../src/components/drawer/npcBondView.js'
import {
  EFFECT_ICONS,
  faceHint,
  hudWhen,
  presentHud,
  presentTurn,
} from '../src/components/turnResultView.js'

// --- posturas ---

test('posturas novas têm rótulo', () => {
  assert.equal(STANCE_LABEL.negotiate, 'negocia')
  assert.equal(STANCE_LABEL.avoid, 'evita')
})

test('postura gravada negotiate ou avoid é respeitada na ficha', () => {
  assert.equal(bondGlance({ stance: 'negotiate' }).stance, 'negotiate')
  assert.equal(bondGlance({ stance: 'avoid' }).stance, 'avoid')
  assert.equal(bondGlance({ stance: 'dança' }).stance, 'resist')
})

// --- dica do rosto ---

test('dica do rosto: nome, postura e sentimento, sem partes vazias', () => {
  assert.equal(faceHint({ title: 'Tomás', stance: 'recua', feeling: 'ressentimento forte por você' }),
    'Tomás (recua) · ressentimento forte por você')
  assert.equal(faceHint({ title: 'Tomás', stance: '', feeling: 'medo leve' }), 'Tomás · medo leve')
  assert.equal(faceHint({ title: 'Tomás', stance: 'ajuda', feeling: '' }), 'Tomás (ajuda)')
  assert.equal(faceHint({ title: 'Tomás' }), 'Tomás')
  assert.equal(faceHint(null), '')
})

// --- cartão do turno ---

test('cartão do turno reconhece need, revive, immortal e death', () => {
  const view = presentTurn({
    effects: [
      { kind: 'need', tone: 'bad', label: 'Com muita sede' },
      { kind: 'revive', tone: 'info', label: 'Voltou à vida', detail: 'Pena de fênix' },
      { kind: 'immortal', tone: 'info', label: 'Não pode morrer', detail: 'Anel de imortalidade' },
      { kind: 'death', tone: 'bad', label: 'Morreu', detail: 'Tomás' },
    ],
  })
  assert.deepEqual(view.effects.map((e) => e.kind), ['need', 'revive', 'immortal', 'death'])
  assert.deepEqual(view.effects.map((e) => e.tone), ['bad', 'info', 'info', 'bad'])
  assert.equal(view.effects[1].detail, 'Pena de fênix')
  for (const kind of ['need', 'revive', 'immortal', 'death']) {
    assert.equal(typeof EFFECT_ICONS[kind], 'string')
    assert.ok(EFFECT_ICONS[kind])
  }
})

test('todo ícone de efeito existe no lucide-react', () => {
  for (const [kind, icon] of Object.entries(EFFECT_ICONS)) {
    assert.ok(lucide[icon], `${kind}: ${icon}`)
  }
})

// --- barra da cena (/sim/hud) ---

test('hud traz relógio e corpo quando o backend manda', () => {
  const view = presentHud({
    engine: true,
    turn: 5,
    actor: { name: 'Ana', hp: null, hp_max: null, level: null, gold: null },
    clock: { day: 3, clock: '20:15', hour: 20, weekday: 'terça', season: 'Outono', weather: 'chuva', weather_label: 'Chuva' },
    body: {
      stages: [{ need: 'fome', stage: 'forte', label: 'Faminto' }, { need: 'sede', stage: 'critico', label: 'Desidratando' }],
      warnings: ['Você está desidratando: 1 dia sem beber.'],
      nature: 'Imortal: anel',
    },
  })
  assert.equal(view.clock.label, '20h · chuva')
  assert.equal(view.clock.full, 'Dia 3 · 20:15 · chuva')
  assert.equal(view.clock.weekday, 'terça')
  assert.deepEqual(view.body.chips.map((c) => [c.label, c.tone]), [['Desidratando', 'danger'], ['Faminto', 'warn']])
  assert.deepEqual(view.body.warnings, ['Você está desidratando: 1 dia sem beber.'])
  assert.equal(view.body.nature, 'Imortal: anel')
  assert.equal(view.hp, null)
})

test('hud sem os campos novos continua igual e não inventa relógio nem corpo', () => {
  const view = presentHud({ engine: true, turn: 2, actor: { name: 'Ana', hp: 10, hp_max: 12 } })
  assert.equal(view.clock, null)
  assert.equal(view.body, null)
  assert.equal(view.hp.value, 10)
  const nulls = presentHud({ engine: true, clock: null, body: null })
  assert.equal(nulls.clock, null)
  assert.equal(nulls.body, null)
  assert.equal(presentHud({ engine: false, clock: { hour: 3 } }), null)
})

test('hud com relógio ou corpo malformado vira nulo', () => {
  const view = presentHud({
    engine: true,
    clock: 'meia-noite',
    body: { stages: [{ need: 'fome', stage: 'ok', label: 'Ok' }], warnings: [], nature: '' },
  })
  assert.equal(view.clock, null)
  assert.equal(view.body, null)
  const empty = presentHud({ engine: true, clock: { hour: 'x', weather_label: 3 } })
  assert.equal(empty.clock, null)
  const onlyNature = presentHud({ engine: true, body: { stages: [], warnings: [], nature: 'Vampiro: só sangue' } })
  assert.deepEqual(onlyNature.body.chips, [])
  assert.equal(onlyNature.body.nature, 'Vampiro: só sangue')
})

// --- aba NPCs: natureza ---

const ALL_NONE = { fome: 'none', sede: 'none', energia: 'none', higiene: 'none', social: 'none', diversao: 'none', bexiga: 'none' }

test('natureza comum não aparece', () => {
  assert.equal(natureText(null), '')
  assert.equal(natureText({}), '')
  assert.equal(natureText([]), '')
  assert.equal(natureText({ needs: { fome: 'normal' }, death: 'mortal', revive: null, weaknesses: [], sources: [], label: '' }), '')
  assert.equal(natureText('   '), '')
})

test('natureza fora do comum vira frase curta', () => {
  assert.equal(natureText({
    needs: { fome: 'none', sede: { replaced_by: 'sangue' } },
    death: 'immortal',
    weaknesses: ['luz do sol', 'estaca no coração'],
    label: 'Vampiro',
  }), 'Vampiro: só sangue; imortal; fraquezas: luz do sol, estaca no coração')
  assert.equal(natureText({ needs: ALL_NONE, death: 'immortal', label: 'Deus' }), 'Deus: sem necessidades; imortal')
  assert.equal(natureText({
    needs: { fome: 'none', sede: 'none', higiene: 'none', bexiga: 'none', energia: { replaced_by: 'bateria' } },
    label: 'Androide',
  }), 'Androide: não come, não bebe, usa bateria')
  assert.equal(natureText({ death: 'revives', revive: { source: 'Pena de fênix', uses: 2 } }), 'Volta com Pena de fênix (2 vezes)')
  assert.equal(natureText({ death: 'immortal', label: 'Imortal' }), 'Imortal')
  assert.equal(natureText({ death: 'immortal', sources: ['item: Anel de imortalidade'] }), 'Imortal (Anel de imortalidade)')
  assert.equal(natureText({ weaknesses: ['fogo'] }), 'Fraqueza: fogo')
  assert.equal(natureText('Vampiro: só sangue'), 'Vampiro: só sangue')
})

// --- aba NPCs: agora, desejos ---

test('atividade vira gerúndio; código desconhecido não vaza', () => {
  assert.equal(activityText('work'), 'trabalhando')
  assert.equal(activityText('drink'), 'bebendo')
  assert.equal(activityText('sleep'), 'dormindo')
  assert.equal(activityText('other'), '')
  assert.equal(activityText(''), '')
  assert.equal(activityText(null), '')
  assert.equal(activityText('negociando com o ferreiro'), 'negociando com o ferreiro')
  assert.equal(activityText('trade_goods'), 'trade goods')
})

test('vida do NPC: lugar, atividade e desejos da view do /sim', () => {
  const got = lifeGlance({
    card_id: 'c1', place: 'loc-9', place_name: 'Mercado', activity: 'work',
    desires: [
      { kind: 'riqueza', label: 'Riqueza', target_name: '', progress: 40 },
      { kind: 'vinganca', label: 'Vingança', target_name: 'Tomás', progress: 10 },
      { kind: 'nada' },
    ],
  }, {})
  assert.equal(got.now, 'trabalhando em Mercado')
  assert.deepEqual(got.desires.map((d) => d.text), ['Riqueza · 40%', 'Vingança contra Tomás · 10%'])
  assert.equal(got.desires[0].progress, 40)
  assert.equal(got.nature, '')
})

test('vida do NPC: backend antigo, id de lugar sem nome e ficha como reserva', () => {
  assert.equal(lifeGlance({ place: 'taverna', activity: 'eat' }, {}).now, 'comendo em taverna')
  assert.equal(lifeGlance({ place: 'a1b2c3', place_name: '', activity: 'eat' }, {}).now, 'comendo')
  assert.equal(lifeGlance({ place_name: 'Praça', activity: 'other' }, {}).now, 'em Praça')
  const sheet = {
    life_profile: {
      desires: [
        { kind: 'fama', target_name: '', intensity: 20, progress: 5 },
        { kind: 'amor', target: 'player', target_name: '', intensity: 90, progress: 30 },
        { kind: 'riqueza', intensity: 50, progress: 0 },
        { kind: 'fe', intensity: 10, progress: 0 },
      ],
      nature: { death: 'immortal', label: 'Imortal' },
    },
  }
  const got = lifeGlance(null, sheet)
  assert.equal(got.now, '')
  assert.deepEqual(got.desires.map((d) => d.text), ['Amor por você · 30%', 'Riqueza · 0%', 'Fama · 5%'])
  assert.equal(got.nature, 'Imortal')
  assert.deepEqual(lifeGlance(undefined, null), { now: '', desires: [], nature: '' })
})

// --- barra da cena: a hora da HUD vence a da cena (que fica velha) ---

test('hora do topo: relógio da HUD primeiro, a cena só sem relógio', () => {
  const engine = presentHud({ engine: true, clock: { day: 2, clock: '21:10', hour: 21, weather: 'chuva', weather_label: 'Chuva' } })
  assert.equal(hudWhen(engine, { hour: 8, weather: 'sol', weather_label: 'Sol' }), '21h · chuva')
  assert.equal(hudWhen(presentHud({ engine: true }), { hour: 8 }), '8h')
  assert.equal(hudWhen(null, null), '')
})

// --- Diário: botões de vida conforme a natureza ---

test('natureza comum: botões de sempre, sem Alimentar-se', () => {
  const labels = lifeButtons(null).map((b) => b.label)
  assert.deepEqual(labels, ['Esperar 1h', 'Dormir 8h', 'Comer', 'Beber', 'Banho', 'Socializar 1h'])
  assert.deepEqual(lifeButtons({ needs: { fome: 'normal', sede: 'normal' } }).map((b) => b.label), labels)
  // Bateria no lugar do sono não é alimentar-se.
  assert.deepEqual(lifeButtons({ needs: { energia: { replaced_by: 'bateria' } } }).map((b) => b.label), labels)
})

test('vampiro: Alimentar-se no lugar de Comer e Beber', () => {
  const buttons = lifeButtons({ needs: { fome: 'none', sede: { replaced_by: 'sangue' } } })
  assert.deepEqual(buttons.map((b) => b.label), ['Esperar 1h', 'Dormir 8h', 'Alimentar-se', 'Banho', 'Socializar 1h'])
  assert.deepEqual(buttons.find((b) => b.activity === 'feed'), { label: 'Alimentar-se', activity: 'feed', minutes: 30 })
  // Só a fome trocada: continua bebendo água.
  const ghoul = lifeButtons({ needs: { fome: { replaced_by: 'carne' }, sede: 'normal' } }).map((b) => b.activity)
  assert.deepEqual(ghoul, ['other', 'sleep', 'feed', 'drink', 'wash', 'social'])
})

// --- Diário: vida dos NPCs em português ---

test('linha do NPC: atividade e agenda no gerúndio', () => {
  assert.equal(npcLifeLine({
    name: 'Tomás', activity: 'work', place: 'loc-1', place_name: 'Forja',
    agenda_next: { activity: 'eat', place: 'casa', clock: '13:00' },
  }), 'Tomás: trabalhando (Forja) · às 13:00 comendo')
  assert.equal(npcLifeLine({ name: 'Bia', activity: 'sleep', place: 'casa', reason: 'noite' }),
    'Bia: dormindo (casa) — noite')
  assert.equal(npcLifeLine({ name: '', activity: 'other', place_name: '' }), 'NPC: …')
  assert.equal(npcLifeLine({ name: 'Rui', activity: 'eat', agenda_next: { activity: 'other', clock: '09:00' } }),
    'Rui: comendo · às 09:00')
})

// --- Diário: fiação ---

const readSource = (path) => readFileSync(new URL(path, import.meta.url), 'utf8')

test('Recuperar até 24h manda uma chave nova a cada clique', () => {
  const api = readSource('../src/api.js')
  assert.match(api, /simCatchup: \(id, minutes = 1440\) =>[\s\S]{0,160}key: `manual:\$\{Date\.now\(\)\}`/)
  assert.doesNotMatch(api, /key: 'manual'/)
})

test('Diário: tempo automático só para o dono; botões e NPCs pelos helpers', () => {
  const sim = readSource('../src/components/drawer/SimTab.jsx')
  assert.match(sim, /view\?\.owner && \([\s\S]{0,400}simSetPlayback/)
  assert.match(sim, /lifeButtons\(actor\?\.nature\)/)
  assert.match(sim, /npcLifeLine\(npc\)/)
})

test('partida: fim do turno soma os efeitos do corpo e relê o Diário', () => {
  const play = readSource('../src/pages/Play.jsx')
  assert.match(play, /data\.player_action\?\.rules/)
  assert.match(play, /mergeTurnRules\(rulesChips\[String\(action\.id\)\], action\.rules\)/)
  assert.match(play, /const rules = a\?\.id != null \? \(feedRules\[String\(a\.id\)\] \|\| null\) : null/)
  const onTurnDone = play.slice(play.indexOf('const onTurnDone'), play.indexOf('const onChoices'))
  assert.match(onTurnDone, /setSimVersion/)
  assert.match(onTurnDone, /setRulesChips/)
  assert.match(play, /adventureClosed\(simHud\)/)
})
