#!/usr/bin/env bash
# Module 06 — Overclock GPU via le gouverneur cyan-skillfish (tag v0.4.15 figé).
# Cycle de vie complet : clone figé, build Rust, validation et configuration TOML.
set -uo pipefail
# shellcheck disable=SC1091
source "${BC250_ROOT}/lib/common.sh"

GOVERNOR_TAG="v0.4.15"
GOVERNOR_TAG_COMMIT="34cea69cdf617d1ad05edc71c4c61df501a13c8e"
GOVERNOR_REPO_URL="https://github.com/filippor/cyan-skillfish-governor.git"
REPO_DIR="${GOVERNOR_BUILD_ROOT:-/tmp/bc250-beast-build}/cyan-skillfish-governor"
CONF_DIR="${GOVERNOR_CONF_DIR:-/etc/cyan-skillfish-governor-smu}"
CONF_FILE="${CONF_DIR}/config.toml"

GOVERNOR_FREQ_MIN=500
GOVERNOR_FREQ_MAX=2400
GOVERNOR_VOLT_MIN=700
GOVERNOR_VOLT_MAX=1150
GOVERNOR_TEMP_MAX=100

# Valide les bornes documentées avant toute écriture (config existante intacte).
governor_validate_inputs() {
    local temp="$1" freq="$2" volt="$3"
    if ! [[ "$temp" =~ ^[0-9]+$ ]] || (( temp > GOVERNOR_TEMP_MAX )); then
        die "GPU_TEMP_TARGET_C=${temp} invalide : entier 0..${GOVERNOR_TEMP_MAX} attendu."
    fi
    if ! [[ "$freq" =~ ^[0-9]+$ ]] || (( freq < GOVERNOR_FREQ_MIN || freq > GOVERNOR_FREQ_MAX )); then
        die "GPU_FREQ_MHZ=${freq} hors bornes : entier ${GOVERNOR_FREQ_MIN}..${GOVERNOR_FREQ_MAX} attendu."
    fi
    if [[ -n "$volt" ]]; then
        if ! [[ "$volt" =~ ^[0-9]+$ ]] || (( volt < GOVERNOR_VOLT_MIN || volt > GOVERNOR_VOLT_MAX )); then
            die "GPU_VOLT_MV=${volt} hors bornes : entier ${GOVERNOR_VOLT_MIN}..${GOVERNOR_VOLT_MAX} attendu (ou vide)."
        fi
    fi
}

