// Teste de ponta a ponta da trilha musical no Chrome headless, sem rede.
//
//   npx vite build --outDir /tmp/x/dist && node scripts/soundtrack_e2e.js /tmp/x/dist [pasta-de-capturas]
//
// Serve o build em 127.0.0.1, responde a /api com uma aventura sintética e
// recusa qualquer outro host. Mede o som pela saída do AnalyserNode da trilha
// (depois do ganho), em desktop 1280x800 e celular 412x840 com toque.

import http from 'node:http'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import puppeteer from 'puppeteer-core'

const distDir = path.resolve(process.argv[2] || 'dist')
const shotDir = process.argv[3] ? path.resolve(process.argv[3]) : null
if (shotDir) fs.mkdirSync(shotDir, { recursive: true })

const ADV = 'adv-trilha'
const adventure = {
  id: ADV,
  title: 'Estrada de Vila Cinza',
  character_name: 'Iara',
  actions: [
    { id: 1, seq: 1, type: 'story', text: 'A estalagem cheira a lenha e chuva.', actor: 'narrator', created_at: '2026-12-10T10:00:00Z' },
    { id: 2, seq: 2, type: 'do', text: 'Iara pede um quarto.', actor: 'player', created_at: '2026-12-10T10:01:00Z' },
    { id: 3, seq: 3, type: 'story', text: 'O estalajadeiro entrega uma chave de ferro.', actor: 'narrator', created_at: '2026-12-10T10:01:05Z' },
  ],
}

function apiReply(url) {
  const p = url.pathname.replace(/^\/api/, '')
  if (p === '/auth/check') return { ok: true, username: 'teste', role: 'admin' }
  if (p === `/adventures/${ADV}`) return adventure
  if (p.endsWith('/events/history')) return { events: [], has_more: false }
  if (p.endsWith('/map')) return null
  return []
}

const types = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.svg': 'image/svg+xml', '.json': 'application/json', '.webmanifest': 'application/manifest+json', '.png': 'image/png', '.woff2': 'font/woff2' }
const server = http.createServer((req, res) => {
  const url = new URL(req.url, 'http://x')
  if (url.pathname.startsWith('/api/')) {
    res.writeHead(200, { 'content-type': 'application/json' })
    res.end(JSON.stringify(apiReply(url)))
    return
  }
  let file = path.join(distDir, decodeURIComponent(url.pathname))
  if (!file.startsWith(distDir) || !fs.existsSync(file) || fs.statSync(file).isDirectory()) file = path.join(distDir, 'index.html')
  res.writeHead(200, { 'content-type': types[path.extname(file)] || 'application/octet-stream' })
  fs.createReadStream(file).pipe(res)
})
await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
const origin = `http://127.0.0.1:${server.address().port}`

// WAV curto do "arquivo do jogador": 2 s de 330 Hz, gerado aqui.
function wavFile(target) {
  const sr = 22050
  const n = sr * 2
  const buf = Buffer.alloc(44 + n * 2)
  buf.write('RIFF', 0); buf.writeUInt32LE(36 + n * 2, 4); buf.write('WAVE', 8)
  buf.write('fmt ', 12); buf.writeUInt32LE(16, 16); buf.writeUInt16LE(1, 20); buf.writeUInt16LE(1, 22)
  buf.writeUInt32LE(sr, 24); buf.writeUInt32LE(sr * 2, 28); buf.writeUInt16LE(2, 32); buf.writeUInt16LE(16, 34)
  buf.write('data', 36); buf.writeUInt32LE(n * 2, 40)
  for (let i = 0; i < n; i += 1) buf.writeInt16LE(Math.round(Math.sin(2 * Math.PI * 330 * i / sr) * 12000), 44 + i * 2)
  fs.writeFileSync(target, buf)
  return target
}

