const input = 'rounded bg-zinc-800 p-2'

// part: sem valor = formulário inteiro (Nova aventura); 'mode' ou 'character'
// mostram só aquela parte, para a jornada em etapas de começar um mundo.
export default function StartingCharacter({ summary, value, onChange, part }) {
  if (!summary) return null
  const presets = summary.premade || []
  const selected = value.premade_name || ''
  function update(patch) { onChange({ ...value, ...patch }) }
  function choosePreset(name) { onChange({initial_mode: value.initial_mode, premade_name: name || undefined}) }
  if (part === 'mode') return <ModeChoice summary={summary} value={value} update={update} />
  if (part === 'character') return <CharacterChoice summary={summary} value={value} update={update} choosePreset={choosePreset} />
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

function CharacterChoice({ summary, value, update, choosePreset }) {
  const presets = summary.premade || []
  const selected = value.premade_name || ''
  const custom = summary.custom_allowed !== false
  return <div className="flex flex-col gap-3 text-sm">
    <div className="flex flex-col gap-2" role="radiogroup" aria-label="Personagem inicial">
      {(custom || presets.length > 0) && <OptionCard name="journey-hero" checked={!selected}
        onSelect={() => choosePreset('')}
        title={custom ? 'Criar meu personagem' : 'Escolher durante a aventura'}
        hint={custom ? 'Dê um nome agora ou deixe para a primeira cena.' : 'O mundo pede um dos personagens prontos; você escolhe na primeira cena.'} />}
      {presets.map(hero => <OptionCard key={hero.name} name="journey-hero" checked={selected === hero.name}
        onSelect={() => choosePreset(hero.name)} title={hero.name} hint={hero.description} />)}
    </div>
    {!selected && custom && <div className="flex flex-col gap-3 text-secondary"><CustomHero value={value} update={update} roomy /></div>}
  </div>
}
