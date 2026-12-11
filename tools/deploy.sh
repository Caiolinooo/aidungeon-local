#!/usr/bin/env bash
# deploy.sh -- Atualiza o staging ou o app principal na VM a partir do checkout
# git (G9). Roda na VM, como caio, de dentro do checkout (/home/caio/aidungeon-git):
#
#   tools/deploy.sh --target staging --ref origin/<branch> [--frontend]
#   tools/deploy.sh --target main --ref <commit>
#   tools/deploy.sh --target main --rollback <dir de backup> [--with-db]
#
# Deploy:
#   1. --ref: fetch + checkout --detach e reexecuta a versão nova deste script;
#   2. backup do banco (API de backup do sqlite) e do código em
#      $BACKUPS/deploy-<alvo>-<data>/ (commit anterior em DEPLOYED);
#   3. rsync do código do checkout por cima do alvo, sem tocar em .env, data/
#      e backend/venv;
#   4. pip install se o requirements.txt mudou (o staging usa o venv do app
#      principal);
#   5. --frontend: npm ci && npm run build no checkout e rsync do dist. Sem a
#      flag o dist do alvo fica como está (o fonte da v0.9.0 não está no repo, K0);
#   6. restart do serviço (as migrations rodam no boot) e tools/smoke_check.py.
#      Smoke falhou: volta o código do backup, reinicia e sai 1.
# O deploy não espera o jogador parar: a trava de 10 min sem uso saiu em
# 12/11/2026, a pedido do dono. --force e --idle-min ainda são aceitos, sem
# efeito, para comandos antigos não quebrarem.
#
# Rollback: backup do estado atual, código do backup indicado e restart.
# --with-db também copia o banco do backup por cima (perde o que foi gravado
# depois dele).
#
# Variáveis DEPLOY_* trocam caminhos e comandos (testes fora da VM).
# DEPLOY_MAINTENANCE_MINUTES=N (opcional) mostra "Voltamos em ~N min" a quem
# está jogando antes do restart e tira o aviso quando o smoke passa;
# DEPLOY_MAINTENANCE_MESSAGE dá o motivo. Sem a variável nada é avisado.
set -euo pipefail

CHECKOUT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKUPS="${DEPLOY_BACKUPS:-/home/caio/aidungeon-backups}"
ENV_FILE="${DEPLOY_ENV_FILE:-/home/caio/aidungeon/.env}"
VENV="${DEPLOY_VENV:-/home/caio/aidungeon/backend/venv}"
PY="${DEPLOY_PY:-python3}"
CODE=(backend/app backend/memory backend/migrations backend/schema.sql voice_server
      backend/requirements.txt backend/exporter.py backend/importer.py config)

TARGET="" REF="" ROLLBACK="" FRONTEND=0 WITH_DB=0
PASS=()

usage() {
    sed -n '2,8p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
}

die() {
    echo "deploy: $*" >&2
    exit 1
}

while (($#)); do
    case "$1" in
        --target) TARGET="$2"; PASS+=("$1" "$2"); shift 2 ;;
        --ref) REF="$2"; shift 2 ;;
        --rollback) ROLLBACK="$2"; PASS+=("$1" "$2"); shift 2 ;;
        --frontend) FRONTEND=1; PASS+=("$1"); shift ;;
        --with-db) WITH_DB=1; PASS+=("$1"); shift ;;
        --idle-min) shift 2 ;;      # aceito e ignorado (trava removida)
        --force) shift ;;           # idem
        -h|--help) usage; exit 0 ;;
        *) usage >&2; exit 2 ;;
    esac
done

case "$TARGET" in
    main) APP=/home/caio/aidungeon SERVICE=aidungeon PORT=2122 ;;
    staging) APP=/home/caio/aidungeon-staging SERVICE=aidungeon-staging PORT=2123 ;;
    *) usage >&2; exit 2 ;;
esac
APP="${DEPLOY_APP:-$APP}"
PORT="${DEPLOY_PORT:-$PORT}"
RESTART="${DEPLOY_RESTART:-sudo systemctl restart $SERVICE}"
STOP="${DEPLOY_STOP:-sudo systemctl stop $SERVICE}"

if [[ -n "$REF" ]]; then
    [[ -z "$(git -C "$CHECKOUT" status --porcelain --untracked-files=no)" ]] \
        || die "checkout com mudanças locais em $CHECKOUT"
    git -C "$CHECKOUT" fetch --quiet origin
    git -C "$CHECKOUT" checkout --quiet --detach "$REF"
    exec "$CHECKOUT/tools/deploy.sh" "${PASS[@]}"
fi

[[ -d "$APP/backend" && -f "$APP/data/aidungeon.db" ]] || die "$APP não parece um app instalado"

LLM_HEALTH=required
smoke() {
    "$PY" "$CHECKOUT/tools/smoke_check.py" --base "http://127.0.0.1:$PORT" \
        --env-file "$ENV_FILE" --db "$APP/data/aidungeon.db" --llm-health "$LLM_HEALTH"
}

