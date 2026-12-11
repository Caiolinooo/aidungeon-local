// Trilha do mundo, no editor de cenário: as faixas enviadas aqui valem para
// toda aventura criada deste mundo.
import SoundtrackLibrary from './soundtrack/SoundtrackLibrary.jsx'

export default function ScenarioSoundtrack({ scenarioId }) {
  return (
    <section className="mt-6 rounded-xl border border-zinc-800 bg-zinc-900 p-4" data-testid="scenario-soundtrack">
      <h2 className="text-sm font-semibold">Trilha do mundo</h2>
      <p className="mb-3 mt-1 text-xs text-zinc-500">
        Envie faixas e escolha quando cada uma toca: exploração, combate, cidade, tensão, criação de personagem
        ou um lugar do mapa. Quem jogar este mundo ouve estas faixas ao ligar a trilha; a campanha pode trocar
        qualquer uma pela sua.
      </p>
      <SoundtrackLibrary scope="scenario" id={scenarioId} />
    </section>
  )
}
