import Modal from './Modal.jsx'
import NpcConversation from './drawer/NpcConversation.jsx'

// Conversa aberta pelo retrato da cena, como no Voyage: uma janela sobre a
// partida, sem trocar de tela. Fechar (Esc, ✕, "Voltar à cena") devolve o
// foco ao retrato; o compositor e o feed ficam como estavam, e o turno não anda.
export default function SceneConversation({ adventureId, card, onClose, onOpenSheet }) {
  if (!card) return null
  const name = String(card.title || 'Personagem')
  return (
    <Modal title={`Conversa com ${name}`} onClose={onClose} minimizable={false}>
      <p className="mb-3 text-xs text-muted">
        Conversa particular. Não gasta turno nem muda a cena agora; {name} lembra do que foi dito
        e o narrador leva isso em conta quando {name} estiver em cena.
      </p>
      <NpcConversation key={card.id} adventureId={adventureId} card={card} embedded />
      <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-subtle pt-3">
        {onOpenSheet ? (
          <button
            type="button"
            onClick={() => onOpenSheet(card)}
            className="min-h-11 text-xs font-semibold text-secondary underline-offset-2 hover:text-primary hover:underline sm:min-h-8"
          >
            Ver a ficha de {name}
          </button>
        ) : <span />}
        <button
          type="button"
          onClick={onClose}
          className="min-h-11 rounded-full border border-subtle bg-surface px-4 text-sm font-semibold text-primary hover:border-accent-pri/60 sm:min-h-9"
        >
          Voltar à cena
        </button>
      </div>
    </Modal>
  )
}
