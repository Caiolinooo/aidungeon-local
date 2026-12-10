import WorldStartJourney from './WorldStartJourney.jsx'

// Joga uma publicação pelo snapshot da versão escolhida (funciona mesmo que o
// cenário original tenha sido apagado). Mesma jornada em etapas da Home.
export default function PublicationPlayModal({ publication, onClose }) {
  const snapshot = publication.snapshot || {}
  return (
    <WorldStartJourney
      kind="publication"
      id={publication.id}
      version={publication.selected_version}
      source={snapshot}
      title={publication.title || snapshot.title || 'Mundo publicado'}
      description={publication.description || snapshot.description || ''}
      cover={publication.cover_image}
      note={`Versão ${publication.selected_version}. A aventura começa do snapshot publicado, sem ações ou jogadores do original.`}
      onClose={onClose}
    />
  )
}