backup() {
    local dest="$BACKUPS/deploy-$TARGET-$(date +%Y%m%d-%H%M%S)" items=()
    mkdir -p "$dest"
    "$PY" -c 'import sqlite3, sys
src, dst = sqlite3.connect(sys.argv[1]), sqlite3.connect(sys.argv[2])
src.backup(dst)
dst.close()
src.close()' "$APP/data/aidungeon.db" "$dest/aidungeon.db"
    for item in "${CODE[@]}" frontend/dist DEPLOYED; do
        if [[ -e "$APP/$item" ]]; then
            items+=("$item")
        fi
    done
    tar czf "$dest/code.tgz" -C "$APP" --exclude=__pycache__ "${items[@]}"
    echo "$dest"
}

restore_code() {
    local tmp
    tmp="$(mktemp -d)"
    tar xzf "$1/code.tgz" -C "$tmp"
    for item in "${CODE[@]}" frontend/dist DEPLOYED; do
        if [[ -d "$tmp/$item" ]]; then
            mkdir -p "$APP/$item"
            rsync -a --delete --exclude=__pycache__ "$tmp/$item/" "$APP/$item/"
        elif [[ -f "$tmp/$item" ]]; then
            cp -p "$tmp/$item" "$APP/$item"
        elif [[ "$item" == DEPLOYED ]]; then
            rm -f "$APP/DEPLOYED"
        fi
    done
    rm -rf "$tmp"
}

requirements_sum() {
    sha256sum "$APP/backend/requirements.txt" 2>/dev/null | cut -d' ' -f1
}

# Aviso de manutenção: só com DEPLOY_MAINTENANCE_MINUTES; falhar não para o deploy.
maintenance() {
    [[ -n "${DEPLOY_MAINTENANCE_MINUTES:-}" ]] || return 0
    "$PY" "$CHECKOUT/tools/maintenance_notice.py" --base "http://127.0.0.1:$PORT" \
        --env-file "$ENV_FILE" "$@" >/dev/null || true
}

if [[ -n "$ROLLBACK" ]]; then
    [[ -f "$ROLLBACK/code.tgz" ]] || die "sem $ROLLBACK/code.tgz"
    SAFETY="$(backup)"
    echo "estado atual salvo em $SAFETY"
    restore_code "$ROLLBACK"
    if ((WITH_DB)); then
        [[ -f "$ROLLBACK/aidungeon.db" ]] || die "sem $ROLLBACK/aidungeon.db"
        $STOP
        cp "$ROLLBACK/aidungeon.db" "$APP/data/aidungeon.db"
    fi
    $RESTART
    smoke || die "smoke falhou depois do rollback (estado anterior em $SAFETY)"
    echo "rollback de $TARGET para $ROLLBACK ok"
    exit 0
fi

# Narrador que já não estava ok antes do deploy (API externa fora, modelo que o
# provedor não lista) não reprova o deploy: em 03/12/2026 o dono trocou o
# narrador por um modelo de API que responde mas não aparece em /models, e o
# deploy de uma correção de tela voltou atrás sozinho. Estava ok: precisa
# continuar ok.
if ! "$PY" "$CHECKOUT/tools/smoke_check.py" --base "http://127.0.0.1:$PORT" \
        --env-file "$ENV_FILE" --wait-s 5 >/dev/null 2>&1; then
    LLM_HEALTH=report
    echo "aviso: o narrador já não estava ok antes do deploy; o smoke confere o resto"
fi

maintenance --minutes "${DEPLOY_MAINTENANCE_MINUTES:-5}" --message "${DEPLOY_MAINTENANCE_MESSAGE:-}"
COMMIT="$(git -C "$CHECKOUT" rev-parse HEAD)"
BACKUP="$(backup)"
echo "backup em $BACKUP"
BEFORE="$(requirements_sum)"

for item in "${CODE[@]}"; do
    if [[ -d "$CHECKOUT/$item" ]]; then
        mkdir -p "$APP/$item"
        rsync -a --delete --exclude=__pycache__ "$CHECKOUT/$item/" "$APP/$item/"
    else
        cp -p "$CHECKOUT/$item" "$APP/$item"
    fi
done
if [[ "$(requirements_sum)" != "$BEFORE" ]]; then
    "$VENV/bin/pip" install --quiet -r "$APP/backend/requirements.txt"
fi
if ((FRONTEND)); then
    (cd "$CHECKOUT/frontend" && npm ci --no-audit --no-fund && npm run build)
    mkdir -p "$APP/frontend/dist"
    rsync -a --delete "$CHECKOUT/frontend/dist/" "$APP/frontend/dist/"
fi
printf 'commit=%s\ndescribe=%s\ndeployed_at=%s\nbackup=%s\n' "$COMMIT" \
    "$(git -C "$CHECKOUT" describe --always --dirty)" "$(date -u +%FT%TZ)" "$BACKUP" \
    > "$APP/DEPLOYED"

$RESTART
if ! smoke; then
    echo "smoke falhou; voltando o código de $BACKUP" >&2
    restore_code "$BACKUP"
    $RESTART
    smoke || true
    maintenance --clear
    exit 1
fi
maintenance --clear
echo "deploy de $COMMIT em $TARGET ok (backup: $BACKUP)"