# Extrait les safe-points non commentés de default-config.toml (fréquence tension).
governor_default_safe_points() {
    local default_cfg="$1"
    [[ -f "$default_cfg" ]] || die "default-config.toml introuvable : $default_cfg"
    awk '
        /^[[:space:]]*#/ { next }
        /^[[:space:]]*\[\[safe-points\]\][[:space:]]*$/ { in_sp = 1; freq = ""; volt = ""; next }
        /^[[:space:]]*\[/ { in_sp = 0; next }
        in_sp && /^[[:space:]]*frequency[[:space:]]*=/ {
            split($0, a, "="); gsub(/[^0-9]/, "", a[2]); freq = a[2]
        }
        in_sp && /^[[:space:]]*voltage[[:space:]]*=/ {
            split($0, a, "="); gsub(/[^0-9]/, "", a[2]); volt = a[2]
            if (freq != "" && volt != "") print freq, volt
            freq = ""; volt = ""
        }
    ' "$default_cfg"
}

# Reprend la courbe amont jusqu'à freq, avec la tension du point cible.
governor_resolve_safe_points() {
    local default_cfg="$1" target_freq="$2" target_volt="$3"
    local line point_freq point_volt resolved=""
    local points=() prev_volt=0

    while read -r point_freq point_volt; do
        [[ -n "${point_freq:-}" && -n "${point_volt:-}" ]] || continue
        (( point_freq <= target_freq )) || continue
        if (( point_freq == target_freq )); then
            resolved="$point_volt"
        fi
        points+=("${point_freq} ${point_volt}")
    done < <(governor_default_safe_points "$default_cfg")

    if [[ -z "$target_volt" ]]; then
        [[ -n "$resolved" ]] || die "GPU_FREQ_MHZ=${target_freq} absent des safe-points non commentés de default-config.toml : aucune tension inventée."
    else
        resolved="$target_volt"
    fi

    # Remplace ou ajoute le point cible, puis vérifie la monotonicité des tensions.
    local out=() found_target=0
    for line in "${points[@]}"; do
        read -r point_freq point_volt <<< "$line"
        if (( point_freq == target_freq )); then
            point_volt="$resolved"
            found_target=1
        fi
        (( point_volt >= prev_volt )) \
            || die "Courbe non monotone : ${point_volt} mV à ${point_freq} MHz < ${prev_volt} mV au palier précédent."
        prev_volt="$point_volt"
        out+=("${point_freq} ${point_volt}")
    done
    if (( found_target == 0 )); then
        (( resolved >= prev_volt )) \
            || die "Courbe non monotone : ${resolved} mV à ${target_freq} MHz < ${prev_volt} mV au palier précédent."
        out+=("${target_freq} ${resolved}")
    fi
    (( ${#out[@]} > 0 )) || die "Aucun safe-point exploitable dans $default_cfg."

    for line in "${out[@]}"; do
        read -r point_freq point_volt <<< "$line"
        printf '[[safe-points]]\nfrequency = %s\nvoltage = %s\n\n' "$point_freq" "$point_volt"
    done
}

# Rend le TOML complet (format v0.4.15 : [temperature] throttling + safe-points).
governor_render_config() {
    local temp="$1" freq="$2" volt="$3" default_cfg="$4"
    governor_validate_inputs "$temp" "$freq" "$volt"
    printf '# Généré par bc250-beast - module 06\n'
    printf '# Régler et tester manuellement avant activation au boot.\n\n'
    printf '[temperature]\nthrottling = %s\n\n' "$temp"
    governor_resolve_safe_points "$default_cfg" "$freq" "$volt"
}

# Exige le commit exact du tag après checkout.
governor_require_tag_head() {
    local repo_dir="$1" head
    head="$(git -C "$repo_dir" rev-parse HEAD 2>/dev/null)" \
        || die "Impossible de lire HEAD dans $repo_dir."
    [[ "$head" == "$GOVERNOR_TAG_COMMIT" ]] \
        || die "HEAD=${head} != ${GOVERNOR_TAG_COMMIT} attendu pour ${GOVERNOR_TAG} : arrêt par sécurité."
}

# Clone ou aligne sur le tag v0.4.15, sans dérive de branche.
governor_checkout_tag() {
    if [[ ! -d "${REPO_DIR}/.git" ]]; then
        mkdir -p "$(dirname "$REPO_DIR")"
        if [[ "${DRY_RUN:-0}" == "1" ]]; then
            log "[DRY-RUN] git clone --branch ${GOVERNOR_TAG} ${GOVERNOR_REPO_URL} ${REPO_DIR}"
            return 0
        fi
        git clone --branch "$GOVERNOR_TAG" "$GOVERNOR_REPO_URL" "$REPO_DIR" \
            || die "Échec du clonage de ${GOVERNOR_TAG}."
    else
        if [[ "${DRY_RUN:-0}" == "1" ]]; then
            log "[DRY-RUN] git -C ${REPO_DIR} fetch --tags origin && git -C ${REPO_DIR} checkout ${GOVERNOR_TAG}"
        else
            git -C "$REPO_DIR" fetch --tags origin || die "Échec du fetch des tags dans $REPO_DIR."
            git -C "$REPO_DIR" checkout "$GOVERNOR_TAG" || die "Échec du checkout de ${GOVERNOR_TAG}."
        fi
    fi
    if [[ -d "${REPO_DIR}/.git" ]]; then
        governor_require_tag_head "$REPO_DIR"
    fi
}

# Écrit la config avec sauvegarde préalable de l'existant.
governor_write_config() {
    local temp="$1" freq="$2" volt="$3" default_cfg="$4" rendered tmp backup
    if [[ "${DRY_RUN:-0}" == "1" && ! -f "$default_cfg" ]]; then
        log "[DRY-RUN] ${default_cfg} absent : courbe non prévisualisable, aucune écriture ni accès réseau."
        return 0
    fi
    rendered="$(governor_render_config "$temp" "$freq" "$volt" "$default_cfg")" || exit 1
    if [[ "${DRY_RUN:-0}" == "1" ]]; then
        log "[DRY-RUN] sauvegarde de ${CONF_FILE} si existant, puis écriture :"
        printf '%s\n' "$rendered"
        return 0
    fi
    mkdir -p "$CONF_DIR" || die "Création impossible de $CONF_DIR."
    if [[ -f "$CONF_FILE" ]]; then
        backup="${CONF_FILE}.bak.$(date +%Y%m%d%H%M%S)"
        cp -a "$CONF_FILE" "$backup" || die "Sauvegarde impossible : $backup"
        log "Sauvegarde de la config existante : $backup"
    fi
    tmp="$(mktemp "${CONF_DIR}/.config.toml.XXXXXX")" || die "Fichier temporaire impossible dans $CONF_DIR."
    printf '%s\n' "$rendered" > "$tmp" || die "Écriture impossible : $tmp"
    mv "$tmp" "$CONF_FILE" || die "Déplacement impossible vers $CONF_FILE."
    log "Fichier écrit : $CONF_FILE"
    cat "$CONF_FILE"
}

check_build_deps() {
    local missing=()
    for cmd in git make cargo pkg-config; do
        command -v "$cmd" &>/dev/null || missing+=("$cmd")
    done
    pkg-config --exists libudev 2>/dev/null || missing+=("libudev (pkg-config)")

    if [[ ${#missing[@]} -gt 0 ]]; then
        err "Dépendances de build manquantes :"
        for m in "${missing[@]}"; do
            echo "  ❌ $m"
        done
        echo
        local distro; distro="$(detect_distro)"
        case "$distro" in
            arch|cachyos)
                echo "Installez avec :"
                echo "  sudo pacman -S git base-devel rust pkgconf"
                echo "  # libudev est fourni par systemd sur Arch/CachyOS, pas de paquet séparé"
                ;;
            bazzite-ostree|fedora-ostree)
                echo "Installez avec :"
                echo "  sudo rpm-ostree install rust cargo systemd-devel"
                warn "Environnement de build actif après reboot (système immutable rpm-ostree)"
                ;;
            fedora)
                echo "Installez avec :"
                echo "  sudo dnf install git make cargo pkgconf systemd-devel"
                ;;
            debian|ubuntu)
                echo "Installez avec :"
                echo "  sudo apt-get update && sudo apt-get install git build-essential cargo pkg-config libudev-dev"
                ;;
            *)
                echo "Distribution non reconnue ($distro). Installez manuellement : git, make, cargo, pkg-config, libudev headers."
                ;;
        esac
        return 1
    fi
    log "Toutes les dépendances de build sont présentes."
    return 0
}

main() {
    title "06 - Overclock GPU (cyan-skillfish-governor ${GOVERNOR_TAG})"
    require_root
    require_bc250

    if [[ -f "${BC250_ROOT}/logs/.cooling_power_confirmed" ]]; then
        :
    else
        warn "Le module 01 (refroidissement/alimentation) n'a pas été confirmé."
        confirm "Continuer quand même ?" || exit 1
    fi

    check_build_deps || exit 1
    # install.sh lance les modules via « bash "$script" » : les variables de
    # config.load_config ne sont pas exportées, il faut les recharger ici.
    load_config

    governor_checkout_tag

    if [[ "${DRY_RUN:-0}" == "1" ]]; then
        log "[DRY-RUN] cargo build --release dans $REPO_DIR"
    else
        log "Compilation du gouverneur (cargo build --release)..."
        cd "$REPO_DIR" || die "Répertoire inaccessible : $REPO_DIR"
        cargo build --release || die "Échec de la compilation cargo. Vérifiez les erreurs ci-dessus."
        log "Compilation réussie. Binaire : $REPO_DIR/target/release/cyan-skillfish-governor-smu"
    fi

    cat <<EOF

⚠️  Le binaire est compilé. Suivez le README du dépôt pour l'installation
    exacte (service systemd, chemins) :
        ${REPO_DIR}/README.md
    Une fois le binaire/service installés par le dépôt lui-même, revenez
    ici pour la configuration.

EOF

    if ! confirm "Le gouverneur est installé (binaire + service systemd présents), continuer la configuration ?"; then
        warn "Configuration reportée. Relancez ce module une fois l'installation du gouverneur terminée."
        exit 0
    fi

    local target_freq="${GPU_FREQ_MHZ:-2000}"
    local target_temp="${GPU_TEMP_TARGET_C:-85}"
    local target_volt="${GPU_VOLT_MV:-}"

    # Validation stricte avant tout contact avec le fichier de config.
    governor_validate_inputs "$target_temp" "$target_freq" "$target_volt"
    log "Génération de ${CONF_FILE} (throttling ${target_temp}°C, ${target_freq} MHz)..."
    governor_write_config "$target_temp" "$target_freq" "$target_volt" "${REPO_DIR}/default-config.toml"

    cat <<EOF

Progression recommandée par Old Lamer :
  1500 MHz (stock) -> 2000 MHz (palier facile, ~10%+ au FurMark)
  -> valider CPU à 3.85 GHz (module 05) -> pousser le GPU plus loin
  UNIQUEMENT si le refroidissement suit (watercooling: jusqu'à ~2.4GHz
  rapporté, ~360W / 30A, d'où l'importance des connecteurs Molex
  additionnels du module 01).

⚠️  IMPORTANT : testez ce fichier de config MANUELLEMENT (démarrage du
    service en avant-plan / à la main) avant de l'activer au boot.
    N'activez PAS le service automatiquement depuis ce script.
EOF

    if confirm "Redémarrer maintenant le service du gouverneur pour appliquer la config testée ?"; then
        if [[ "${DRY_RUN:-0}" == "1" ]]; then
            log "[DRY-RUN] systemctl restart cyan-skillfish-governor-smu"
        else
            systemctl restart cyan-skillfish-governor-smu 2>/dev/null \
                || warn "Le nom exact du service peut différer selon la version du dépôt — vérifiez avec 'systemctl list-units | grep -i cyan'."
        fi
    fi

    warn "Une fois la stabilité confirmée manuellement, activez la persistance vous-même avec :"
    echo "    sudo systemctl enable --now cyan-skillfish-governor-smu"

    log "Le dépôt amont (tag ${GOVERNOR_TAG}, ${GOVERNOR_TAG_COMMIT}) fournit son propre service systemd."
    log "Consultez ${REPO_DIR}/README.md pour la procédure d'installation exacte."
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    main "$@"
fi
