import { kitLabel, startTraits } from './worldStartJourney.js'
import { heroFacts } from './heroView.js'

const input = 'rounded bg-zinc-800 p-2'

// part: sem valor = formulário inteiro (Nova aventura); 'mode' ou 'character'
// mostram só aquela parte, para a jornada em etapas de começar um mundo.
// heroes: heróis salvos da conta (só a etapa Personagem usa); mundo simples, sem
// resumo, também aceita herói salvo.
export default function StartingCharacter({ summary, value, onChange, part, heroes = [] }) {
  function update(patch) { onChange({ ...value, ...patch }) }
  function choosePreset(name) { onChange({initial_mode: value.initial_mode, premade_name: name || undefined}) }
  function chooseHero(id) { onChange({initial_mode: value.initial_mode, hero_id: id, hero_carry: value.hero_carry || undefined}) }
  if (part === 'character') return <CharacterChoice summary={summary || {}} value={value} update={update}
    choosePreset={choosePreset} chooseHero={chooseHero} heroes={heroes} />
  if (!summary) return null
  const presets = summary.premade || []
  const selected = value.premade_name || ''
  const classes = startTraits(summary)
  if (part === 'mode') return <ModeChoice summary={summary} value={value} update={update} />
  return <fieldset className="flex flex-col gap-2 text-sm">
    <legend className="mb-2 font-semibold">Personagem e dificuldade</legend>
    <label className="flex flex-col gap-1">Modo de jogo
      <select className={input} value={value.initial_mode || ''} onChange={e => update({initial_mode: e.target.value})}>
        <option value="">Padrão do mundo</option>
        {summary.mode_options?.map(mode => <option key={mode.id} value={mode.id}>{mode.name}</option>)}
      </select>
    </label>
    <label className="flex flex-col gap-1">Personagem inicial
      <select className={input} value={selected} onChange={e => choosePreset(e.target.value)}>
        <option value="">{summary.custom_allowed === false ? 'Escolher durante a aventura' : 'Criar meu personagem'}</option>
        {presets.map(hero => <option key={hero.name} value={hero.name}>{hero.name}</option>)}
      </select>
    </label>
    {selected && <span className="text-xs text-zinc-400">{presets.find(hero => hero.name === selected)?.description}</span>}
    {!selected && summary.custom_allowed !== false && <CustomHero value={value} update={update} />}
    {!selected && summary.custom_allowed !== false && classes.length > 0 && <label className="flex flex-col gap-1">Classe ou traço inicial
      <select className={input} value={value.starting_trait || ''} onChange={e => update({starting_trait: e.target.value || undefined})}>
        <option value="">Escolher durante a aventura</option>
        {classes.map(trait => <option key={trait.name} value={trait.name}>{trait.category ? `${trait.category}: ${trait.name}` : trait.name}</option>)}
      </select>
      {value.starting_trait && <span className="text-xs text-zinc-400">{kitLabel(classes.find(trait => trait.name === value.starting_trait))}</span>}
    </label>}
  </fieldset>
}

function CustomHero({ value, update, roomy = false }) {
  const field = roomy ? 'rounded-lg border border-subtle bg-surface p-2.5 text-primary' : input
  return <>
    <label className="flex flex-col gap-1">Nome (opcional)
      <input className={field} maxLength={80} value={value.character_name || ''}
        onChange={e => update({character_name: e.target.value || undefined})}/>
    </label>
    {value.character_name && <label className="flex flex-col gap-1">História do personagem
      <textarea className={field} rows={roomy ? 4 : undefined} maxLength={1200} value={value.character_background || ''}
        onChange={e => update({character_background: e.target.value})}/>
    </label>}
  </>
}

const card = (on) => `flex cursor-pointer items-start gap-3 rounded-xl border p-3 transition focus-within:outline focus-within:outline-2 focus-within:outline-offset-2 focus-within:outline-accent-pri ${
  on ? 'border-accent-pri bg-accent-pri/10' : 'border-subtle hover:border-accent-pri/50 hover:bg-surface'
}`

function OptionCard({ name, checked, onSelect, title, hint }) {
  return <label className={card(checked)}>
    <input type="radio" name={name} checked={checked} onChange={onSelect} className="mt-1 accent-accent-600" />
    <span className="min-w-0">
      <span className="block text-sm font-medium text-primary">{title}</span>
      {hint && <span className="line-clamp-3 text-xs text-muted">{hint}</span>}
    </span>
  </label>
}

