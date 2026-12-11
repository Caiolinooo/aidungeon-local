import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../../api.js'
import { useToast } from '../Toast.jsx'
import MerchantShop from './MerchantShop.jsx'
import QuestPanel from './QuestPanel.jsx'
import { setSimOptions } from '../../api/quests.js'
import WorldPanel from './WorldPanel.jsx'
import CharacterPanel, { EndingBanner, bonusLabel } from './CharacterPanel.jsx'
import { equipItem, unequipItem } from '../../api/character.js'
import { NEED_LABEL, newsItems } from '../lifeView.js'
import { unseenNewsKey } from './worldLifeView.js'
import { lifeButtons, npcLifeLine } from './simTabView.js'
import SearchBox from './SearchBox.jsx'
import { needsSearch } from './listSearch.js'
import { filterInventory, inventoryFilters } from './inventoryView.js'
import { vitalView } from '../vitalView.js'
import ItemImageButton from '../ItemImageButton.jsx'

const PACKS = [
  { id: '', label: 'Nenhum' },
  { id: 'd20', label: 'D20' },
  { id: 'd100', label: 'd100' },
]

const NEED_ORDER = Object.keys(NEED_LABEL)

// Só as necessidades que o backend mandou (o antigo não tem sede).
function needKeys(needs) {
  return NEED_ORDER.filter((key) => Number.isFinite(needs?.[key]))
}

function Bar({ value, max, tone = 'bg-accent-pri' }) {
  const pct = max > 0 ? Math.max(0, Math.min(100, (value / max) * 100)) : 0
  return (
    <div className="h-2 overflow-hidden rounded-full bg-elevated">
      <div className={`h-full ${tone}`} style={{ width: `${pct}%` }} />
    </div>
  )
}

function Field({ label, value, onCommit, disabled }) {
  const [draft, setDraft] = useState(value ?? '')
  useEffect(() => setDraft(value ?? ''), [value])
  return (
    <label className="flex flex-col gap-1 text-[11px] text-muted">
      {label}
      <input
        type="number"
        disabled={disabled}
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={() => {
          if (draft === '' || draft == null) return
          const next = Number(draft)
          if (!Number.isFinite(next) || next === value) return
          onCommit(next)
        }}
        className="rounded-lg border border-subtle bg-surface px-2 py-1 text-xs text-primary outline-none focus:border-accent-pri disabled:opacity-40"
      />
    </label>
  )
}

