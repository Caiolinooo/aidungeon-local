import { useEffect, useMemo, useRef, useState } from 'react'

import { worldSchema } from '../api/studio.js'
import { putScenarioWorld } from '../api/world.js'
import { CONFLICT_TEXT, isSaveConflict } from './worldHistory.js'
import {
  addRow, addSubRow, armsAutosave, autosaveStep, blankObject, fieldLabel, fieldText, getPath, moveRow, optionLabel, parseField,
  refOptions, refsOptions, removeRow, renameRecent, resolveRecents, rowFields, rowSubFields, rowTitle, saveLabel,
  sectionOptions, setPath, setSection, switchVariant, toggleRef, touchRecent, updateRow, variantOf,
} from './worldEntities.js'

const inputCls = 'w-full min-w-0 rounded border border-zinc-700 bg-zinc-900 p-2 text-sm text-zinc-100'
const SMALL = 'rounded border border-zinc-700 px-2 py-1 text-xs text-zinc-300 hover:bg-zinc-800 disabled:opacity-40'
const SAVE_TONE = { ok: 'text-emerald-400', busy: 'text-zinc-400', warn: 'text-amber-400', danger: 'text-red-400' }
const AUTOSAVE_MS = 1500

// O esquema é o mesmo para todos os cenários: busca uma vez por sessão.
let schemaPromise = null
function loadSchema() {
  if (!schemaPromise) schemaPromise = worldSchema().catch((err) => { schemaPromise = null; throw err })
  return schemaPromise
}

function readRecents(scenarioId) {
  try {
    const rows = JSON.parse(window.localStorage.getItem(`aidl.world.recents.${scenarioId}`) || '[]')
    return Array.isArray(rows) ? rows : []
  } catch {
    return []
  }
}

/** Campo que se edita como texto e só vale ao sair dele (listas de palavras, JSON, números). */
function DraftField({ field, value, onCommit, rows }) {
  const [text, setText] = useState(() => fieldText(field, value))
  const [error, setError] = useState('')
  const commit = () => {
    const parsed = parseField(field, text)
    if (parsed.error) {
      setError(parsed.error)
      return
    }
    setError('')
    onCommit(parsed.value)
  }
  const shared = {
    value: text, onChange: (event) => setText(event.target.value), onBlur: commit, className: inputCls,
    'aria-invalid': error ? 'true' : undefined,
  }
  return (
    <>
      {rows ? <textarea {...shared} rows={rows} spellCheck={false} /> : <input {...shared} inputMode={field.type === 'number' ? 'decimal' : undefined} />}
      {error && <span role="alert" className="text-red-400">{error}</span>}
    </>
  )
}

// Campo de dentro de uma linha ou objeto: o que tem lista própria ou texto
// longo ocupa a largura toda.
function subSpan(sub) {
  const wide = ['rows', 'object', 'refs', 'json'].includes(sub.type) || (sub.max_chars || 0) > 120
  return wide ? 'min-w-0 sm:col-span-3' : 'min-w-0'
}

