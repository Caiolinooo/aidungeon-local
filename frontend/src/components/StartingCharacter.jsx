const input = 'rounded bg-zinc-800 p-2'

export default function StartingCharacter({ summary, value, onChange }) {
  if (!summary) return null
  const presets = summary.premade || []
  const selected = value.premade_name || ''
  function update(patch) { onChange({ ...value, ...patch }) }
  return <fieldset className="flex flex-col gap-2 text-sm">
    <legend className="mb-2 font-semibold">Personagem e dificuldade</legend>
    <label className="flex flex-col gap-1">Modo de jogo
      <select className={input} value={value.initial_mode || ''} onChange={e => update({initial_mode: e.target.value})}>
        <option value="">Padrão do mundo</option>
        {summary.mode_options?.map(mode => <option key={mode.id} value={mode.id}>{mode.name}</option>)}
      </select>
    </label>
    <label className="flex flex-col gap-1">Personagem inicial
      <select className={input} value={selected} onChange={e => onChange({initial_mode: value.initial_mode, premade_name: e.target.value || undefined})}>
        <option value="">{summary.custom_allowed === false ? 'Escolher durante a aventura' : 'Criar meu personagem'}</option>
        {presets.map(hero => <option key={hero.name} value={hero.name}>{hero.name}</option>)}
      </select>
    </label>
    {selected && <span className="text-xs text-zinc-400">{presets.find(hero => hero.name === selected)?.description}</span>}
    {!selected && summary.custom_allowed !== false && <>
      <label className="flex flex-col">Nome (opcional)
        <input className={input} maxLength={80} value={value.character_name || ''}
          onChange={e => update({character_name: e.target.value || undefined})}/>
      </label>
      {value.character_name && <label className="flex flex-col">História do personagem
        <textarea className={input} maxLength={1200} value={value.character_background || ''}
          onChange={e => update({character_background: e.target.value})}/>
      </label>}
    </>}
  </fieldset>
}
