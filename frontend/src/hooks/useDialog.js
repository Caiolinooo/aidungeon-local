import { useEffect, useRef } from 'react'

const FOCUSABLE_SELECTOR = [
  'a[href]',
  'button:not([disabled])',
  'textarea:not([disabled])',
  'input:not([disabled]):not([type="hidden"])',
  'select:not([disabled])',
  '[tabindex]:not([tabindex="-1"])',
].join(',')

function focusableElements(root) {
  return Array.from(root.querySelectorAll(FOCUSABLE_SELECTOR)).filter((el) => {
    if (el.tabIndex < 0) return false
    if (el.closest('[inert], [hidden]')) return false
    return el.getClientRects().length > 0
  })
}

// Janelas abertas, a de cima por último: só ela responde a Escape e Tab
// (a janela de clonagem abre por cima da gaveta).
const openDialogs = []

// Enquanto `open`: Escape chama onClose, foco entra no container, Tab fica preso
// e o foco anterior volta ao fechar. O caller define role="dialog" e aria-modal.
export function useDialog(open, onClose) {
  const ref = useRef(null)
  const onCloseRef = useRef(onClose)
  onCloseRef.current = onClose

  useEffect(() => {
    if (!open) return undefined
    const node = ref.current
    if (!node) return undefined

    const previouslyFocused = document.activeElement
    const token = {}
    openDialogs.push(token)

    const focusContainer = () => {
      if (!node.hasAttribute('tabindex')) node.setAttribute('tabindex', '-1')
      node.focus()
    }

    // Um campo marcado com data-autofocus recebe o foco; se o primeiro item for
    // só o fechar/minimizar do cabeçalho, o foco fica no painel (sem anel no ✕
    // e sem abrir o teclado do celular num campo que a pessoa não tocou).
    const items = focusableElements(node)
    const wanted = node.querySelector('[data-autofocus]')
    if (wanted instanceof HTMLElement) wanted.focus()
    else if (items.length > 0 && !items[0].hasAttribute('data-dialog-chrome')) items[0].focus()
    else focusContainer()

    const onKeyDown = (event) => {
      if (openDialogs[openDialogs.length - 1] !== token) return
      if (event.key === 'Escape') {
        event.preventDefault()
        event.stopPropagation()
        onCloseRef.current?.()
        return
      }
      if (event.key !== 'Tab') return

      const current = focusableElements(node)
      if (current.length === 0) {
        event.preventDefault()
        focusContainer()
        return
      }
      const first = current[0]
      const last = current[current.length - 1]
      const active = document.activeElement
      const outside = !node.contains(active)
      if (event.shiftKey) {
        if (active === first || outside) {
          event.preventDefault()
          last.focus()
        }
      } else if (active === last || outside) {
        event.preventDefault()
        first.focus()
      }
    }

    document.addEventListener('keydown', onKeyDown, true)
    return () => {
      document.removeEventListener('keydown', onKeyDown, true)
      const index = openDialogs.indexOf(token)
      if (index >= 0) openDialogs.splice(index, 1)
      if (
        previouslyFocused instanceof HTMLElement &&
        previouslyFocused.isConnected &&
        previouslyFocused !== node &&
        !node.contains(previouslyFocused)
      ) {
        previouslyFocused.focus()
      }
    }
  }, [open])

  return ref
}