function Field({ field, value, onChange, config, path, self = '' }) {
  const label = fieldLabel(field)
  const wrap = (control, hint) => (
    <label className="flex min-w-0 flex-col gap-1 text-xs text-zinc-300">
      <span>{label}{field.max_chars ? <span className="text-zinc-500"> (até {field.max_chars})</span> : null}</span>
      {control}
      {(hint || field.help) && <span className="text-zinc-500">{hint || field.help}</span>}
    </label>
  )
  if (field.type === 'rows') {
    const rows = Array.isArray(value) ? value : []
    const full = Boolean(field.max_rows) && rows.length >= field.max_rows
    const setRow = (index, next) => onChange(rows.map((item, i) => (i === index ? next : item)))
    return (
      <div className="flex min-w-0 flex-col gap-2 text-xs text-zinc-300">
        <span>{label}{field.max_rows ? <span className="text-zinc-500"> (até {field.max_rows})</span> : null}</span>
        {rows.map((row, index) => {
          // Linha com tipo (condição, efeito): os campos mudam com a escolha.
          const variant = field.variants ? variantOf(field, row) : ''
          return (
            <div key={index} className="grid min-w-0 gap-2 rounded border border-zinc-800 p-2 sm:grid-cols-3">
              {field.variants && (
                <label className="flex min-w-0 flex-col gap-1 text-xs text-zinc-300 sm:col-span-3">
                  <span>{field.variant_label || 'Tipo'}</span>
                  <select className={inputCls} value={variant} onChange={(event) => setRow(index, switchVariant(field, row, event.target.value))}>
                    {!field.variants.some((item) => item.value === variant) && <option value={variant}>{variant}</option>}
                    {field.variants.map((item) => <option key={item.value} value={item.value}>{item.label || item.value}</option>)}
                  </select>
                </label>
              )}
              {rowSubFields(field, row).map((sub) => (
                <div key={`${variant}:${sub.key}`} className={subSpan(sub)}>
                  <Field field={sub} value={row?.[sub.key]} config={config} path={`${path}.${index}.${variant}.${sub.key}`}
                    onChange={(next) => setRow(index, setPath(row, sub.key, next, { keepEmpty: true }))} />
                </div>
              ))}
              <button type="button" className={`justify-self-start ${SMALL}`} onClick={() => onChange(rows.filter((_, i) => i !== index))}>
                Tirar linha
              </button>
            </div>
          )
        })}
        <button type="button" className={`self-start ${SMALL}`} disabled={full} onClick={() => onChange(addSubRow(field, rows))}>Adicionar linha</button>
      </div>
    )
  }
  if (field.type === 'refs') {
    const chosen = Array.isArray(value) ? value : []
    const options = refsOptions(config, field.ref, chosen, self)
    const full = Boolean(field.max_rows) && chosen.length >= field.max_rows
    return (
      <div role="group" aria-label={label} className="flex min-w-0 flex-col gap-1 text-xs text-zinc-300">
        <span>{label}{field.max_rows ? <span className="text-zinc-500"> (até {field.max_rows})</span> : null}</span>
        {options.length === 0 && <span className="text-zinc-500">Nada para escolher ainda: dê um identificador às outras linhas desta seção.</span>}
        <div className="flex min-w-0 flex-wrap gap-x-4 gap-y-1">
          {options.map((option) => (
            <label key={option.value} className="flex min-h-8 min-w-0 items-center gap-2">
              <input type="checkbox" checked={option.checked} disabled={!option.checked && full}
                onChange={() => onChange(toggleRef(chosen, option.value, field.max_rows))} />
              <span className={`min-w-0 break-words ${option.missing ? 'text-amber-400' : ''}`}>
                {option.label}{option.missing ? ' (não existe mais)' : ''}
              </span>
            </label>
          ))}
        </div>
        {field.help && <span className="text-zinc-500">{field.help}</span>}
      </div>
    )
  }
  if (field.type === 'object') {
    if (!value || typeof value !== 'object') {
      return <button type="button" className={`self-start ${SMALL}`} onClick={() => onChange(blankObject(field))}>Adicionar: {label}</button>
    }
    return (
      <div className="flex min-w-0 flex-col gap-2 rounded border border-zinc-800 p-2 text-xs text-zinc-300">
        <span>{label}</span>
        <div className="grid min-w-0 gap-2 sm:grid-cols-3">
          {field.fields.map((sub) => (
            <div key={sub.key} className={subSpan(sub)}>
              <Field field={sub} value={value[sub.key]} config={config} path={`${path}.${sub.key}`}
                onChange={(next) => onChange(setPath(value, sub.key, next, { keepEmpty: true }))} />
            </div>
          ))}
        </div>
        <button type="button" className={`self-start ${SMALL}`} onClick={() => onChange(undefined)}>Remover: {label}</button>
      </div>
    )
  }
  if (field.options || field.ref) {
    const options = field.ref ? refOptions(config, field.ref, value) : field.options.map((option) => ({ value: option, label: optionLabel(field, option) }))
    return wrap(
      <select className={inputCls} value={value ?? ''} onChange={(event) => onChange(event.target.value)}>
        {!options.some((option) => option.value === '') && <option value="">—</option>}
        {options.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
      </select>,
    )
  }
  if (field.type === 'bool') {
    return (
      <label className="flex items-center gap-2 text-xs text-zinc-300">
        <input type="checkbox" checked={(value ?? field.default) === true} onChange={(event) => onChange(event.target.checked)} />
        {label}
      </label>
    )
  }
  if (field.type === 'number') return wrap(<DraftField key={`${path}:${value ?? ''}`} field={field} value={value} onCommit={onChange} />)
  if (field.type === 'tags') {
    return wrap(<DraftField key={`${path}:${fieldText(field, value)}`} field={field} value={value} onCommit={onChange} />, 'Separe com vírgulas.')
  }
  if (field.type === 'json') {
    return wrap(<DraftField key={`${path}:${fieldText(field, value)}`} field={field} value={value} onCommit={onChange} rows={5} />, 'Em JSON.')
  }
  if (field.type === 'scalar') {
    return wrap(<DraftField key={`${path}:${fieldText(field, value)}`} field={field} value={value} onCommit={onChange} />, 'Texto, número, ou verdadeiro/falso.')
  }
  const text = typeof value === 'string' ? value : value == null ? '' : String(value)
  const long = (field.max_chars || 0) > 120 || text.length > 80
  const shared = { className: inputCls, value: text, maxLength: field.max_chars || undefined, onChange: (event) => onChange(event.target.value) }
  return wrap(long ? <textarea {...shared} rows={3} /> : <input {...shared} />)
}

/**
 * Editor visual do JSON de mundo. As seções, os campos, os tipos e os limites
 * vêm do esquema do servidor, então toda seção de lista ou de campos aparece
 * aqui com o mesmo formulário. Com `scenarioId` e `saved` (o JSON salvo), as
 * edições feitas aqui se salvam sozinhas e o indicador mostra o estado. O
 * envio leva `etag` (o do que está gravado): se outra aba salvou antes, nada é
 * gravado, `onConflict` avisa e o salvamento para até recarregar.
 */
export default function WorldEntitiesEditor({ config, onChange, disabled, scenarioId, saved, onSaved, etag = '', onConflict }) {
  const [schema, setSchema] = useState(null)
  const [schemaError, setSchemaError] = useState('')
  const [sectionKey, setSectionKey] = useState('')
  const [openRow, setOpenRow] = useState(-1)
  const [notice, setNotice] = useState('')
  const [recents, setRecents] = useState(() => (scenarioId ? readRecents(scenarioId) : []))
  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState('')
  // Salvar sozinho só entra depois de uma edição visual (armsAutosave).
  const [armed, setArmed] = useState(false)
  // ETag com que o servidor recusou o envio: enquanto for o mesmo, nada sai daqui.
  const [staleTag, setStaleTag] = useState(null)
  const latest = useRef(config)
  latest.current = config
  const etagRef = useRef(etag)
  etagRef.current = etag

  useEffect(() => {
    let alive = true
    loadSchema()
      .then((data) => {
        if (!alive) return
        setSchema(data)
        setSectionKey((key) => key || (data.sections.find((row) => row.kind === 'list' && Array.isArray(config[row.key]) && config[row.key].length) || data.sections.find((row) => row.kind === 'list') || data.sections[0])?.key || '')
      })
      .catch((err) => { if (alive) setSchemaError(err.message) })
    return () => { alive = false }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  useEffect(() => {
    if (!scenarioId) return
    try {
      window.localStorage.setItem(`aidl.world.recents.${scenarioId}`, JSON.stringify(recents))
    } catch { /* sem armazenamento local, os recentes valem só nesta visita */ }
  }, [recents, scenarioId])

  const current = useMemo(() => JSON.stringify(config), [config])
  const canSave = Boolean(scenarioId) && typeof saved === 'string'
  const dirty = canSave && current !== saved
  const blocked = staleTag !== null && staleTag === etag
  const step = autosaveStep({ dirty, armed, saving, canSave, blocked })

  const save = async () => {
    const sent = latest.current
    const tag = etagRef.current
    setSaving(true)
    try {
      const res = await putScenarioWorld(scenarioId, sent, tag)
      setSaveError('')
      onSaved?.(sent, res)
    } catch (err) {
      if (isSaveConflict(err)) {
        setStaleTag(tag)
        setSaveError(CONFLICT_TEXT)
        onConflict?.()
      } else {
        setSaveError(err.message)
      }
      setArmed(false)
    } finally {
      setSaving(false)
    }
  }

  useEffect(() => {
    if (!dirty) {
      setArmed(false)
      setSaveError('')
      return undefined
    }
    if (step !== 'save') return undefined
    const timer = setTimeout(save, AUTOSAVE_MS)
    return () => clearTimeout(timer)
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [current, step, dirty])

  if (schemaError) return <p className="text-xs text-amber-400">O editor visual não abriu ({schemaError}). Use o JSON abaixo.</p>
  if (!schema) return <p className="text-xs text-zinc-500">Carregando o editor…</p>

  const section = schema.sections.find((row) => row.key === sectionKey) || schema.sections[0]
  const value = config[section.key]
  const edit = (next) => {
    if (armsAutosave({ dirty, saveError, saved })) setArmed(true)
    setNotice('')
    onChange(next)
  }
  const remember = (entry) => setRecents((list) => touchRecent(list, entry))
  const pick = (key, index = -1) => {
    setSectionKey(key)
    setOpenRow(index)
    setNotice('')
    const target = schema.sections.find((row) => row.key === key)
    if (target && target.kind !== 'list') remember({ section: key })
  }

  const rows = section.kind === 'list' && Array.isArray(value) ? value : []
  const listBroken = section.kind === 'list' && value !== undefined && (!Array.isArray(value) || value.some((row) => !row || typeof row !== 'object' || Array.isArray(row)))
  const status = saveLabel({ dirty, saving, error: saveError })
  const shownRecents = resolveRecents(recents, config, schema)

  return (
    <fieldset disabled={disabled} className="min-w-0 space-y-3" data-testid="world-entities-editor">
      {canSave && (
        <div className="flex flex-wrap items-center gap-2 text-xs" aria-live="polite">
          <span className={`break-words ${SAVE_TONE[status.tone]}`} data-testid="world-save-state">{status.text}</span>
          {dirty && !saving && !blocked && step !== 'save' && <button type="button" className={SMALL} onClick={save}>Salvar agora</button>}
        </div>
      )}
      {shownRecents.length > 0 && (
        <div className="flex flex-wrap items-center gap-1 text-xs" data-testid="world-recents">
          <span className="text-zinc-500">recentes</span>
          {shownRecents.map((item) => (
            <button key={item.label} type="button" className={`max-w-full truncate ${SMALL}`} onClick={() => pick(item.section, item.index)}>
              {item.label}
            </button>
          ))}
        </div>
      )}
      <label className="flex flex-col gap-1 text-xs text-zinc-300">Seção do mundo
        <select className={inputCls} value={section.key} onChange={(event) => pick(event.target.value)}>
          {sectionOptions(schema, config).map((item) => <option key={item.key} value={item.key}>{item.label}</option>)}
        </select>
      </label>
      {section.help && <p className="text-xs text-zinc-500">{section.help}</p>}

      {section.kind === 'managed' && <p className="text-xs text-zinc-400">Esta parte é montada pelos mods do cenário. Mude no painel de mods.</p>}

      {section.kind === 'text' && (
        <Field field={{ key: section.key, type: 'text', label: section.label, max_chars: section.max_chars || 200 }}
          value={value} config={config} path={section.key} onChange={(next) => edit(setSection(config, section.key, next))} />
      )}

      {section.kind === 'choice' && (
        <Field field={{ key: section.key, type: 'text', label: section.label, options: section.options }}
          value={value} config={config} path={section.key} onChange={(next) => edit(setSection(config, section.key, next))} />
      )}

      {(section.kind === 'json' || listBroken) && (
        <Field field={{ key: section.key, type: 'json', label: section.label }} value={value} config={config} path={section.key}
          onChange={(next) => edit(setSection(config, section.key, next))} />
      )}

      {section.kind === 'dict' && (
        <div className="grid gap-3">
          {rowFields(section, value).map((field) => (
            <Field key={field.key} field={field} value={getPath(value, field.key)} config={config} path={`${section.key}.${field.key}`}
              onChange={(next) => edit(setSection(config, section.key, setPath(value, field.key, next)))} />
          ))}
          {section.open && (
            <details>
              <summary className="cursor-pointer text-xs text-zinc-400">Esta seção inteira em JSON</summary>
              <div className="mt-2">
                <Field field={{ key: section.key, type: 'json', label: section.label }} value={value} config={config} path={`${section.key}:json`}
                  onChange={(next) => edit(setSection(config, section.key, next))} />
              </div>
            </details>
          )}
        </div>
      )}

      {section.kind === 'list' && !listBroken && (
        <>
          <ul className="flex flex-col gap-2">
            {rows.map((row, index) => {
              const title = rowTitle(section, row, index)
              const isOpen = openRow === index
              return (
                <li key={index} className="rounded border border-zinc-700">
                  <div className="flex items-center gap-1 p-2">
                    <button
                      type="button"
                      aria-expanded={isOpen}
                      className="min-w-0 flex-1 truncate text-left text-sm text-zinc-100"
                      onClick={() => {
                        setOpenRow(isOpen ? -1 : index)
                        if (!isOpen) remember({ section: section.key, name: title })
                      }}
                    >
                      {title}
                    </button>
                    <button type="button" className={SMALL} disabled={index === 0} aria-label={`Subir ${title}`}
                      onClick={() => { const moved = moveRow(config, section.key, index, -1); if (isOpen) setOpenRow(moved.index); edit(moved.config) }}>↑</button>
                    <button type="button" className={SMALL} disabled={index === rows.length - 1} aria-label={`Descer ${title}`}
                      onClick={() => { const moved = moveRow(config, section.key, index, 1); if (isOpen) setOpenRow(moved.index); edit(moved.config) }}>↓</button>
                    <button type="button" className={`${SMALL} text-red-300`} aria-label={`Remover ${title}`}
                      onClick={() => { setOpenRow(-1); edit(removeRow(config, section.key, index)) }}>Remover</button>
                  </div>
                  {isOpen && (
                    <div className="grid gap-3 border-t border-zinc-800 p-3">
                      {rowFields(section, row).map((field) => (
                        <Field key={field.key} field={field} value={getPath(row, field.key)} config={config}
                          path={`${section.key}.${index}.${field.key}`} self={row?.id || row?.name || ''}
                          onChange={(next) => {
                            // Renomear: a linha continua aberta e segue nos recentes com o nome novo.
                            const changed = updateRow(config, section, index, field.key, next)
                            const name = rowTitle(section, changed[section.key][index], index)
                            setRecents((list) => touchRecent(renameRecent(list, section.key, title, name), { section: section.key, name }))
                            edit(changed)
                          }} />
                      ))}
                    </div>
                  )}
                </li>
              )
            })}
          </ul>
          <div className="flex flex-wrap items-center gap-2">
            <button type="button" className="text-sm text-emerald-400 disabled:opacity-40"
              onClick={() => {
                const added = addRow(config, section)
                if (added.error) { setNotice(added.error); return }
                setOpenRow(added.index)
                edit(added.config)
              }}>
              Adicionar
            </button>
            <span className="text-xs text-zinc-500">{rows.length}{section.max_rows ? ` de ${section.max_rows}` : ''}</span>
          </div>
          {notice && <p role="alert" className="text-xs text-amber-400">{notice}</p>}
        </>
      )}
    </fieldset>
  )
}