function ModeChoice({ summary, value, update }) {
  const current = value.initial_mode || ''
  return <div className="flex flex-col gap-2" role="radiogroup" aria-label="Modo de jogo">
    <OptionCard name="journey-mode" checked={current === ''} onSelect={() => update({initial_mode: ''})}
      title="Sugerido pelo autor" hint="O modo inicial que o autor deixou para este mundo." />
    {(summary.mode_options || []).map(mode => <OptionCard key={mode.id} name="journey-mode"
      checked={current === mode.id} onSelect={() => update({initial_mode: mode.id})} title={mode.name} />)}
  </div>
}

function CharacterChoice({ summary, value, update, choosePreset, chooseHero, heroes }) {
  const presets = summary.premade || []
  const selected = value.premade_name || ''
  const custom = summary.custom_allowed !== false
  const saved = custom ? heroes : []
  const usingSaved = !selected && Boolean(value.hero_id) && saved.some(hero => hero.id === value.hero_id)
  const creating = !selected && !usingSaved
  return <div className="flex flex-col gap-3 text-sm">
    <div className="flex flex-col gap-2" role="radiogroup" aria-label="Personagem inicial">
      {(custom || presets.length > 0) && <OptionCard name="journey-hero" checked={creating}
        onSelect={() => choosePreset('')}
        title={custom ? 'Criar meu personagem' : 'Escolher durante a aventura'}
        hint={custom ? 'Dê um nome agora ou deixe para a primeira cena.' : 'O mundo pede um dos personagens prontos; você escolhe na primeira cena.'} />}
      {saved.length > 0 && <OptionCard name="journey-hero" checked={usingSaved}
        onSelect={() => chooseHero(saved[0].id)} title="Usar herói salvo"
        hint="Um personagem seu de outra aventura, com nome, história, retrato e voz." />}
      {presets.map(hero => <OptionCard key={hero.name} name="journey-hero" checked={selected === hero.name}
        onSelect={() => choosePreset(hero.name)} title={hero.name} hint={hero.description} />)}
    </div>
    {creating && custom && <div className="flex flex-col gap-3 text-secondary"><CustomHero value={value} update={update} roomy /></div>}
    {creating && custom && <TraitChoice summary={summary} value={value} update={update} />}
    {usingSaved && <SavedHeroChoice heroes={saved} value={value} update={update} />}
  </div>
}

// Uma classe ou traço do mundo já na criação; o resto o jogador escolhe jogando.
function TraitChoice({ summary, value, update }) {
  const traits = startTraits(summary)
  if (!traits.length) return null
  const current = traits.some(trait => trait.name === value.starting_trait) ? value.starting_trait : ''
  const groups = []
  for (const trait of traits) {
    const label = trait.category || 'Traços'
    const group = groups.find(g => g.label === label)
    if (group) group.traits.push(trait)
    else groups.push({ label, traits: [trait] })
  }
  return <fieldset className="flex flex-col gap-2">
    <legend className="mb-1 text-sm font-medium text-primary">Classe ou traço inicial</legend>
    <OptionCard name="journey-trait" checked={!current} onSelect={() => update({starting_trait: undefined})}
      title="Decidir depois" hint="Você escolhe na ficha, durante a aventura." />
    {groups.map(group => <div key={group.label} className="flex flex-col gap-2">
      <p className="text-[11px] font-semibold uppercase tracking-wide text-muted">{group.label}</p>
      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
        {group.traits.map(trait => <OptionCard key={trait.name} name="journey-trait" checked={current === trait.name}
          onSelect={() => update({starting_trait: trait.name})} title={trait.name}
          hint={[trait.description, kitLabel(trait)].filter(Boolean).join(' · ')} />)}
      </div>
    </div>)}
  </fieldset>
}

function SavedHeroChoice({ heroes, value, update }) {
  return <div className="flex flex-col gap-2">
    <div className="grid grid-cols-1 gap-2 sm:grid-cols-2" role="radiogroup" aria-label="Herói salvo">
      {heroes.map(hero => <OptionCard key={hero.id} name="journey-saved-hero" checked={value.hero_id === hero.id}
        onSelect={() => update({hero_id: hero.id})} title={hero.name}
        hint={[heroFacts(hero), hero.background].filter(Boolean).join(' · ')} />)}
    </div>
    <label className="flex min-h-11 cursor-pointer items-start gap-2 rounded-xl border border-subtle p-3 text-secondary">
      <input type="checkbox" className="mt-0.5 accent-accent-600" checked={Boolean(value.hero_carry)}
        onChange={e => update({hero_carry: e.target.checked || undefined})} />
      <span>
        <span className="block text-sm text-primary">Permitir levar nível e itens</span>
        <span className="text-xs text-muted">Desmarcado, todo herói salvo começa no nível 1, sem os itens de outras aventuras.</span>
      </span>
    </label>
  </div>
}
