import { useEffect, useState } from 'react'
import { MessageCircle, MessagesSquare } from 'lucide-react'
import Modal from './Modal.jsx'
import { btnSecondary } from './modalUi.jsx'
import NpcConversation from './drawer/NpcConversation.jsx'
import AskNarrator from './AskNarrator.jsx'
import { conversationTabs } from './askNarrator.js'

// Painel de conversa sobre a partida, sem trocar de tela. Duas abas:
// a conversa particular com o NPC do retrato e "Perguntar ao narrador" (fora
// da ficção). Aberto pelo menu, sem NPC, mostra só a pergunta ao narrador.
// Fechar (Esc, ✕, "Voltar à cena") devolve o foco a quem abriu; o compositor
// e o feed ficam como estavam, e o turno não anda.
export default function SceneConversation({ adventureId, card, initialTab = 'talk', onClose, onOpenSheet }) {
  const tabs = conversationTabs(card)
  const [tab, setTab] = useState(card ? initialTab : 'ask')
  useEffect(() => { setTab(card ? initialTab : 'ask') }, [card?.id, initialTab]) // eslint-disable-line react-hooks/exhaustive-deps
  const active = tabs.some((row) => row.key === tab) ? tab : tabs[0].key
  const name = String(card?.title || 'Personagem')
  const title = active === 'ask' ? 'Perguntar ao narrador' : `Conversa com ${name}`
  return (
    <Modal
      title={title}
      icon={active === 'ask' ? MessageCircle : MessagesSquare}
      onClose={onClose}
      minimizable={false}
      footer={(
        <>
          {onOpenSheet && card && active === 'talk' && (
            <button
              type="button"
              onClick={() => onOpenSheet(card)}
              aria-label={`Ver a ficha de ${name}`}
              className="mr-auto min-h-11 text-xs font-semibold text-secondary underline-offset-2 hover:text-primary hover:underline sm:min-h-10"
            >
              Ver a ficha
            </button>
          )}
          <button type="button" onClick={onClose} className={btnSecondary}>
            Voltar à cena
          </button>
        </>
      )}
    >
      {tabs.length > 1 && (
        <div role="tablist" aria-label="Tipo de conversa" className="mb-3 flex gap-1">
          {tabs.map((row) => (
            <button
              key={row.key}
              type="button"
              role="tab"
              aria-selected={active === row.key}
              onClick={() => setTab(row.key)}
              className={`min-h-11 min-w-0 flex-1 truncate rounded-full px-3 text-xs font-semibold sm:min-h-9 sm:flex-none ${active === row.key ? 'bg-accent-pri text-canvas' : 'border border-subtle bg-surface text-secondary hover:text-primary'}`}
            >
              {row.label}
            </button>
          ))}
        </div>
      )}
      {active === 'talk' && card ? (
        <>
          <p className="mb-3 text-xs text-muted">
            Conversa particular: só você vê estas falas. Não gasta turno nem muda a cena agora;
            {' '}{name} lembra do que foi dito e o narrador leva isso em conta quando {name} estiver em cena.
          </p>
          <NpcConversation key={card.id} adventureId={adventureId} card={card} embedded />
        </>
      ) : (
        <AskNarrator adventureId={adventureId} />
      )}
    </Modal>
  )
}