const results = []
const external = []
function check(name, ok, detail = '') {
  results.push({ name, ok: Boolean(ok), detail })
  console.log(`${ok ? 'ok  ' : 'FAIL'} ${name}${detail ? ` — ${detail}` : ''}`)
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

async function waitAttr(page, sel, attr, values, timeout = 8000) {
  try {
    await page.waitForFunction((s, a, v) => v.includes(document.querySelector(s)?.getAttribute(a)), { timeout }, sel, attr, values)
    return true
  } catch {
    return false
  }
}

// RMS médio da saída da trilha, lido no AnalyserNode dela (depois do ganho).
async function outputRms(page, ms = 1500) {
  return page.evaluate(async (wait) => {
    const ctx = window.__st.trilha
    if (!ctx || ctx.state !== 'running') return 0
    const an = window.__stTap
    if (!an) return -1
    const data = new Float32Array(an.fftSize)
    let sum = 0
    let count = 0
    const end = performance.now() + wait
    while (performance.now() < end) {
      an.getFloatTimeDomainData(data)
      for (const v of data) sum += v * v
      count += data.length
      await new Promise((r) => setTimeout(r, 40))
    }
    return Math.sqrt(sum / Math.max(1, count))
  }, ms)
}

async function run(label, viewport) {
  const browserCtx = await browser.createBrowserContext()
  const page = await browserCtx.newPage()
  await page.setViewport(viewport)
  await page.setRequestInterception(true)
  page.on('request', (req) => {
    if (req.url().startsWith(origin) || req.url().startsWith('data:') || req.url().startsWith('blob:')) req.continue()
    else {
      external.push(req.url())
      req.abort()
    }
  })
  const errors = []
  page.on('pageerror', (e) => errors.push(String(e)))
  // O analisador da trilha é o único criado pelo app; guardamos o primeiro.
  await page.evaluateOnNewDocument(() => {
    window.__st = { contexts: 0, trilha: null }
    const Base = window.AudioContext
    window.AudioContext = class extends Base {
      constructor(...args) { super(...args); window.__st.contexts += 1 }
      createAnalyser() {
        const an = super.createAnalyser()
        if (!window.__stTap) { window.__st.trilha = this; window.__stTap = an }
        return an
      }
    }
  })
  await page.goto(`${origin}/login`, { waitUntil: 'domcontentloaded' })
  await page.evaluate(() => localStorage.setItem('aidl_token', 'token-de-teste'))
  await page.goto(`${origin}/adventures/${ADV}/novel`, { waitUntil: 'networkidle0' })
  await page.waitForSelector('.st-toggle', { timeout: 10000 })

  const tag = `[${label}]`
  check(`${tag} começa desligada`, await page.$eval('.st-toggle', (b) => b.dataset.status) === 'off')
  check(`${tag} nenhum AudioContext antes do jogador optar`, await page.evaluate(() => window.__st.contexts) === 0)

  await page.click('.st-toggle')
  await page.waitForSelector('.st-panel')
  const box = await page.$eval('.st-panel', (el) => { const r = el.getBoundingClientRect(); return { l: r.left, r: r.right, t: r.top, b: r.bottom } })
  check(`${tag} painel cabe na tela`, box.l >= 0 && box.r <= viewport.width && box.t >= 0 && box.b <= viewport.height, JSON.stringify(box))
  const noHScroll = await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)
  check(`${tag} sem rolagem horizontal`, noHScroll)

  await page.click('.st-switch input')
  const playing = await waitAttr(page, '.st-toggle', 'data-status', ['playing'])
  const audible = await waitAttr(page, '.st-toggle', 'data-audible', ['true'])
  check(`${tag} ligou e toca`, playing)
  check(`${tag} sinal audível na saída (AnalyserNode)`, audible)
  const normal = await outputRms(page)
  check(`${tag} RMS de saída`, normal > 0.01, normal.toFixed(4))
  if (shotDir) await page.screenshot({ path: path.join(shotDir, `trilha-${label}-painel.png`) })

  // Narração começa: música abaixa; termina: volta.
  await page.evaluate(() => window.dispatchEvent(new CustomEvent('aidl:voice-activity', { detail: { active: true } })))
  await sleep(1200)
  const duckedLevel = await outputRms(page)
  const statusDucked = await page.$eval('.st-status', (el) => el.textContent)
  check(`${tag} abaixa durante a voz`, duckedLevel < normal * 0.6 && /mais baixo/.test(statusDucked), `${duckedLevel.toFixed(4)} vs ${normal.toFixed(4)}`)
  await page.evaluate(() => window.dispatchEvent(new CustomEvent('aidl:voice-activity', { detail: { active: false } })))
  await sleep(1200)
  const back = await outputRms(page)
  check(`${tag} volta depois da voz`, back > duckedLevel * 1.5, back.toFixed(4))

  // Volume 0 silencia.
  await page.$eval('.st-panel input[type="range"]', (el) => {
    const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set
    set.call(el, '0')
    el.dispatchEvent(new Event('input', { bubbles: true }))
  })
  await sleep(1500)
  const muted = await outputRms(page, 800)
  check(`${tag} volume 0 silencia`, muted < 0.003, muted.toFixed(5))
  await page.$eval('.st-panel input[type="range"]', (el) => {
    const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set
    set.call(el, '70')
    el.dispatchEvent(new Event('input', { bubbles: true }))
  })

  // Troca de tema.
  await page.select('.st-panel select', 'cripta')
  await sleep(800)
  check(`${tag} troca de tema segue tocando`, await waitAttr(page, '.st-toggle', 'data-audible', ['true']))

  // Arquivo do jogador.
  const input = await page.$('.st-file-input')
  await input.uploadFile(wavFile(path.join(shotDir || os.tmpdir(), `trilha-e2e-${label}.wav`)))
  await page.waitForFunction(() => document.querySelector('.st-panel select')?.value === 'arquivo', { timeout: 5000 }).catch(() => {})
  const fileOn = await waitAttr(page, '.st-toggle', 'data-audible', ['true'])
  check(`${tag} arquivo do jogador toca`, fileOn && await page.$eval('.st-panel select', (s) => s.value) === 'arquivo')
  const fileNote = await page.$eval('.st-panel', (el) => el.textContent)
  check(`${tag} avisa que o arquivo não é portátil`, /não entra no save/.test(fileNote) && /\.aidl\.zip/.test(fileNote))

  // Escape fecha só o painel.
  await page.keyboard.press('Escape')
  check(`${tag} Escape fecha o painel`, await page.$('.st-panel') === null && await page.$('.st-toggle') !== null)

  // Aba escondida pausa; visível retoma.
  await page.evaluate(() => {
    Object.defineProperty(document, 'hidden', { configurable: true, get: () => true })
    document.dispatchEvent(new Event('visibilitychange'))
  })
  check(`${tag} aba escondida pausa`, await waitAttr(page, '.st-toggle', 'data-status', ['paused'], 3000))
  await page.evaluate(() => {
    Object.defineProperty(document, 'hidden', { configurable: true, get: () => false })
    document.dispatchEvent(new Event('visibilitychange'))
  })
  check(`${tag} volta a tocar ao mostrar a aba`, await waitAttr(page, '.st-toggle', 'data-status', ['playing'], 3000))

  // Recarregar: preferência e arquivo da campanha ficam; sem gesto o navegador bloqueia.
  await page.reload({ waitUntil: 'networkidle0' })
  await page.waitForSelector('.st-toggle')
  const afterReload = await waitAttr(page, '.st-toggle', 'data-status', ['blocked', 'playing'])
  const reloadStatus = await page.$eval('.st-toggle', (b) => b.dataset.status)
  check(`${tag} preferência da campanha sobrevive ao recarregar`, afterReload, reloadStatus)
  if (reloadStatus === 'blocked') {
    if (shotDir) await page.screenshot({ path: path.join(shotDir, `trilha-${label}-bloqueada.png`) })
    await page.click('.vn-title')
    check(`${tag} autoplay bloqueado: um toque solta o som`, await waitAttr(page, '.st-toggle', 'data-status', ['playing']))
  }
  await page.click('.st-toggle')
  await page.waitForSelector('.st-panel')
  check(`${tag} arquivo guardado no navegador (IndexedDB)`, await page.$eval('.st-panel select', (s) => s.value) === 'arquivo')
  await page.keyboard.press('Escape')

  // Outra campanha começa em silêncio.
  await page.evaluate(() => { history.pushState({}, '', '/adventures/outra/novel'); dispatchEvent(new PopStateEvent('popstate')) })
  await sleep(1500)
  const other = await page.$eval('.st-toggle', (b) => b.dataset.status).catch(() => 'sem-botao')
  check(`${tag} outra campanha começa desligada`, other === 'off', other)

  // Sair da cena: o contexto da trilha fecha.
  await page.evaluate(() => { history.pushState({}, '', '/'); dispatchEvent(new PopStateEvent('popstate')) })
  await sleep(800)
  check(`${tag} sair da cena fecha o áudio`, await page.evaluate(() => window.__st.trilha?.state) === 'closed')

  check(`${tag} sem erros de página`, errors.length === 0, errors.join(' | '))
  await browserCtx.close()
}

const browser = await puppeteer.launch({
  executablePath: process.env.CHROME || '/usr/bin/google-chrome',
  headless: true,
  args: ['--no-sandbox', '--autoplay-policy=document-user-activation-required', '--proxy-server=127.0.0.1:9', `--proxy-bypass-list=127.0.0.1`],
})
try {
  await run('desktop', { width: 1280, height: 800 })
  await run('celular', { width: 412, height: 840, deviceScaleFactor: 2, isMobile: true, hasTouch: true })
} finally {
  await browser.close()
  server.close()
}
check('nenhum pedido para fora de 127.0.0.1', external.length === 0, external.join(', '))
const failed = results.filter((r) => !r.ok)
console.log(`\n${results.length - failed.length}/${results.length} verificações passaram`)
process.exit(failed.length ? 1 : 0)
