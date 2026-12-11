// "Perguntar ao narrador": regras puras da conversa fora da ficção.
// A troca vive só nesta sessão do navegador (memória da página): o servidor
// não guarda pergunta nem resposta, e recarregar a página começa do zero.

export const ASK_MAX_QUESTION = 600
export const ASK_MAX_ANSWER = 2400
export const ASK_HISTORY = 6
const KEEP = 40

const sessions = new Map()

export function askSession(adventureId) {
  return sessions.get(String(adventureId || '')) || []
}

export function rememberExchange(adventureId, question, answer) {
  const key = String(adventureId || '')
  const q = String(question || '').trim()
  const a = String(answer || '').trim()
  if (!key || !q || !a) return askSession(key)
  const next = [...askSession(key), { question: q, answer: a }].slice(-KEEP)
  sessions.set(key, next)
  return next
}

export function clearAskSession(adventureId) {
  if (adventureId == null) sessions.clear()
  else sessions.delete(String(adventureId))
}

// O que volta ao servidor como contexto: as últimas trocas, nos limites dele.
export function askHistory(exchanges) {
  return (Array.isArray(exchanges) ? exchanges : [])
    .filter((row) => row && row.question && row.answer)
    .slice(-ASK_HISTORY)
    .map((row) => ({
      question: String(row.question).slice(0, ASK_MAX_QUESTION),
      answer: String(row.answer).slice(0, ASK_MAX_ANSWER),
    }))
}

export function askQuestion(text) {
  return String(text ?? '').replace(/\s+/g, ' ').trim().slice(0, ASK_MAX_QUESTION)
}

// Perguntas prontas para quem não sabe por onde começar.
export const ASK_EXAMPLES = [
  'O que aconteceu até agora?',
  'Como funcionam os testes e os dados?',
  'Quem são os personagens desta cena?',
]

// Abas do painel de conversa: com NPC aberto, as duas; pelo menu, só a pergunta.
export function conversationTabs(card) {
  const ask = { key: 'ask', label: 'Perguntar ao narrador' }
  if (!card) return [ask]
  const name = String(card.title || 'Personagem').split(',')[0].trim() || 'Personagem'
  return [{ key: 'talk', label: `Conversa com ${name}` }, ask]
}

// Frases de abertura: no máximo três, sem repetição, só texto curto.
export function starterChips(starters) {
  const out = []
  for (const raw of Array.isArray(starters) ? starters : []) {
    const text = String(raw ?? '').replace(/\s+/g, ' ').trim()
    if (text && text.length <= 160 && !out.includes(text)) out.push(text)
    if (out.length >= 3) break
  }
  return out
}

// Sessão encerrada (401, troca de conta): a conversa não passa para outra pessoa.
if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
  window.addEventListener('aidl:unauthorized', () => sessions.clear())
}
