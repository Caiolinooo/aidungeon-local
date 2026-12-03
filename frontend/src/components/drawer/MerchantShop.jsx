import { useState } from 'react'

export default function MerchantShop({ shop, inventory, busy, act }) {
  const [offers, setOffers] = useState({})
  return <details className="my-2 rounded border border-subtle p-2">
    <summary>{shop.name} · Caixa {shop.gold} de ouro</summary>
    {shop.stock.map(row => <form key={row.name} className="mt-2 flex flex-wrap items-center gap-2"
      onSubmit={event => {
        event.preventDefault()
        act({ kind: 'buy', item: row.name, target: shop.name, gold: Number(offers[row.name] ?? row.price) })
      }}>
      <strong>{row.name}</strong><span>{row.qty} em estoque · {row.price} de ouro</span>
      <label>Oferta <input type="number" min="1" max={row.price} required
        className="w-16 rounded bg-surface p-1" value={offers[row.name] ?? row.price}
        onChange={e => setOffers({ ...offers, [row.name]: e.target.value })} /></label>
      <button disabled={busy || row.qty < 1}>Comprar 1</button>
      {inventory.some(item => item.name === row.name) && <button type="button" disabled={busy}
        onClick={() => act({kind: 'sell', target: shop.name, item: row.name})}>
        Vender por {Math.max(1, Math.floor(row.price / 2))}
      </button>}
    </form>)}
  </details>
}