export default function SimTab({ adventure, onAdventureChange, version = 0 }) {
  const toast = useToast()
  const [view, setView] = useState(null)
  const [busy, setBusy] = useState(false)
  const [purchase, setPurchase] = useState('')
  const [price, setPrice] = useState('1')
  const [itemName, setItemName] = useState('')
  const [skillName, setSkillName] = useState('')
  const [expr, setExpr] = useState('4dF')
  const [roll, setRoll] = useState(null)
  const [resolution, setResolution] = useState(null)
  const [weapon, setWeapon] = useState('')
  const [itemQuery, setItemQuery] = useState('')
  const [itemCategory, setItemCategory] = useState('')
  const [itemTier, setItemTier] = useState('')
  const [skillCheck, setSkillCheck] = useState('')

  const id = adventure?.id

  const load = useCallback(async () => {
    if (!id) return
    try {
      setView(await api.simGet(id))
    } catch (e) {
      toast(e.message)
    }
  }, [id, toast])

  useEffect(() => {
    load()
  }, [load, version])

  // Nível e arte dos itens: o servidor classifica e pinta em segundo plano;
  // a tela pergunta de novo enquanto houver algo pendente.
  const itemNames = (Array.isArray(view?.actor?.inventory) ? view.actor.inventory : [])
    .map((row) => row.name).join('|')
  const enrichOn = !!(view?.item_options?.tiers || view?.item_options?.artwork)
  useEffect(() => {
    if (!id || !enrichOn || !itemNames) return undefined
    let dead = false
    let timer = null
    const ask = async (left) => {
      try {
        const res = await api.simEnrichItems(id)
        if (dead) return
        setView((prev) => (prev ? { ...prev, items: res.items } : prev))
        if (res.pending > 0 && left > 0) timer = setTimeout(() => ask(left - 1), 10000)
      } catch {
        // Sem IA ou sem placa agora: o inventário segue sem nível e sem ícone.
      }
    }
    ask(30)
    return () => {
      dead = true
      if (timer) clearTimeout(timer)
    }
  }, [id, enrichOn, itemNames])

  const [icons, setIcons] = useState({})
  const iconIds = (view?.items || []).map((row) => row.image?.id).filter(Boolean).join('|')
  useEffect(() => {
    let dead = false
    for (const imageId of iconIds ? iconIds.split('|') : []) {
      if (icons[imageId]) continue
      api.fetchImageBlob(imageId).then((blob) => {
        if (dead) return
        setIcons((prev) => (prev[imageId] ? prev : { ...prev, [imageId]: URL.createObjectURL(blob) }))
      }).catch(() => {})
    }
    return () => { dead = true }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [iconIds])

  // "Notícias e boatos" apareceu na tela com novidade: avisa o servidor uma
  // vez por conjunto. O "novo" continua aqui até a próxima leitura.
  const unseenKey = unseenNewsKey(newsItems(view?.life?.news))
  const newsRef = useRef(null)
  const markedNews = useRef('')
  useEffect(() => {
    const node = newsRef.current
    if (!id || !unseenKey || !node || markedNews.current === unseenKey) return undefined
    const mark = () => {
      if (markedNews.current === unseenKey) return
      markedNews.current = unseenKey
      api.simNewsSeen(id).catch(() => { markedNews.current = '' })
    }
    if (typeof IntersectionObserver === 'undefined') {
      mark()
      return undefined
    }
    const observer = new IntersectionObserver((entries) => {
      if (!entries.some((entry) => entry.isIntersecting)) return
      observer.disconnect()
      mark()
    })
    observer.observe(node)
    return () => observer.disconnect()
  }, [id, unseenKey])

  const applyView = (next) => {
    setView(next)
    if (onAdventureChange && adventure) {
      onAdventureChange({
        ...adventure,
        sim_state: { ...(adventure.sim_state || {}), pack: next?.pack || '' },
      })
    }
  }

  const run = async (fn) => {
    if (!id || busy) return
    setBusy(true)
    try {
      applyView(await fn())
    } catch (e) {
      toast(e.message)
    } finally {
      setBusy(false)
    }
  }

  if (!id) return null
  const actor = view?.actor || null
  const life = view?.life || null
  // Vida do mundo vale para todos; quem desliga é o mundo (world_on). `enabled` é do backend antigo.
  const lifeOn = life?.world_on != null ? !!life.world_on : !!life?.enabled
  const news = newsItems(life?.news)
  const resources = actor?.resources || {}
  const hp = actor?.hp
  const hpMax = actor?.hp_max
  const inventory = Array.isArray(actor?.inventory) ? actor.inventory : []
  const proficient = Array.isArray(actor?.proficient) ? actor.proficient : []
  const needs = actor?.needs || null
  const itemInfo = Object.fromEntries((view?.items || []).map((row) => [row.name, row]))
  const itemFilters = inventoryFilters(inventory, itemInfo, view?.item_categories)
  // Filtro que sumiu do inventário (o último item da categoria foi embora) deixa de valer.
  const activeCategory = itemFilters.categories.some((row) => row.id === itemCategory) ? itemCategory : ''
  const activeTier = itemFilters.tiers.some((row) => row.id === itemTier) ? itemTier : ''
  const shownItems = filterInventory(inventory, itemInfo, { category: activeCategory, tier: activeTier, query: itemQuery })
  const vital = vitalView(view?.vital || actor)
  const npcNames = Object.fromEntries((life?.npcs || []).map((npc) => [npc.card_id, npc.name || npc.card_id]))

  const save = (body) => run(() => api.simPutActor(id, body))

  const act = (body) => run(async () => {
    const payload = await api.simAction(id, body)
    setResolution(payload?.resolution || null)
    return payload
  })

  return (
    <div className="flex flex-col gap-4 text-xs text-primary">
      {view && <EndingBanner adventureId={id} view={view} busy={busy} onRun={run} />}
      {(view?.allies_down || []).map((ally) => (
        <button
          key={ally.name}
          type="button"
          disabled={busy || Boolean(vital && vital.state !== 'near_death')}
          onClick={() => act({ kind: 'stabilize', target: ally.name })}
          className="rounded-lg border border-danger-500/40 bg-danger-950/50 px-3 py-2 text-left text-xs font-semibold text-danger-200 disabled:opacity-40"
        >
          Estabilizar {ally.name}
          <span className="block text-[11px] font-normal text-danger-300">
            {ally.state_label}{ally.dying_turns > 0 ? `: ${ally.dying_turns} turno(s) para o socorro` : ''}
          </span>
        </button>
      ))}
      <label className="flex flex-col gap-1 text-[11px] text-muted">
        Sistema
        <select
          value={view?.pack || ''}
          disabled={busy || !view}
          onChange={(e) => run(() => api.simSetPack(id, e.target.value))}
          className="rounded-lg border border-subtle bg-surface px-2 py-1.5 text-xs text-primary outline-none focus:border-accent-pri"
        >
          {PACKS.map((pack) => (
            <option key={pack.id || 'none'} value={pack.id}>{pack.label}</option>
          ))}
        </select>
      </label>

      {view?.owner && view?.pack && (
        <label className="flex items-start gap-2 text-xs">
          <input
            type="checkbox"
            checked={!!view?.options?.npc_tactics_llm}
            disabled={busy}
            onChange={(e) => run(() => setSimOptions(id, { npc_tactics_llm: e.target.checked }))}
          />
          <span>
            Inimigos escolhem táticas com a IA
            <span className="block text-[11px] text-muted">
              Lutas mais variadas (fugir, recuar, truques), mas cada turno de combate fica alguns segundos mais lento.
            </span>
          </span>
        </label>
      )}

      {view && (
        <QuestPanel
          adventureId={id}
          quests={view.quests}
          triggers={view.triggers}
          busy={busy}
          packOn={!!view.pack}
          onRun={run}
          owner={!!view.owner}
        />
      )}

      {view?.quests?.filter(q => q.delivery && ['available', 'accepted'].includes(q.status)).map(q =>
        <button key={q.id} disabled={busy} className="rounded bg-accent-pri p-2 text-canvas"
          onClick={() => act({kind: q.status === 'available' ? 'accept_quest' : 'deliver',
            quest_id: q.id, target: q.delivery.npc, item: q.delivery.item})}>
          {q.status === 'available' ? `Aceitar missão de ${q.delivery.npc}: ${q.title}`
            : `Entregar ${q.delivery.item} a ${q.delivery.npc} (+${q.delivery.gold} ouro)`}
        </button>)}
      {view?.shops?.map(shop => <MerchantShop key={shop.name} shop={shop} inventory={inventory} busy={busy} act={act} />)}
      {view && <WorldPanel adventureId={id} view={view} busy={busy} onRun={run} />}

      {view && <CharacterPanel adventureId={id} view={view} busy={busy} onRun={run} />}

      {actor && (
        <section className="flex flex-col gap-2 rounded-xl border border-subtle p-3">
          <div className="font-semibold">{actor.name || 'Personagem'}</div>
          {hpMax != null && (
            <div>
              <div className="mb-1 flex justify-between text-[11px] text-muted">
                <span>PV {hp}/{hpMax}</span>
                {(view?.armor_class ?? actor.ac) != null && <span>CA {view?.armor_class ?? actor.ac}</span>}
              </div>
              <Bar value={hp || 0} max={hpMax} tone={actor.down ? 'bg-danger-600' : 'bg-accent-hov'} />
            </div>
          )}
          <div className="grid grid-cols-2 gap-2">
            <Field label="PV" value={hp} disabled={busy} onCommit={(n) => save({ hp: n })} />
            <Field label="PV máx." value={hpMax} disabled={busy} onCommit={(n) => save({ hp_max: n })} />
            <Field label="Nível" value={actor.level} disabled={busy} onCommit={(n) => save({ level: n })} />
            <Field label="XP" value={actor.xp} disabled={busy} onCommit={(n) => save({ xp: n })} />
            <Field label="Ouro" value={resources.gold ?? 0} disabled={busy} onCommit={(n) => save({ gold: n })} />
            {resources.san != null && (
              <div className="flex flex-col justify-end text-[11px] text-muted">
                SAN
                <span className="text-sm text-primary">{resources.san}</span>
              </div>
            )}
          </div>
          {vital && <p className="text-[11px] text-danger-300">Condição: {vital.hint}</p>}

          {Array.isArray(view?.skills) && view.skills.length > 0 && (
            <div>
              <div className="mb-1 text-[11px] text-muted">Perícias treinadas</div>
              <ul className="flex flex-col gap-1">
                {view.skills.map((skill) => (
                  <li key={skill.name} className="flex flex-col gap-0.5">
                    <div className="flex justify-between text-[11px]">
                      <span>{skill.name}</span>
                      <span className="text-muted">nível {skill.level} · {skill.xp}/{skill.next} XP</span>
                    </div>
                    <Bar value={skill.xp} max={skill.next} />
                  </li>
                ))}
              </ul>
            </div>
          )}

          <div>
            <div className="mb-1 text-[11px] text-muted">Inventário</div>
            {needsSearch(inventory.length, itemQuery) && (
              <div className="mb-2">
                <SearchBox value={itemQuery} onChange={setItemQuery} placeholder="Buscar no inventário…" />
              </div>
            )}
            {(itemFilters.categories.length > 0 || itemFilters.tiers.length > 0) && (
              <div className="mb-2 flex flex-wrap gap-1" role="group" aria-label="Filtrar o inventário">
                {itemFilters.categories.map((row) => (
                  <button
                    key={`c-${row.id}`}
                    type="button"
                    aria-pressed={activeCategory === row.id}
                    onClick={() => setItemCategory(activeCategory === row.id ? '' : row.id)}
                    className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] ${
                      activeCategory === row.id ? 'border-accent-pri bg-accent-pri/15 text-primary' : 'border-subtle text-secondary hover:bg-elevated'
                    }`}
                  >
                    {row.color && <span className="h-2 w-2 rounded-full" style={{ background: row.color }} aria-hidden="true" />}
                    {row.label} <span className="text-muted">{row.count}</span>
                  </button>
                ))}
                {itemFilters.tiers.map((row) => (
                  <button
                    key={`t-${row.id}`}
                    type="button"
                    aria-pressed={activeTier === row.id}
                    onClick={() => setItemTier(activeTier === row.id ? '' : row.id)}
                    className={`rounded-full border px-2 py-0.5 text-[11px] ${
                      activeTier === row.id ? 'border-warn-200 bg-warn-200/10 text-primary' : 'border-subtle text-warn-200 hover:bg-elevated'
                    }`}
                  >
                    {row.label} <span className="text-muted">{row.count}</span>
                  </button>
                ))}
              </div>
            )}
            {inventory.length > 0 && shownItems.length === 0 && (
              <p className="text-[11px] text-muted">Nenhum item com esse filtro.</p>
            )}
            <ul className="flex flex-col gap-1">
              {shownItems.map((row) => (
                <li key={row.name} className="flex items-center justify-between gap-2">
                  <span
                    className="flex min-w-0 items-center gap-2"
                    title={itemInfo[row.name]?.text || itemInfo[row.name]?.description || ''}
                  >
                    {icons[itemInfo[row.name]?.image?.id] && (
                      <img
                        src={icons[itemInfo[row.name].image.id]}
                        alt=""
                        loading="lazy"
                        className="h-9 w-9 shrink-0 rounded-md border border-subtle object-cover"
                      />
                    )}
                    <span>
                    {itemInfo[row.name]?.category_color && (
                      <span
                        className="mr-1 inline-block h-2 w-2 rounded-full align-middle"
                        style={{ background: itemInfo[row.name].category_color }}
                        title={itemInfo[row.name].category}
                      />
                    )}
                    {row.name} × {row.qty}
                    {row.equipped && <span className="text-info"> · {row.equipped}</span>}
                    {(itemInfo[row.name]?.bonuses || []).length > 0 && (
                      <span className="text-muted"> ({itemInfo[row.name].bonuses.map(bonusLabel).join(', ')})</span>
                    )}
                    {itemInfo[row.name]?.tier && <span className="text-warn-200"> · {itemInfo[row.name].tier}</span>}
                    {itemInfo[row.name]?.value != null && (
                      <span className="text-muted"> · vale {itemInfo[row.name].value}</span>
                    )}
                    {itemInfo[row.name]?.damage_type && (
                      <span className="text-muted"> · dano {itemInfo[row.name].damage_type}</span>
                    )}
                    </span>
                  </span>
                  <span className="flex items-center gap-2">
                    <ItemImageButton adventureId={id} name={row.name} imageId={itemInfo[row.name]?.image?.id || ''} disabled={busy} onChanged={load} />
                    {itemInfo[row.name]?.slot && (
                      <button
                        type="button"
                        disabled={busy}
                        className="text-[11px] text-accent-pri hover:underline disabled:opacity-40"
                        onClick={() => run(() => (row.equipped ? unequipItem(id, row.name) : equipItem(id, row.name)))}
                      >
                        {row.equipped ? 'guardar' : 'equipar'}
                      </button>
                    )}
                    <button
                      type="button"
                      disabled={busy || itemInfo[row.name]?.usable === false}
                      title={itemInfo[row.name]?.usable_reason || undefined}
                      className="text-[11px] text-accent-pri hover:underline disabled:opacity-40"
                      onClick={() => act({ kind: 'use_item', item: row.name })}
                    >
                      usar
                    </button>
                    {!view?.shops?.length && itemInfo[row.name]?.value > 0 && <button
                      type="button" disabled={busy} className="text-[11px] text-accent-pri"
                      onClick={() => act({ kind: 'sell', item: row.name })}
                    >Vender 1</button>}
                    <button
                      type="button"
                      disabled={busy}
                      className="text-[11px] text-danger-300 hover:underline disabled:opacity-40"
                      onClick={() => save({
                        inventory: inventory
                          .map((item) => item.name === row.name ? { ...item, qty: item.qty - 1 } : item)
                          .filter((item) => item.qty > 0),
                      })}
                    >
                      remover
                    </button>
                  </span>
                </li>
              ))}
            </ul>
            {!view?.shops?.length && <details className="my-2">
              <summary>Comprar item</summary>
              <form className="mt-2 flex flex-wrap gap-2" onSubmit={e => {
                e.preventDefault()
                act({ kind: 'buy', item: purchase.trim(), gold: Number(price) })
              }}>
                <input aria-label="Item para comprar" placeholder="Nome do item" required maxLength={80}
                  value={purchase} onChange={e => setPurchase(e.target.value)} className="rounded bg-surface p-1" />
                <label>Preço combinado <input type="number" min="1" max="9999" required className="w-16 rounded bg-surface p-1"
                  value={price} onChange={e => setPrice(e.target.value)} /></label>
                <button disabled={busy || !purchase.trim()}>Comprar 1</button>
              </form>
              <p className="text-muted">Itens com preço no catálogo usam o valor do mundo.</p>
            </details>}
            <form
              className="mt-2 flex gap-1"
              onSubmit={(e) => {
                e.preventDefault()
                const name = itemName.trim()
                if (!name) return
                const next = inventory.some((row) => row.name === name)
                  ? inventory.map((row) => row.name === name ? { ...row, qty: row.qty + 1 } : row)
                  : [...inventory, { name, qty: 1 }]
                setItemName('')
                save({ inventory: next })
              }}
            >
              <input
                value={itemName}
                onChange={(e) => setItemName(e.target.value)}
                placeholder="item"
                className="min-w-0 flex-1 rounded-lg border border-subtle bg-surface px-2 py-1 text-xs outline-none focus:border-accent-pri"
              />
              <button type="submit" disabled={busy} className="rounded-lg bg-accent-pri px-2 py-1 text-[11px] font-semibold text-canvas disabled:opacity-40">
                +
              </button>
            </form>
          </div>

          <div>
            <div className="mb-1 text-[11px] text-muted">Perícias treinadas</div>
            <div className="flex flex-wrap gap-1">
              {proficient.map((name) => (
                <button
                  key={name}
                  type="button"
                  disabled={busy}
                  onClick={() => save({ proficient: proficient.filter((item) => item !== name) })}
                  className="rounded-full border border-subtle px-2 py-0.5 text-[11px] hover:bg-elevated"
                >
                  {name} ×
                </button>
              ))}
            </div>
            <form
              className="mt-2 flex gap-1"
              onSubmit={(e) => {
                e.preventDefault()
                const name = skillName.trim()
                if (!name || proficient.includes(name)) return
                setSkillName('')
                save({ proficient: [...proficient, name] })
              }}
            >
              <input
                value={skillName}
                onChange={(e) => setSkillName(e.target.value)}
                placeholder="perícia"
                className="min-w-0 flex-1 rounded-lg border border-subtle bg-surface px-2 py-1 text-xs outline-none focus:border-accent-pri"
              />
              <button type="submit" disabled={busy} className="rounded-lg border border-subtle px-2 py-1 text-[11px] disabled:opacity-40">
                treinar
              </button>
            </form>
          </div>
        </section>
      )}

      {life && (
        <section className="flex flex-col gap-2 rounded-xl border border-subtle p-3">
          <div className="font-semibold">
            Dia {life.day} ({life.weekday}, {life.season}), {life.clock}
            {typeof life.weather_label === 'string' && life.weather_label.trim() && (
              <span className="font-normal text-info"> · {life.weather_label.trim().toLocaleLowerCase('pt-BR')}</span>
            )}
          </div>
          {lifeOn && (
            <div className="flex flex-wrap items-end gap-2 rounded-lg bg-elevated p-2">
              {/* Ligar e acelerar o tempo automático é do dono (o servidor exige). */}
              {view?.owner && (
                <>
                  <button
                    type="button"
                    disabled={busy}
                    aria-label={life.running ? 'Pausar tempo automático' : 'Iniciar tempo automático'}
                    onClick={() => run(() => api.simSetPlayback(id, !life.running, life.speed || 1))}
                    className="rounded-lg border border-subtle px-2 py-1 text-[11px] hover:bg-surface disabled:opacity-40"
                  >
                    {life.running ? 'Pausar' : 'Iniciar'}
                  </button>
                  <label className="flex flex-col gap-0.5 text-[10px] text-muted">
                    Velocidade
                    <select
                      aria-label="Velocidade do tempo automático"
                      value={life.speed || 1}
                      disabled={busy}
                      onChange={(e) => run(() => api.simSetPlayback(id, !!life.running, Number(e.target.value)))}
                      className="rounded-lg border border-subtle bg-surface px-2 py-1 text-[11px] text-primary outline-none focus:border-accent-pri"
                    >
                      <option value={1}>1×</option>
                      <option value={4}>4×</option>
                      <option value={20}>20×</option>
                    </select>
                  </label>
                </>
              )}
              <button
                type="button"
                disabled={busy}
                onClick={() => run(() => api.simStep(id, 60))}
                className="rounded-lg border border-subtle px-2 py-1 text-[11px] hover:bg-surface disabled:opacity-40"
              >
                Avançar 1 hora
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => run(() => api.simCatchup(id, 1440))}
                className="rounded-lg border border-subtle px-2 py-1 text-[11px] hover:bg-surface disabled:opacity-40"
              >
                Recuperar até 24h
              </button>
              <span aria-live="polite" className="pb-1 text-[10px] text-muted">
                {life.running ? 'Tempo automático ativo' : 'Tempo automático pausado'}
              </span>
            </div>
          )}
          {needs && lifeOn && (
            <div className="flex flex-col gap-1.5">
              <div className="text-[11px] text-muted">Humor {moodOf(needs)}</div>
              {needKeys(needs).map((key) => {
                const value = Number(needs[key])
                const tone = value < 15 ? 'bg-danger-600' : value < 25 ? 'bg-warn-500' : 'bg-accent-pri'
                return (
                  <div key={key}>
                    <div className="mb-0.5 flex justify-between text-[11px] text-muted">
                      <span>{NEED_LABEL[key]}{value < 15 ? ' ⚠' : ''}</span>
                      <span>{Math.round(value)}</span>
                    </div>
                    <Bar value={value} max={100} tone={tone} />
                  </div>
                )
              })}
            </div>
          )}
          {lifeOn && (
            <div className="flex flex-wrap gap-1">
              {lifeButtons(actor?.nature).map((button) => (
                <button
                  key={button.label}
                  type="button"
                  disabled={busy}
                  onClick={() => run(() => api.simAdvance(id, button.minutes, button.activity))}
                  className="rounded-lg border border-subtle px-2 py-1 text-[11px] hover:bg-elevated disabled:opacity-40"
                >
                  {button.label}
                </button>
              ))}
            </div>
          )}
          {lifeOn && (life.reactions || []).length > 0 && (
            <div>
              <div className="mb-1 text-[11px] text-muted">Reações</div>
              <ul className="flex max-h-28 flex-col gap-0.5 overflow-y-auto text-[11px]">
                {(life.reactions || []).slice().reverse().map((item, index) => (
                  <li key={`${item.day}-${item.clock}-${index}`} className="text-warn-200">
                    <span className="text-muted">D{item.day} {item.clock}</span> {item.text}
                  </li>
                ))}
              </ul>
            </div>
          )}
          {Array.isArray(life.news) && (
            <div ref={newsRef}>
              <div className="mb-1 text-[11px] text-muted">Notícias e boatos</div>
              {news.length === 0 ? (
                <p className="text-[11px] text-muted">Nada chegou aos seus ouvidos ainda.</p>
              ) : (
                <ul className="flex max-h-40 flex-col gap-0.5 overflow-y-auto text-[11px]">
                  {news.map((item) => (
                    <li
                      key={item.id}
                      className={`${item.new ? 'text-primary' : 'text-secondary'} ${item.importance >= 4 ? 'font-semibold' : ''}`}
                    >
                      {item.new && <span className="font-semibold text-accent-pri">novo </span>}
                      {(item.day != null || item.clock) && (
                        <span className="font-normal text-muted">
                          {[item.day != null ? `D${item.day}` : '', item.clock].filter(Boolean).join(' ')}{' '}
                        </span>
                      )}
                      {item.text}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
          {(life.npcs || []).length > 0 && (
            <ul className="flex flex-col gap-1 text-[11px] text-secondary">
              {life.npcs.map((npc) => (
                <li key={npc.card_id}>{npcLifeLine(npc)}</li>
              ))}
            </ul>
          )}
          {(life.relations || []).length > 0 && (
            <ul className="flex flex-col gap-1 text-[11px] text-secondary">
              {life.relations.map((rel) => (
                <li key={`${rel.a}|${rel.b}`}>
                  {(npcNames[rel.a] || rel.a)}–{(npcNames[rel.b] || rel.b)}: {rel.label}
                </li>
              ))}
            </ul>
          )}
        </section>
      )}

      {(view?.foes || []).length > 0 && (
        <section className="flex flex-col gap-2 rounded-xl border border-subtle p-3">
          <div className="text-[11px] text-muted">Inimigos</div>
          <input
            value={weapon}
            onChange={(e) => setWeapon(e.target.value)}
            placeholder="arma (opcional)"
            className="rounded-lg border border-subtle bg-surface px-2 py-1 text-xs outline-none focus:border-accent-pri"
          />
          <ul className="flex flex-col gap-1">
            {view.foes.map((foe) => (
              <li key={foe.name} className="flex items-center justify-between gap-2">
                <span>{foe.name}: {foe.hp}/{foe.hp_max} PV</span>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => act({ kind: 'attack', target: foe.name, weapon: weapon.trim(), hostile: true })}
                  className="rounded-lg bg-danger-700/80 px-2 py-0.5 text-[11px] font-semibold text-white hover:bg-danger-600 disabled:opacity-40"
                >
                  Atacar
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}

      {actor && view?.pack && (
        <section className="flex flex-col gap-2 rounded-xl border border-subtle p-3">
          <div className="text-[11px] text-muted">Ações rápidas</div>
          <form
            className="flex gap-1"
            onSubmit={(e) => {
              e.preventDefault()
              const name = skillCheck.trim()
              if (!name) return
              act({ kind: 'skill', skill: name, difficulty: 'medium' })
            }}
          >
            <input
              value={skillCheck}
              onChange={(e) => setSkillCheck(e.target.value)}
              placeholder={proficient.length ? `ex.: ${proficient[0]}` : 'perícia ou habilidade'}
              className="min-w-0 flex-1 rounded-lg border border-subtle bg-surface px-2 py-1 text-xs outline-none focus:border-accent-pri"
            />
            <button type="submit" disabled={busy} className="rounded-lg bg-accent-pri px-2 py-1 text-[11px] font-semibold text-canvas disabled:opacity-40">
              Testar
            </button>
          </form>
          {proficient.length > 0 && (
            <div className="flex flex-wrap gap-1">
              {proficient.map((name) => (
                <button
                  key={name}
                  type="button"
                  disabled={busy}
                  onClick={() => act({ kind: 'skill', skill: name, difficulty: 'medium' })}
                  className="rounded-full border border-subtle px-2 py-0.5 text-[11px] hover:bg-elevated disabled:opacity-40"
                >
                  {name}
                </button>
              ))}
            </div>
          )}
          {hpMax != null && (
            <div className="flex flex-wrap gap-1">
              <button
                type="button"
                disabled={busy}
                onClick={() => act({ kind: 'rest', minutes: 60 })}
                className="rounded-lg border border-subtle px-2 py-1 text-[11px] hover:bg-elevated disabled:opacity-40"
              >
                Descanso 1h
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => act({ kind: 'rest', minutes: 480 })}
                className="rounded-lg border border-subtle px-2 py-1 text-[11px] hover:bg-elevated disabled:opacity-40"
              >
                Sono 8h
              </button>
            </div>
          )}
          {resolution && (
            <div className="flex flex-col gap-0.5 rounded-lg bg-elevated p-2 text-[11px]">
              {(resolution.steps || []).map((step, index) => (
                <div key={index} className="text-info">{step.text}</div>
              ))}
              {(resolution.changes || []).map((row, index) => (
                <div key={`c${index}`} className="text-muted">
                  {row.who} {row.what} {row.from}→{row.to}
                </div>
              ))}
              {resolution.time && (
                <div className="text-muted">
                  +{resolution.time.minutes} min (agora {resolution.time.to}, dia {resolution.time.day})
                </div>
              )}
              {(resolution.time?.reactions || []).map((text, index) => (
                <div key={`r${index}`} className="text-warn-200">{text}</div>
              ))}
            </div>
          )}
        </section>
      )}

      <form
        className="flex flex-col gap-2 rounded-xl border border-subtle p-3"
        onSubmit={async (e) => {
          e.preventDefault()
          const text = expr.trim()
          if (!text || busy) return
          setBusy(true)
          try {
            setRoll(await api.simRoll(id, text))
          } catch (err) {
            toast(err.message)
          } finally {
            setBusy(false)
          }
        }}
      >
        <div className="text-[11px] text-muted">Dado livre (3d6, 4dF, d100)</div>
        <div className="flex gap-1">
          <input
            value={expr}
            onChange={(e) => setExpr(e.target.value)}
            className="min-w-0 flex-1 rounded-lg border border-subtle bg-surface px-2 py-1 text-xs outline-none focus:border-accent-pri"
          />
          <button type="submit" disabled={busy} className="rounded-lg bg-accent-pri px-2 py-1 text-[11px] font-semibold text-canvas disabled:opacity-40">
            Rolar
          </button>
        </div>
        {roll && (
          <p className="text-[11px] text-secondary">
            {roll.expr}: [{(roll.rolls || []).join(', ')}] {roll.modifier ? (roll.modifier > 0 ? `+${roll.modifier}` : roll.modifier) : ''} = {roll.total}
          </p>
        )}
      </form>
    </div>
  )
}

function moodOf(needs) {
  const values = needKeys(needs).map((key) => Number(needs[key]))
  if (values.length === 0) return 'Ok'
  const avg = values.reduce((sum, n) => sum + n, 0) / values.length
  if (avg >= 75) return 'Ótimo'
  if (avg >= 55) return 'Bem'
  if (avg >= 35) return 'Ok'
  if (avg >= 15) return 'Mal'
  return 'Péssimo'
}
