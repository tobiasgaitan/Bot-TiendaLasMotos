# Deployment Guide — Topología 2+2 y protocolo de deploy

> **SSOT:** [`infra/services.yaml`](infra/services.yaml).
> Si este documento y el YAML discrepan, **gana el YAML**.
>
> Ticket: `BOT-INFRA-SERVICE-REGISTRY-149`. La guía anterior (CRM Memory
> Integration, commit `020c102`) quedó obsoleta y está disponible en el
> historial de git.

---

## 1. Topología certificada 2+2

No son 4 servicios del mismo producto: son **dos productos con dos entornos cada uno**.

| Producto | Entorno | Recurso | Nombre | URL / dominio | Owner | Deploy |
|---|---|---|---|---|---|---|
| Bot WhatsApp | prod | Cloud Run | `bot-tiendalasmotos` | `https://bot-tiendalasmotos-mbdlq5hwgq-uc.a.run.app` | bot | `DEPLOY_SERVICE=bot-tiendalasmotos ./deploy.sh` |
| Bot WhatsApp | beta | Cloud Run | `bot-tiendalasmotos-beta` | `https://bot-tiendalasmotos-beta-mbdlq5hwgq-uc.a.run.app` | bot | `./deploy.sh` (default) |
| Web Next.js | prod | Function gen2 | `ssrtiendalasmotos` | `https://tiendalasmotos.com` | web | repo web / Firebase Frameworks |
| Web Next.js | beta | Function gen2 | `ssrtiendalasmotosbeta` | `https://tiendalasmotos-beta.web.app` | web | repo web / Firebase Frameworks |

### Regla de oro

- `deploy.sh` es **solo para el bot**. Nunca para `ssr*`.
- `ssrtiendalasmotos` y `ssrtiendalasmotosbeta` son el **frontend Next.js de producción**, no Cloud Functions legacy. Tienen ~61k y ~10.6k ejecuciones/30d y sirven `tiendalasmotos.com`.
- El bot se despliega desde este repo. La web se despliega desde el repo web con Firebase. No se cruzan.

---

## 2. Guardrails de `deploy.sh`

`deploy.sh` resuelve el destino así:

```bash
SERVICE="${DEPLOY_SERVICE:-bot-tiendalasmotos-beta}"
```

Antes de autenticar y desplegar aplica **dos guardrails**:

1. **Offline — SSOT:** el target debe estar en
   `products.bot.environments.*.name` de `infra/services.yaml`.
   Lo valida `scripts/service_registry.py` (sin dependencias externas).
2. **Runtime — label real:** consulta el servicio en Cloud Run y aborta si
   `metadata.labels.goog-managed-by == cloudfunctions`:

   ```bash
   gcloud run services describe "$SERVICE" \
     --region us-central1 \
     --project tiendalasmotos \
     --format='value(metadata.labels.goog-managed-by)'
   ```

Si cualquiera falla, el script termina con código 2 y este mensaje:

```text
🚫 [DEPLOY-GUARD] El servicio <X> no es un destino bot válido. Consulta infra/services.yaml.
```

**No se debe saltar el guardrail.** Si aparece:

- Verifica que el nombre esté en `infra/services.yaml`.
- Verifica el label real del servicio (`goog-managed-by`).
- Si es un servicio web (`ssr*`), usa el pipeline del repo web; no lo fuerces desde aquí.

Este guardrail existe por el incidente del **2026-12-01 04:17 UTC**, cuando se intentó desplegar `bot-tiendalasmotos/{prod,beta}:latest` sobre `ssr*` y ambos quedaron `Ready=False / RevisionFailed`. El sitio no cayó solo porque el tráfico estaba pinned a la última revisión sana.

---

## 3. Protocolo de deploy del bot

### 3.1 Beta (default)

```bash
./deploy.sh
```

Salida esperada:

```text
🎯 Target service: bot-tiendalasmotos-beta
🔑 Activating Service Account...
🚀 Deploying to Cloud Run...
✅ Deploy completado (bot-tiendalasmotos-beta)...
```

### 3.2 Producción (override explícito)

```bash
DEPLOY_SERVICE=bot-tiendalasmotos ./deploy.sh
```

Producción **nunca** es el default. El override debe ser deliberado.

### 3.3 Preflight manual (opcional, recomendado)

```bash
python3 scripts/service_registry.py bot-names
python3 scripts/service_registry.py is-bot "$DEPLOY_SERVICE"
gcloud run services describe "${DEPLOY_SERVICE:-bot-tiendalasmotos-beta}" \
  --region us-central1 --project tiendalasmotos \
  --format='value(metadata.labels.goog-managed-by)'
```

### 3.4 Post-deploy

```bash
gcloud run services describe "${DEPLOY_SERVICE:-bot-tiendalasmotos-beta}" \
  --region us-central1 --project tiendalasmotos \
  --format='value(status.conditions[0].status,status.latestReadyRevisionName)'
```

Luego:

- Revisar logs de arranque (`Memory Service`, errores de import, timeouts).
- Enviar un mensaje de humo por WhatsApp al número de beta.
- Confirmar que la revisión nueva está al 100% del tráfico.

