import React from 'react';
import { useTheme } from '../themeContext.jsx';
import { BookOpen, Check } from 'lucide-react';
import Modal from './Modal.jsx';
import { btnPrimary } from './modalUi.jsx';
import VoiceOutputControls from './VoiceOutputControls.jsx';

export default function ReaderPreferencesModal({ isOpen, onClose }) {
  const { theme, setTheme, readerPrefs, setReaderPrefs } = useTheme();

  if (!isOpen) return null;

  return (
    <Modal
      title="Preferências de leitura"
      icon={BookOpen}
      onClose={onClose}
      minimizable={false}
      layer="raised"
      footer={(
        <button type="button" onClick={onClose} className={btnPrimary}>
          Aplicar e fechar
        </button>
      )}
    >
      <div className="space-y-6 text-primary">
        {/* Theme Selector */}
        <div>
          <label className="text-xs font-semibold uppercase tracking-wider text-muted block mb-2.5">
            Tema
          </label>
          <div className="grid grid-cols-3 gap-2">
            <button
              type="button"
              onClick={() => setTheme('obsidian')}
              className={`flex flex-col items-center justify-center p-3 rounded-xl border text-xs font-medium transition ${
                theme === 'obsidian'
                  ? 'border-accent-pri bg-surface shadow-sm text-primary ring-1 ring-accent-pri'
                  : 'border-subtle hover:bg-surface/50 text-secondary'
              }`}
            >
              <div data-theme="obsidian" className="w-4 h-4 rounded-full bg-elevated border border-accent-500 mb-1.5 flex items-center justify-center">
                {theme === 'obsidian' && <Check className="w-2.5 h-2.5 text-accent-pri" />}
              </div>
              <span>Obsidiana</span>
              <span className="text-[10px] text-muted">Fantasia escura</span>
            </button>

            <button
              type="button"
              onClick={() => setTheme('parchment')}
              className={`flex flex-col items-center justify-center p-3 rounded-xl border text-xs font-medium transition ${
                theme === 'parchment'
                  ? 'border-accent-pri bg-surface shadow-sm text-primary ring-1 ring-accent-pri'
                  : 'border-subtle hover:bg-surface/50 text-secondary'
              }`}
            >
              <div data-theme="parchment" className="w-4 h-4 rounded-full bg-elevated border border-warn-700 mb-1.5 flex items-center justify-center">
                {theme === 'parchment' && <Check className="w-2.5 h-2.5 text-warn-800" />}
              </div>
              <span>Pergaminho</span>
              <span className="text-[10px] text-muted">Crônica</span>
            </button>

            <button
              type="button"
              onClick={() => setTheme('oled')}
              className={`flex flex-col items-center justify-center p-3 rounded-xl border text-xs font-medium transition ${
                theme === 'oled'
                  ? 'border-accent-pri bg-surface shadow-sm text-primary ring-1 ring-accent-pri'
                  : 'border-subtle hover:bg-surface/50 text-secondary'
              }`}
            >
              <div className="w-4 h-4 rounded-full bg-black border border-accent-pri mb-1.5 flex items-center justify-center">
                {theme === 'oled' && <Check className="w-2.5 h-2.5 text-accent-pri" />}
              </div>
              <span>OLED</span>
              <span className="text-[10px] text-muted">Meia-noite</span>
            </button>
          </div>
        </div>

        {/* Font Family */}
        <div>
          <label className="text-xs font-semibold uppercase tracking-wider text-muted block mb-2.5">
            Estilo da fonte
          </label>
          <div className="grid grid-cols-3 gap-2">
            <button
              type="button"
              onClick={() => setReaderPrefs({ fontFamily: 'serif' })}
              className={`min-h-11 p-2.5 rounded-xl border text-xs text-center transition font-serif ${
                readerPrefs.fontFamily === 'serif'
                  ? 'border-accent-pri bg-surface text-primary font-semibold ring-1 ring-accent-pri'
                  : 'border-subtle hover:bg-surface/50 text-secondary'
              }`}
            >
              Serifada (livro)
            </button>
            <button
              type="button"
              onClick={() => setReaderPrefs({ fontFamily: 'sans' })}
              className={`min-h-11 p-2.5 rounded-xl border text-xs text-center transition font-sans ${
                readerPrefs.fontFamily === 'sans'
                  ? 'border-accent-pri bg-surface text-primary font-semibold ring-1 ring-accent-pri'
                  : 'border-subtle hover:bg-surface/50 text-secondary'
              }`}
            >
              Sem serifa
            </button>
            <button
              type="button"
              onClick={() => setReaderPrefs({ fontFamily: 'mono' })}
              className={`min-h-11 p-2.5 rounded-xl border text-xs text-center transition font-mono ${
                readerPrefs.fontFamily === 'mono'
                  ? 'border-accent-pri bg-surface text-primary font-semibold ring-1 ring-accent-pri'
                  : 'border-subtle hover:bg-surface/50 text-secondary'
              }`}
            >
              Monoespaçada
            </button>
          </div>
        </div>

        {/* Font Size */}
        <div>
          <div className="flex items-center justify-between mb-2">
            <label className="text-xs font-semibold uppercase tracking-wider text-muted">
              Tamanho da fonte
            </label>
            <span className="text-xs font-mono font-medium text-accent-pri">
              {readerPrefs.fontSize}px
            </span>
          </div>
          <div className="flex items-center gap-3">
            <span className="text-xs text-muted">A</span>
            <input
              type="range"
              min="14"
              max="22"
              step="1"
              value={readerPrefs.fontSize}
              onChange={(e) => setReaderPrefs({ fontSize: Number(e.target.value) })}
              aria-label="Tamanho da fonte"
              className="w-full accent-accent-500 h-1.5 bg-zinc-700 rounded-lg appearance-none cursor-pointer"
            />
            <span className="text-base font-bold text-muted">A</span>
          </div>
        </div>

        {/* Line Height & Largura da coluna */}
        <div className="grid grid-cols-2 gap-4">
          <div>
            <label className="text-xs font-semibold uppercase tracking-wider text-muted block mb-2">
              Espaçamento
            </label>
            <div className="flex rounded-lg border border-subtle overflow-hidden p-0.5 bg-surface/60">
              {[
                { key: 'normal', label: 'Normal' },
                { key: 'relaxed', label: 'Folgado' },
                { key: 'loose', label: 'Largo' },
              ].map((lh) => (
                <button
                  key={lh.key}
                  type="button"
                  onClick={() => setReaderPrefs({ lineHeight: lh.key })}
                  className={`flex-1 min-h-9 py-1.5 text-[11px] font-medium rounded-md transition ${
                    readerPrefs.lineHeight === lh.key
                      ? 'bg-elevated text-primary shadow-sm font-semibold'
                      : 'text-secondary hover:text-primary'
                  }`}
                >
                  {lh.label}
                </button>
              ))}
            </div>
          </div>

          <div>
            <label className="text-xs font-semibold uppercase tracking-wider text-muted block mb-2">
              Largura da coluna
            </label>
            <div className="flex rounded-lg border border-subtle overflow-hidden p-0.5 bg-surface/60">
              {[
                { key: 'compact', label: 'Estreita' },
                { key: 'standard', label: 'Padrão' },
                { key: 'wide', label: 'Larga' },
                { key: 'full', label: 'Cheia' },
              ].map((cw) => (
                <button
                  key={cw.key}
                  type="button"
                  onClick={() => setReaderPrefs({ columnWidth: cw.key })}
                  className={`flex-1 min-h-9 py-1.5 text-[11px] font-medium rounded-md transition ${
                    readerPrefs.columnWidth === cw.key
                      ? 'bg-elevated text-primary shadow-sm font-semibold'
                      : 'text-secondary hover:text-primary'
                  }`}
                >
                  {cw.label}
                </button>
              ))}
            </div>
          </div>
        </div>

        {/* Voz: velocidade e volume, gravados por jogador */}
        <div className="border-t border-subtle pt-5">
          <VoiceOutputControls />
        </div>
      </div>
    </Modal>
  );
}
