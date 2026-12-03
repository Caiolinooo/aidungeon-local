import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { request } from '../api.js'

export default function PublicWorldSetup({ world }) {
  const navigate = useNavigate()
  const [data, setData] = useState(null)
  const [selected, setSelected] = useState([])
  const [heroes, setHeroes] = useState([])
  const [expand, setExpand] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  async function load() {
    setBusy(true)
    setError('')
    try {
      const id = new URL(world.url).pathname.split('/')[2]
      const setup = await request('/publications/voyage/setup/' + encodeURIComponent(id), { method: 'POST' })
      setData(setup)
      setSelected(setup.starts.length <= 30 ? setup.starts : setup.starts.slice(0,1))
      setHeroes(setup.heroes.length <= 20 ? setup.heroes : [])
    } catch (err) { setError(err.message) }
    finally { setBusy(false) }
  }
  async function save() {
    setBusy(true)
    setError('')
    try {
      const scenario = await request('/scenarios/world/import-setup', { method: 'POST', body: {
        title: world.title, description: world.description, source: world.url,
        starts: selected, heroes, modes: data.modes, expand,
      } })
      navigate('/scenarios/' + scenario.id + '/edit')
    } catch (err) { setError(err.message) }
    finally { setBusy(false) }
  }
  function choices(label, options, checked, setChecked, max) {
    if (!options.length) return null
    return <fieldset className="my-2 max-h-52 overflow-auto">
      <legend>{label} · {checked.length}/{max}</legend>
      {options.map((option, i) => <label key={i} className="block text-sm">
        <input type="checkbox" checked={checked.includes(option)} disabled={busy || (!checked.includes(option) && checked.length >= max)}
          onChange={e => setChecked(e.target.checked ? [...checked, option] : checked.filter(x => x !== option))} />
        {' '}{option.name} <span className="text-zinc-400">{option.description}</span>
      </label>)}
    </fieldset>
  }
  return <div className="mt-2 text-sm">
    <button disabled={busy} className="text-emerald-400" onClick={load}>{busy ? 'Aguarde…' : 'Consultar criação no Voyage'}</button>
    {error && <p role="alert">{error}</p>}
    {data && <div>
      {choices('Inícios para importar', data.starts, selected, setSelected, 30)}
      {choices('Personagens prontos', data.heroes, heroes, setHeroes, 20)}
      {data.modes.length > 0 && <p>Dificuldades: {data.modes.map(m => m.name).join(', ')}</p>}
      {!data.starts.length && <p>Nenhuma abertura pública encontrada.</p>}
      <label className="my-2 block"><input type="checkbox" checked={expand} disabled={busy}
        onChange={e => setExpand(e.target.checked)} /> Gerar mapa, NPCs e equipamento com minha IA</label>
      <button disabled={busy || !selected.length} onClick={save}>Importar escolhas selecionadas</button>
    </div>}
  </div>
}