---

## 4. Protocolo de deploy web

La web **no se despliega desde este repo**.

1. Ir al repo web (Firebase Frameworks / Next.js).
2. Ejecutar el pipeline de Firebase Hosting/Frameworks para el site:
   - prod: `tiendalasmotos`
   - beta: `tiendalasmotos-beta`
3. Verificar:
   ```bash
   curl -sI https://tiendalasmotos.com | head -5   # 200 + x-powered-by: Next.js
   curl -sI https://tiendalasmotos-beta.web.app | head -5
   ```
4. Verificar que la función gen2 quedó `Ready=True`:
   ```bash
   gcloud run services describe ssrtiendalasmotos \
     --region us-central1 --project tiendalasmotos \
     --format='value(status.conditions[0].status,status.latestReadyRevisionName)'
   ```

Rollback: release anterior de Firebase Hosting (segundos). No redeploy de código si el release anterior sigue sano.

---

## 5. Rollback <2 minutos

| Capa | Mecanismo | Tiempo | Precondición |
|---|---|---|---|
| Bot prod/beta | `gcloud run services update-traffic <svc> --to-revisions=<anterior>=100` | Segundos | Revisión anterior viva |
| Web prod/beta | Rollback de release de Firebase Hosting | Segundos | Release anterior conservado |
| Cloud Run borrado | `gcloud run services replace <yaml>` con el digest de imagen | ~1 min | YAML + imagen retenidos |
| Función legacy borrada | Re-deploy desde fuente/configuración archivada | **>2 min** (build) | Fuente y config archivadas |

Por eso el retiro de funciones usa **disable-first**: se quitan del deploy
config, se observan 14 días y solo después se borran. Durante la ventana, el
rollback es re-habilitar (segundos). Sin drill de rollback en beta, no hay
autorización de retiro.

---

## 6. Retiro de servicios — gate de evidencia

**Prohibido retirar sin evidencia de cero dependencias.**

Checklist mínimo:

- [ ] 30 días consecutivos con 0 requests/ejecuciones (Cloud Monitoring).
- [ ] Sin mutaciones de deploy en 30 días (Cloud Audit Logs).
- [ ] Fuera del deploy config del repo que lo posee (ej. `firebase.json`).
- [ ] Sin DNS, domain mapping ni backend de Firebase Hosting.
- [ ] Sin Scheduler, Pub/Sub, Eventarc, load balancer ni API Gateway.
- [ ] Sin referencias en repos (grep) ni en documentación.
- [ ] Owner firma el retiro.
- [ ] Snapshot: `gcloud run services describe <svc> --format=export` + digest de imagen.
- [ ] 14 días en modo disable/observación antes del borrado.

### Estado actual

| Candidato | Veredicto |
|---|---|
| `ssrtiendalasmotos` | **NO RETIRAR** — web prod Next.js, ~61k exec/30d, DNS `tiendalasmotos.com` |
| `ssrtiendalasmotosbeta` | **NO RETIRAR** — web beta, ~10.6k exec/30d |
| `hosting`, `hosting_lasmotos`, `hosting_ssr` | Candidatos legacy nodejs8 (0 exec/30d); quitar primero del repo web |
| `tiendalasmotos-bot-beta` | Candidato (unhealthy, sin URL, 0 req/30d); falta owner |
| `tiendalasmotos-web` | Candidato (0 req/30d, min=0); falta owner |

---

## 7. Verificación de esta fase (149)

```bash
pytest tests/test_infra_service_registry_149.py -q
bash -n deploy.sh
yq eval . infra/services.yaml
```

`yq` se instala con `brew install yq`. Alternativa sin yq:

```bash
python3 scripts/service_registry.py bot-names
```

Resultado esperado:

```text
bot-tiendalasmotos
bot-tiendalasmotos-beta
```

---

## 8. Incidente 2026-12-01 04:17 UTC (contexto del guardrail)

- **Qué pasó:** `ReplaceService` manual sobre `ssrtiendalasmotos` y
  `ssrtiendalasmotosbeta` con imágenes
  `bot-tiendalasmotos/{prod,beta}:latest` inexistentes.
- **Impacto:** ambos servicios quedaron `Ready=False / RevisionFailed`; el
  sitio siguió arriba porque el 100% del tráfico estaba pinned a la última
  revisión sana (`00565-yof` / `00824-cag`).
- **Causa raíz:** destino ambiguo + credenciales humanas con permiso de
  `run.services.replace` sobre servicios gestionados por Cloud Functions.
- **Fix estructural:** SSOT `infra/services.yaml` + guardrails offline/runtime
  de `deploy.sh` + este protocolo.
- **Pendiente:** restaurar `Ready=True` en ambos `ssr*` con el pipeline oficial
  de Firebase; alerta de audit log para `ReplaceService` humano sobre `ssr*`.

---

## 9. Historial

- La guía anterior (CRM Memory Integration, commit `020c102`) describía un
  flujo prod-only y quedó reemplazada por este documento. Su contenido sigue
  disponible en el historial de git.
