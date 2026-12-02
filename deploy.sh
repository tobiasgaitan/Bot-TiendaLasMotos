#!/bin/bash
# [BOT-INFRA-DEPLOY-ALIGN-148] Default = entorno de validación (beta):
# el webhook de Meta y .github/workflows/deploy-beta.yml apuntan a beta.
# Producción exige override EXPLÍCITO: DEPLOY_SERVICE=bot-tiendalasmotos ./deploy.sh
SERVICE="${DEPLOY_SERVICE:-bot-tiendalasmotos-beta}"
echo "🎯 Target service: $SERVICE"

# [BOT-INFRA-SERVICE-REGISTRY-149] Guardrail offline: el destino debe ser un
# bot canónico de infra/services.yaml. Esto bloquea el incidente 2026-12-01
# 04:17 UTC (deploy de imágenes bot a ssr*, que son el frontend Next.js).
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if ! BOT_NAMES="$(python3 "$SCRIPT_DIR/scripts/service_registry.py" bot-names 2>/dev/null)"; then
  echo "🚫 [DEPLOY-GUARD] No se pudo leer $SCRIPT_DIR/infra/services.yaml. Abortando." >&2
  exit 2
fi

TARGET_OK=0
while IFS= read -r name; do
  if [[ "$name" == "$SERVICE" ]]; then
    TARGET_OK=1
  fi
done <<< "$BOT_NAMES"

if [[ "$TARGET_OK" -ne 1 ]]; then
  echo "🚫 [DEPLOY-GUARD] El servicio $SERVICE no es un destino bot válido. Consulta infra/services.yaml." >&2
  exit 2
fi

# [BOT-BUILD-FINANCIAL-PARITY-154V2] Offline parity gate before any cloud call.
# The gate is deterministic and needs neither Firestore nor network. Override
# only for an emergency rollback: PARITY_SKIP=1 ./deploy.sh
if [[ "${PARITY_SKIP:-0}" != "1" ]]; then
  echo "🧮 [PARITY-GUARD] Verificando paridad financiera 154V2..."
  run_parity_gate() {
    if [[ -x "$SCRIPT_DIR/.venv/bin/python" ]]; then
      "$SCRIPT_DIR/.venv/bin/python" "$SCRIPT_DIR/infra/parity/parity_gate_154v2.py" --fail-on-divergence
    else
      uv run python "$SCRIPT_DIR/infra/parity/parity_gate_154v2.py" --fail-on-divergence
    fi
  }
  if ! run_parity_gate; then
    echo "🚫 [PARITY-GUARD] Divergencia financiera bot↔web. Deploy abortado." >&2
    echo "   Refresca los artefactos con: uv run python infra/parity/refresh_154v2.py" >&2
    echo "   Override de emergencia: PARITY_SKIP=1 ./deploy.sh" >&2
    exit 2
  fi
else
  echo "⚠️  [PARITY-GUARD] Gate omitido por PARITY_SKIP=1 (solo rollback de emergencia)."
fi

echo "🔑 Activating Service Account..."
gcloud auth activate-service-account --key-file=deploy-key.json
gcloud config set project tiendalasmotos

# [BOT-INFRA-SERVICE-REGISTRY-149] Guardrail runtime: verifica el label real
# del servicio (no solo el YAML). Los ssr* tienen goog-managed-by=cloudfunctions.
if ! MANAGED_BY="$(gcloud run services describe "$SERVICE" \
      --region us-central1 \
      --project tiendalasmotos \
      --format='value(metadata.labels.goog-managed-by)' 2>/dev/null)"; then
  echo "🚫 [DEPLOY-GUARD] No se pudo verificar $SERVICE en Cloud Run. Abortando." >&2
  exit 2
fi

if [[ "$MANAGED_BY" == "cloudfunctions" ]]; then
  echo "🚫 [DEPLOY-GUARD] El servicio $SERVICE no es un destino bot válido. Consulta infra/services.yaml." >&2
  exit 2
fi

echo "🚀 Deploying to Cloud Run..."
uvx google-agents-cli run deploy "$SERVICE" --source . --region us-central1 --min-instances=1 --allow-unauthenticated

# [BOT-PLAN-CICD-IAM-205] El bloque de grant IAM fue ERRADICADO: apuntaba a la SA
# compute default mientras prod corre con SA personalizada, y era redundante — ambas
# runtime SAs ya heredan roles/secretmanager.secretAccessor a NIVEL PROYECTO.
# IAM es estado de infraestructura: se provisiona out-of-band, no en cada deploy.
# Runbook (ÚNICAMENTE si se recrea el secreto o se adopta una runtime SA nueva):
#   gcloud secrets add-iam-policy-binding WHATSAPP_TOKEN --project tiendalasmotos \
#     --member="serviceAccount:<RUNTIME_SA>" --role="roles/secretmanager.secretAccessor"
# Runtime SAs vigentes: prod = bot-admin@tiendalasmotos.iam.gserviceaccount.com ·
# beta = <PROJECT_NUMBER>-compute@developer.gserviceaccount.com
# Deploy SA (github-actions-deploy@): secretAccessor a nivel RECURSO (bootstrap 205 aplicado).
# [BOT-PLAN-CICD-SECRET-LIST-206] Resolución manual ERRADICADA ('versions list' exige
# secretmanager.viewer — privilegio de metadata innecesario). Alias 'latest': Cloud Run
# resuelve la versión en la creación de la revisión (inmutable → rollback determinista
# preservado; estado vivo ya probado: secretRef → WHATSAPP_TOKEN:latest).
echo "🔐 Binding WHATSAPP_TOKEN desde Secret Manager (alias latest)..."

# Pre-flight pasivo: valida payload ENABLED accesible SIN lectura de metadata
# (usa versions.access, ya concedido; redirige el payload a /dev/null por higiene).
if ! gcloud secrets versions access latest --secret=WHATSAPP_TOKEN --project=tiendalasmotos > /dev/null; then
  echo "❌ FORENSIC: secreto WHATSAPP_TOKEN sin payload ENABLED accesible en tiendalasmotos."
  echo "   Bootstrap: printf '%s' '<system-user-token>' | gcloud secrets versions add WHATSAPP_TOKEN --data-file=- --project=tiendalasmotos"
  exit 1
fi
echo "🔑 Binding WHATSAPP_TOKEN=WHATSAPP_TOKEN:latest"
gcloud run services update "$SERVICE" \
  --region us-central1 \
  --project tiendalasmotos \
  --update-secrets="WHATSAPP_TOKEN=WHATSAPP_TOKEN:latest" \
  --update-env-vars="GEMINI_COLD_CALL_TIMEOUT_S=30" || {
  echo "❌ FORENSIC: fallo --update-secrets en $SERVICE (revisar IAM de la SA de runtime y existencia del servicio)"; exit 1; }
echo "✅ Deploy completado ($SERVICE): WHATSAPP_TOKEN respaldado por Secret Manager, GEMINI_COLD_CALL_TIMEOUT_S=30."
