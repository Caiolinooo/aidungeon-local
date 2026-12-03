import { Component } from 'react'

// Sem isto, um erro de render em qualquer componente deixa a tela inteira em
// branco, sem mensagem. Com `key` trocando (a aba, a rota), o aviso some ao
// mudar de lugar e o resto do app continua de pé.
export default class ErrorBoundary extends Component {
  state = { error: null }

  static getDerivedStateFromError(error) {
    return { error }
  }

  componentDidCatch(error, info) {
    console.error('Erro de tela:', error, info?.componentStack)
  }

  render() {
    if (!this.state.error) return this.props.children
    return (
      <div role="alert" className="m-4 rounded-xl border border-danger-800 bg-danger-950/50 p-4 text-sm text-danger-300">
        <p className="font-semibold">Esta parte da tela encontrou um erro e não abriu.</p>
        <p className="mt-1 break-words font-mono text-xs opacity-80">{String(this.state.error?.message || this.state.error)}</p>
        <div className="mt-3 flex gap-2">
          <button
            type="button"
            onClick={() => this.setState({ error: null })}
            className="rounded-lg border border-subtle bg-elevated px-3 py-1.5 text-xs font-semibold text-primary"
          >
            Tentar de novo
          </button>
          <button
            type="button"
            onClick={() => window.location.reload()}
            className="rounded-lg border border-subtle bg-elevated px-3 py-1.5 text-xs font-semibold text-primary"
          >
            Recarregar a página
          </button>
        </div>
      </div>
    )
  }
}
