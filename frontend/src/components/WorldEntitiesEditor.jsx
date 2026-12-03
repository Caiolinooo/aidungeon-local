import { useState } from 'react'

const sections = {
  premade_characters: { title: 'Personagens iniciais', add: 'Adicionar personagem' },
  items: { title: 'Itens', add: 'Adicionar item' },
  shops: { title: 'Comerciantes', add: 'Adicionar comerciante' },
  quests: { title: 'Missões', add: 'Adicionar missão' },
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
    let row = { name: '', description: '' }
    if (section === 'shops') row = { name: '', gold: 30, stock: [{ name: '', price: 1, qty: 1 }] }
    if (section === 'quests') row = { title: '', description: '', status: 'available', xp: 40 }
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
        <input className={inputCls} value={(section === 'quests' ? row.title : row.name) || ''}
          onChange={e => change(i, { [section === 'quests' ? 'title' : 'name']: e.target.value })}/>
      </label>
      {section !== 'shops' && <label className="grid text-xs">Descrição
        <textarea className={inputCls} value={row.description || ''} onChange={e => change(i, { description: e.target.value })}/>
      </label>}
      {section === 'shops' && <StockEditor row={row} factions={config.factions || []} change={patch => change(i, patch)} />}
      {section === 'quests' && <>
        <label className="grid text-xs">Experiência ao concluir
          <input type="number" min="0" max="100000" className={inputCls} value={row.xp ?? ''}
            onChange={e => change(i, {xp: Number(e.target.value)})} />
        </label>
        {row.delivery ? <>
          {['npc', 'item', 'gold'].map((key, index) => <label key={key} className="grid text-xs">
            {['Entregar a', 'Item solicitado', 'Recompensa em ouro'][index]}
            <input className={inputCls} type={key === 'gold' ? 'number' : 'text'} min="0"
              value={row.delivery[key] ?? ''} onChange={e => change(i, {
                delivery: {...row.delivery, [key]: key === 'gold' ? Number(e.target.value) : e.target.value}
              })} />
          </label>)}
          <button type="button" onClick={() => {
            const next = {...row}
            delete next.delivery
            onChange({...config, quests: rows.map((q, index) => index === i ? next : q)})
          }}>Remover entrega</button>
        </> : <button type="button" onClick={() => change(i, {delivery: {npc:'', item:'', gold:0}})}>Adicionar entrega a NPC</button>}
      </>}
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

function StockEditor({ row, factions, change }) {
  const stock = row.stock || []
  const update = (i, patch) => change({stock: stock.map((item, j) => j === i ? {...item, ...patch} : item)})
  return <>
    <label className="grid text-xs">Ouro em caixa
      <input className={inputCls} type="number" min="0" value={row.gold ?? 0} onChange={e => change({gold: Number(e.target.value)})}/>
    </label>
    <label className="grid text-xs">Facção do comerciante
      <select className={inputCls} value={row.faction || ''} onChange={e => change({faction: e.target.value})}>
        <option value="">Independente</option>
        {factions.map((f, i) => <option key={i} value={f.id || f.name}>{f.name}</option>)}
      </select>
    </label>
    {stock.map((item, i) => <div key={i} className="grid gap-2 sm:grid-cols-3">
      <label className="grid text-xs">Item do estoque
        <input className={inputCls} value={item.name} onChange={e => update(i, {name:e.target.value})}/>
      </label>
      <label className="grid text-xs">Quantidade
        <input className={inputCls} type="number" min="0" max="999" value={item.qty} onChange={e => update(i, {qty:Number(e.target.value)})}/>
      </label>
      <label className="grid text-xs">Preço
        <input className={inputCls} type="number" min="1" value={item.price} onChange={e => update(i, {price:Number(e.target.value)})}/>
      </label>
      <button type="button" onClick={() => change({stock:stock.filter((_, j) => i !== j)})}>Retirar do estoque</button>
    </div>)}
    <button type="button" onClick={() => change({stock:[...stock, {name:'', qty:1, price:1}]})}>Adicionar item ao estoque</button>
  </>
}
