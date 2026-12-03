import { useState } from 'react'

const sections = {
  premade_characters: { title: 'Personagens iniciais', add: 'Adicionar personagem' },
  items: { title: 'Itens', add: 'Adicionar item' },
  factions: { title: 'Facções', add: 'Adicionar facção' },
}
const inputCls = 'rounded border border-zinc-700 bg-zinc-900 p-2 text-sm'

export default function WorldEntitiesEditor({ config, onChange, disabled }) {
  const [section, setSection] = useState('premade_characters')
  const rows = config[section] || []
  if (!Array.isArray(rows) || rows.some(row => !row || typeof row !== 'object')) return null

  function change(index, patch) {
    onChange({ ...config, [section]: rows.map((row, i) => i === index ? { ...row, ...patch } : row) })
  }
  function add() {
    const row = { name: '', description: '' }
    if (section === 'items') Object.assign(row, { category: 'accessory', slot: 'acessório', value: 1 })
    onChange({ ...config, [section]: [...rows, row] })
  }
  return <fieldset disabled={disabled} className="space-y-3">
    <label className="flex flex-col gap-1 text-xs">Sistema de regras inicial
      <select className={inputCls} value={config.rules || ''} onChange={e => {
        const next = { ...config }
        if (e.target.value) next.rules = e.target.value
        else delete next.rules
        onChange(next)
      }}>
        <option value="">Livre</option><option value="d20">d20</option><option value="d100">d100</option>
      </select>
    </label>
    <label className="flex flex-col gap-1 text-xs">Conteúdo do mundo
      <select className={inputCls} value={section} onChange={e => setSection(e.target.value)}>
        {Object.entries(sections).map(([key, item]) => <option key={key} value={key}>{item.title}</option>)}
      </select>
    </label>
    {rows.map((row, i) => <div key={i} className="grid gap-2 rounded border border-zinc-700 p-3">
      <label className="grid text-xs">Nome
        <input className={inputCls} value={row.name || ''} onChange={e => change(i, { name: e.target.value })}/>
      </label>
      <label className="grid text-xs">Descrição
        <textarea className={inputCls} value={row.description || ''} onChange={e => change(i, { description: e.target.value })}/>
      </label>
      {section === 'factions' && <label className="grid text-xs">Reputação inicial (−100 a 100)
        <input className={inputCls} type="number" min="-100" max="100" value={row.rep ?? 0}
          onChange={e => change(i, {rep: Math.min(100, Math.max(-100, Number(e.target.value)))})}/>
      </label>}
      {section === 'items' && <div className="grid gap-2 sm:grid-cols-2">
        <label className="grid text-xs">Espaço de equipamento
          <input className={inputCls} value={row.slot || ''} onChange={e => change(i, {slot: e.target.value})}/>
        </label>
        <label className="grid text-xs">Valor
          <input type="number" min="0" className={inputCls} value={row.value ?? ''} onChange={e => change(i, {value: Math.max(0, Number(e.target.value))})}/>
        </label>
      </div>}
      <button type="button" className="justify-self-end text-xs text-red-300"
        onClick={() => onChange({ ...config, [section]: rows.filter((_, index) => index !== i) })}>Remover do rascunho</button>
    </div>)}
    <button type="button" className="text-sm text-emerald-400" onClick={add}>{sections[section].add}</button>
  </fieldset>
}
