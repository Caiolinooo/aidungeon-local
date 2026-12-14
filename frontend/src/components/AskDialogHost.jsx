import { useEffect, useId, useState, useSyncExternalStore } from 'react'
import { CircleHelp, PencilLine, TriangleAlert } from 'lucide-react'

import { currentAsk, dismissAsk, settleAsk, subscribeAsk } from './askDialog.js'
import Modal from './Modal.jsx'
import { btnDanger, btnPrimary, btnSecondary, inputCls } from './modalUi.jsx'

// Mostra a pergunta aberta por confirmDialog / promptDialog. Fica acima de
// qualquer outra janela (a pergunta pode nascer dentro de um modal ou da gaveta).
export default function AskDialogHost() {
  const ask = useSyncExternalStore(subscribeAsk, currentAsk, () => null)
  if (!ask) return null
  return <AskDialog key={ask.id} ask={ask} />
}

function AskDialog({ ask }) {
  const [text, setText] = useState(ask.initial || '')
  const fieldId = useId()
  const isPrompt = ask.kind === 'prompt'
  useEffect(() => setText(ask.initial || ''), [ask.id]) // eslint-disable-line react-hooks/exhaustive-deps

  const accept = (event) => {
    event?.preventDefault()
    settleAsk(ask.id, isPrompt ? text : true)
  }
  const Input = ask.multiline ? 'textarea' : 'input'
  return (
    <Modal
      title={ask.title}
      icon={ask.danger ? TriangleAlert : isPrompt ? PencilLine : CircleHelp}
      onClose={() => dismissAsk(ask.id)}
      minimizable={false}
      layer="top"
      footer={(
        <>
          <button type="button" onClick={() => dismissAsk(ask.id)} className={btnSecondary} data-autofocus={ask.danger && !isPrompt ? '' : undefined}>
            {ask.cancelLabel}
          </button>
          <button type="submit" form={fieldId + '-form'} className={ask.danger ? btnDanger : btnPrimary} data-autofocus={!ask.danger && !isPrompt ? '' : undefined}>
            {ask.confirmLabel}
          </button>
        </>
      )}
    >
      <form id={fieldId + '-form'} onSubmit={accept} className="flex flex-col gap-3" data-testid="ask-dialog">
        {isPrompt ? (
          <>
            <label htmlFor={fieldId} className="text-sm text-primary">{ask.message}</label>
            <Input
              id={fieldId}
              data-autofocus=""
              value={text}
              maxLength={ask.maxLength}
              rows={ask.multiline ? 3 : undefined}
              onChange={(event) => setText(event.target.value)}
              className={inputCls}
            />
          </>
        ) : (
          <p className="whitespace-pre-line text-sm text-primary">{ask.message}</p>
        )}
      </form>
    </Modal>
  )
}
