import { preservedRows, sectionRows, sizeLine, skippedRows, triggerRows } from './voyageFileImport.js'

function List({ title, rows, empty }) {
  return <div>
    <h4 className="text-sm font-semibold">{title}</h4>
    {rows.length ? <ul className="text-sm text-zinc-300">
      {rows.map((row, i) => <li key={i + ':' + row.key} className="break-words">{row.label}{row.n != null && <>: {row.n}</>}</li>)}
    </ul> : <p className="text-sm text-zinc-500">{empty}</p>}
  </div>
}

// Relatório de importação de um documento V38: o mesmo para o arquivo local e
// para a Creator API. `children` recebe o botão de confirmar.
export default function VoyageImportReport({ report, fallbackTitle = '', children }) {
  const ignored = (report.ignored_sections || []).map(key => ({ key, label: key }))
  const sections = sectionRows(report)
  const triggers = triggerRows(report)
  return <div className="mt-3 space-y-3" data-testid="voyage-file-report">
    <p><strong>{report.title || fallbackTitle}</strong>
      {report.final_title && report.final_title !== report.title && <> → será criado como <strong>{report.final_title}</strong></>}
    </p>
    {report.errors.length > 0 && <div role="alert" className="text-red-400">
      <h4 className="text-sm font-semibold">Erros de validação</h4>
      <ul className="text-sm">{report.errors.map((e, i) => <li key={i} className="break-words">{e}</li>)}</ul>
    </div>}
    {report.ok && <>
      {sections.length > 0 && <div data-testid="voyage-file-sections">
        <h4 className="text-sm font-semibold">Seção por seção</h4>
        <ul className="grid gap-x-6 text-sm text-zinc-300 sm:grid-cols-2">
          {sections.map(row => <li key={row.key} className="flex justify-between gap-3">
            <span className="min-w-0 break-words">{row.label}</span>
            <span className={row.dropped ? 'shrink-0 text-amber-400' : 'shrink-0 text-zinc-400'}>
              {row.kept} de {row.found}
            </span>
          </li>)}
        </ul>
      </div>}
      <List title="O que será preservado" rows={preservedRows(report)} empty="Nada reconhecido." />
      <List title="Itens que o adaptador não importa" rows={skippedRows(report)} empty="Nenhum." />
      {triggers.dropped.length > 0 && <List title="Gatilhos que ficam de fora" rows={triggers.dropped} />}
      {triggers.partial.length > 0 && <List title="Gatilhos que entram sem um efeito" rows={triggers.partial} />}
      <List title="Seções que ficam só no arquivo guardado" rows={ignored} empty="Nenhuma." />
      {report.duplicates.length > 0 && <List title="Nomes repetidos"
        rows={report.duplicates.map(d => ({ key: d, label: d }))} />}
      {report.warnings.length > 0 && <List title="Avisos"
        rows={report.warnings.map(w => ({ key: w, label: w }))} />}
      <p className="text-xs text-zinc-500">
        O arquivo original é guardado inteiro: dá para baixar de volta no formato V38 depois. {sizeLine(report)}
      </p>
      {children}
    </>}
  </div>
}
