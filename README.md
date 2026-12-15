# Reforma Hub

Marketplace **pay-per-lead** de oficios y reformas. Los clientes publican gratis lo que
necesitan (carpintería, fontanería, pintura…); los profesionales navegan las solicitudes
de su zona y **pagan por desbloquear el contacto** del cliente. Cada solicitud se vende a
un máximo de 5 profesionales, y **el precio de cada contacto lo fija el administrador**
(la categoría solo aporta un precio sugerido).

- **Fase 1:** flujo completo cliente → profesional → pago → contacto desbloqueado.
- **Etapa 1 (hecha, integrada en `develop`):** recarga mensual con saldo, reglas del lead
  (5 plazas, IVA, vista previa), formulario del cliente (catálogo, Madrid, SMS) y alta y
  validación del profesional, con un panel de administración básico (`/admin`).
  Estado y decisiones en [`docs/plan-etapa-1.md`](./docs/plan-etapa-1.md).
- **Pendiente (Fase 5 de la Etapa 1 y posteriores):** notificaciones (SMS, email,
  WhatsApp), factura, ingesta manual de leads y páginas SEO por oficio + ciudad.

Documentos de producto en [`docs/`](./docs).

> Si trabajas con un agente de IA (Claude Code, Codex, Cursor, Copilot), las convenciones e
> invariantes del proyecto están en [`AGENTS.md`](./AGENTS.md), con archivos más específicos
> en `apps/api/` y `apps/web/`.

---

## Arquitectura

| Capa           | Tecnología                                         | Por qué                                                                |
| -------------- | -------------------------------------------------- | ---------------------------------------------------------------------- |
| Frontend       | Next.js 15 (App Router) + TypeScript               | SSR/SSG para el SEO local, i18n ES/EN por segmento de URL              |
| Backend        | FastAPI + arquitectura hexagonal                   | Dominio aislado de framework, ORM y pasarelas                          |
| Base de datos  | PostgreSQL 16 + **PostGIS**                        | Filtrado por radio real en km con índices GIST                         |
| Autenticación  | **Firebase Auth**                                  | El backend verifica ID tokens con `firebase-admin` detrás de un puerto |
| Pagos          | **Stripe Checkout**                                | SCA/3D Secure nativo y multidivisa                                     |
| Almacenamiento | S3/MinIO en local; GCS nativo privado en Cloud Run | Subida directa del navegador con URL firmada                           |

```
apps/
├── api/          FastAPI — domain / application (puertos + casos de uso) / infrastructure
└── web/          Next.js — app / components / hooks / helpers / services / types
infra/            docker-compose (PostGIS, MinIO) + config del emulador de Firebase
docs/             PRD y documento de arquitectura
```

El **dominio** (`apps/api/app/domain/`) no importa nada externo: ni SQLAlchemy, ni FastAPI,
ni Stripe. Los casos de uso hablan solo con puertos (`app/application/ports/`), y el
_composition root_ (`app/infrastructure/api/dependencies.py`) es el único sitio donde se
elige la implementación concreta de cada uno.

---

## Arrancar en local

Requisitos: Docker, Node 22.22.2 + pnpm 10.34.5, Python ≥ 3.12 + [uv](https://docs.astral.sh/uv/).
Se recomienda ejecutar `nvm use` desde la raíz para seleccionar la versión de `.nvmrc`.

```bash
# 1. Infraestructura (PostGIS en :5433, BD de test en :5434, MinIO en :9000)
pnpm infra:up

# 2. Variables de entorno
cp .env.example apps/api/.env          # sección BACKEND
cp .env.example apps/web/.env.local    # sección FRONTEND

# 3. Backend
cd apps/api && uv sync
uv run alembic upgrade head            # crea el esquema (incluye CREATE EXTENSION postgis)
uv run python -m scripts.seed          # 12 oficios + catálogo de códigos postales de España
cd ../.. && pnpm api:dev               # http://localhost:8010  (docs en /docs)

# 4. Emulador de Firebase Auth (en otra terminal, no necesita service account)
npx -y firebase-tools emulators:start --only auth --project reforma-hub-dev --config infra/firebase.json

# 5. Frontend
pnpm web:dev                           # http://localhost:3010
```

> Los puertos son 8010 (API) y 3010 (web) para no chocar con otros proyectos que
> suelen ocupar 8000 y 3000.

### Almacenamiento en Cloud Run

`STORAGE_BACKEND=s3` es el valor predeterminado y conserva MinIO/S3, incluyendo sus
URLs públicas de lectura. Para GCS privado, configurar:

```ini
STORAGE_BACKEND=gcs
GCS_BUCKET=<bucket-existente>
GCS_PRIVATE_BUCKET=<otro-bucket-sin-acceso-publico>
GCS_SIGNED_URL_EXPIRES_SECONDS=900
```

`GCS_PRIVATE_BUCKET` (o `S3_PRIVATE_BUCKET` con S3) guarda los documentos de alta del
profesional (DNI, modelos de Hacienda). Tiene que ser **otro** bucket, sin acceso público:
`Settings` no arranca si coincide con el público. En local, `pnpm infra:up` crea
`reforma-hub-private` en MinIO sin acceso anónimo.

La API usa ADC de la cuenta de servicio de Cloud Run; no configurar
`GOOGLE_APPLICATION_CREDENTIALS` ni proporcionar archivos JSON para GCS. El proyecto
y el email de la cuenta se resuelven mediante ADC. Con GCS no se exigen secretos S3.
`google-cloud-storage` es una dependencia directa instalada por el Dockerfile existente.

El navegador conserva el mismo flujo: pide `/api/v1/leads/photos/presign` y envía
los bytes directamente mediante `PUT`, con el `Content-Type` devuelto por la API.
Solo se persiste `storage_key`, con formato `leads/YYYY/MM/DD/<uuid>/<nombre>`.
`photo_urls` sigue siendo una lista de strings: para GCS contiene URLs V4 `GET`
temporales generadas en cada serialización. Al caducar, hay que volver a consultar
el recurso; no se modifica el frontend ni se añade renovación automática en este slice.
La firma remota y el refresco de ADC se ejecutan fuera del event loop.

Pendientes de configuración manual, fuera de este slice:

- Mantener el bucket privado, sin permisos para `allUsers` ni objetos públicos.
- Conceder a la cuenta de runtime `roles/storage.objectUser` sobre el bucket.
- Habilitar IAM Service Account Credentials API (`iamcredentials.googleapis.com`)
  y conceder `iam.serviceAccounts.signBlob` sobre la cuenta firmante. Si firma como
  ella misma, el permiso debe concederse a esa cuenta sobre sí misma.
  `roles/iam.serviceAccountTokenCreator` incluye ese permiso. El SDK recibe el email
  y el access token de ADC para llamar a IAM `signBlob`; no firma con una clave local.
  Véase [firma V4 con herramientas de Google](https://cloud.google.com/storage/docs/access-control/signing-urls-with-helpers).
- Permitir `storage.googleapis.com` en `apps/web/next.config.ts` en el siguiente slice;
  `next/image` todavía no admite ese origen.
- Configurar CORS del bucket para el origen exacto del frontend. La subida actual
  necesita `PUT` y la cabecera `Content-Type`; no envía `Authorization`, cookies,
  `x-goog-resumable` ni headers personalizados adicionales. El navegador hace un
  preflight `OPTIONS`, que GCS atiende automáticamente: no incluir `OPTIONS` en
  `method`. Ejemplo mínimo para aplicar manualmente, sustituyendo el origen:

```json
[
  {
    "origin": ["https://FRONTEND_DEV"],
    "method": ["PUT"],
    "responseHeader": ["Content-Type"],
    "maxAgeSeconds": 3600
  }
]
```

El preflight envía `Origin`, `Access-Control-Request-Method: PUT` y
`Access-Control-Request-Headers: content-type`. Las descargas del optimizador de
Next.js son servidor a servidor y no necesitan CORS del navegador; si se incorpora
un `fetch` directo para descargar, añadir `GET` a la política. La firma `GET` no
autoriza `HEAD`. Véase [CORS de Cloud Storage](https://cloud.google.com/storage/docs/cross-origin).

### Gestionar administradores

El rol vive en la base de datos (`users.role`). Un admin da o quita el rol a otros desde
el panel (`/admin`, sección **Usuarios**) y el cambio surte efecto en la siguiente
petición del usuario: no hace falta que cierre sesión. Cada cambio queda auditado en
`user_role_events`. Nadie puede cambiar su propio rol ni quitar al último admin.

Para el **primer admin** (o para recuperar el acceso si no queda ninguno) hay una CLI que
escribe directamente en la BD con esas mismas reglas. El usuario tiene que haber iniciado
sesión al menos una vez. Desde `apps/api`:

```bash
uv run python -m scripts.manage_admin grant --email admin@example.com
uv run python -m scripts.manage_admin revoke --email admin@example.com
# Alternativa para cualquiera de las dos acciones:
uv run python -m scripts.manage_admin revoke --uid firebase-uid
```

Solo necesita `DATABASE_URL`: no toca Firebase ni necesita sus credenciales.

El claim `admin` de Firebase (o `reforma_admin`) solo cuenta **al crear la cuenta**: un
usuario que entra por primera vez con ese claim nace admin. Después se ignora, así que
quitar o poner el claim a un usuario existente no cambia nada; hazlo desde el panel.

### Pagos en local

`STRIPE_SECRET_KEY` y `STRIPE_WEBHOOK_SECRET` son obligatorias para completar una compra.
Con claves de test de Stripe:

```bash
stripe listen --all-snapshot --forward-to localhost:8010/api/v1/webhooks/stripe
# copia el whsec_... que imprime (o `stripe listen --print-secret`) a
# STRIPE_WEBHOOK_SECRET en apps/api/.env y reinicia el API: el .env se lee al arrancar
```

Las versiones recientes de la CLI exigen `--events <lista>` o `--all-snapshot`; sin ninguno
no arrancan. Si al volver del checkout la cuenta no se activa, mira la terminal de
`stripe listen`: un `[401]` en cada evento es un `STRIPE_WEBHOOK_SECRET` que no coincide
(por ejemplo, el `whsec_xxx` de `.env.example`) y el pago queda sin aplicar. Corregido el
secreto, `stripe events resend <evt_id>` reenvía los eventos perdidos.

Sin clave configurada, `POST /leads/{id}/purchase` responde `503 PAYMENT_GATEWAY_ERROR` y
**libera la plaza reservada** en el acto, para que un fallo de infraestructura no consuma
una de las plazas del lead.

**Mensualidad.** Comprar solicitudes exige la mensualidad al día; **verlas no**: una cuenta
inactiva ve el listado y el detalle (sin datos de contacto) pero `POST /leads/{id}/purchase`
responde `402 SUBSCRIPTION_REQUIRED`. Además, solo compra quien tiene el alta aprobada. El admin fija su
importe desde el panel (Precios), y eso crea el precio en Stripe; hasta que lo fije nadie se
puede suscribir (`409 SUBSCRIPTION_NOT_AVAILABLE`) y, por tanto, nadie compra. El webhook debe escuchar,
además de los eventos de checkout, `invoice.paid`, `invoice.payment_failed` y
`customer.subscription.created|updated|deleted` y, para las devoluciones de un cobro por el
banco, `charge.dispute.created|funds_withdrawn|funds_reinstated|closed`. Activa el Customer Portal en el panel de
Stripe para `POST /me/subscription/portal`. En local:

```bash
stripe listen --forward-to localhost:8010/api/v1/webhooks/stripe \
  --events checkout.session.completed,checkout.session.expired,invoice.paid,invoice.payment_failed,customer.subscription.created,customer.subscription.updated,customer.subscription.deleted,payment_intent.payment_failed,charge.refunded,charge.dispute.created,charge.dispute.funds_withdrawn,charge.dispute.funds_reinstated,charge.dispute.closed
```

`invoice.paid` activa la cuenta y abona el importe como saldo; el saldo se gasta en
contactos y, si no alcanza, el resto se cobra con Checkout. Si el banco devuelve una
recarga (adeudo SEPA devuelto o disputa), se retira el saldo y lo ya gastado queda como deuda:
no se compra hasta que la siguiente recarga la salde.

**Facturas de la mensualidad.** Las emite Stripe en cada cobro. Para que sean factura
completa, el cliente de Stripe lleva la razón social, el NIF (tipo `es_cif`, que acepta NIF,
NIE y CIF) y el domicilio del perfil; se actualizan al guardar el perfil y al iniciar la
mensualidad. Desglosan el IVA (21 % incluido, `VAT_RATE_PERCENT`): la app busca en Stripe
su tipo impositivo y lo crea la primera vez, sin configuración; solo afecta a las
suscripciones nuevas. Al llegar `invoice.paid` se guarda en `invoices` su
número, importes, IVA y los enlaces a la factura y al PDF. Que estas facturas basten
legalmente (Verifactu) está pendiente de la gestoría: `docs/preguntas-cliente.md`, pregunta 2.

---

### Feature flags

Interruptores por entorno para mostrar u ocultar partes del frontend. **No tienen
interfaz**: se crean y se cambian directamente en la tabla `feature_flags`.

| Columna       | Qué es                                                                                           |
| ------------- | ------------------------------------------------------------------------------------------------ |
| `name`        | Clave que usa el frontend: minúsculas, dígitos, `-`, `_` y `.` (`new-checkout`, `admin.reports`) |
| `version`     | Versión de la app en que se introdujo; sirve para saber cuándo retirarla                         |
| `description` | Opcional, para quien edita la tabla (no sale en el API)                                          |
| `environment` | `dev` o `prod`                                                                                   |
| `enabled`     | Si está activa                                                                                   |

El despliegue con `ENVIRONMENT=production` lee las de `prod`; cualquier otro (local, dev,
staging), las de `dev`. Una flag que no existe cuenta como **apagada**, así que lo nuevo
nace oculto. `id`, `created_at` y `updated_at` los pone Postgres (un trigger mantiene
`updated_at` al cambiarla).

```sql
-- Crear (nace apagada) en los dos entornos
INSERT INTO feature_flags (name, version, description, environment)
VALUES ('new-checkout', '1.4.0', 'Checkout en una sola página', 'dev'),
       ('new-checkout', '1.4.0', 'Checkout en una sola página', 'prod');

-- Encender solo en dev
UPDATE feature_flags SET enabled = true WHERE name = 'new-checkout' AND environment = 'dev';
```

La web las pide desde el navegador en cada carga de página, así que el cambio se ve al
recargar. No se leen en el servidor a propósito: el layout está en todas las páginas y su
caché marcaría cada cuánto se regeneran todas. A cambio, lo que va detrás de una flag
aparece después de cargar (no lo indexa Google). Si el API no responde, todas cuentan como
apagadas. En el frontend:

```tsx
const showReports = useFeatureFlag("admin.reports"); // hooks/useFeatureFlag

<Feature name="new-checkout" fallback={<OldCheckout />}>
  {" "}
  {/* components/features/Feature */}
  <NewCheckout />
</Feature>;
```

Una flag **oculta**, no protege: lo que esté detrás debe seguir comprobado en el backend.

## Comandos

```bash
pnpm test          # backend (pytest) + frontend (vitest)
pnpm lint          # ruff + mypy strict + eslint + tsc
pnpm infra:reset   # recrea la BD desde cero (borra los datos)

cd apps/api
uv run pytest -m "not integration"          # solo unitarios, sin Docker
uv run alembic revision --autogenerate -m "..."
uv run alembic check                        # ¿el esquema y los modelos divergen?
uv run python -m app.jobs.release_reservations  # libera reservas caducadas (cron)
uv run python -m app.jobs.send_notifications    # entrega la cola de correos (cron)
uv run python -m app.jobs.send_client_notices   # aviso al cliente a las 24 h (cron, cada hora)
```

Los tests de integración y de API usan la base `db-test` (`:5434`, datos en tmpfs). Si no
está levantada se **omiten** con un mensaje indicando el comando para arrancarla.

---

## Decisiones que conviene conocer antes de tocar el código

**La reserva de plaza precede al pago.** `POST /leads/{id}/purchase` bloquea la fila del
lead (`SELECT … FOR UPDATE`), cuenta las plazas vivas y crea la compra en estado
`reserved` con un TTL de 30 min _antes_ de pedir la sesión de checkout. Si el cap se
validara solo al confirmar el pago, N profesionales podrían pagar a la vez por un lead de
5 plazas y habría que reembolsar a los que sobran. El TTL evita que un checkout abandonado
bloquee el lead para siempre; lo limpian el evento `checkout.session.expired` y el job
`release_reservations`.

**Programar la liberación de reservas.** Stripe emite `checkout.session.expired`, pero
puede tardar o no llegar, así que la liberación periódica es la red de seguridad. Este
repo **no** la programa: lo hará un servicio externo que consume el endpoint (ticket de
seguimiento de #62). Contrato que debe cumplir ese servicio, **cada 10 minutos**:

- `POST /api/v1/internal/jobs/release-reservations` con la cabecera `X-Cron-Token`.
- El API necesita `CRON_TOKEN` (`openssl rand -hex 32`; mínimo 32 caracteres, los espacios
  y saltos de línea de los extremos se recortan). Vacío = endpoint apagado.
- Respuestas: `200 {"released": N}`; `401` si el token falta o no coincide (queda un
  `cron_token_rechazado` en el log, sin el valor); `404` si `CRON_TOKEN` no está configurado.
- Cada llamada libera hasta 100 reservas; si hay más, la siguiente ejecución sigue.

Alternativa sin HTTP (cron del servidor o Cloud Run Job), mismo caso de uso:
`cd apps/api && uv run python -m app.jobs.release_reservations`.

**Resumen diario a los profesionales.** Lo recibe solo quien puede comprar: aviso activado
(viene desactivado y se activa con la casilla de "Mi perfil"), alta aprobada, saldo
disponible y sin deuda; la recarga al día no se exige. Es un correo con las solicitudes
de sus oficios y su zona publicadas entre las **12:00 de ayer (incluida) y las 12:00 de hoy
(excluida), hora de Madrid**. La ventana solo depende del día del envío: si el cron arranca
tarde, no cambia lo que entra. Se programa **a las 12:00 en la zona `Europe/Madrid`** (no en
UTC, o con el cambio de hora saldría a las 11:00 o a las 13:00), por ejemplo con Cloud
Scheduler:

- `POST /api/v1/internal/jobs/send-daily-digest` con `X-Cron-Token`; responde
  `200 {"queued": N, "skipped": N, "failed": N}`. O sin HTTP:
  `cd apps/api && uv run python -m app.jobs.send_daily_digest`.
- No envía: deja cada resumen en la cola de correos con la clave `profesional:día`, y lo
  entrega el job de `send-notifications` (abajo). Repetir el envío, o lanzarlo dos veces a la
  vez, no encola un segundo resumen ese día.

Cada correo lleva el enlace de baja (`/{locale}/baja-resumen?token=…`, sin sesión) y la
cabecera `List-Unsubscribe` de baja en un clic (`POST /api/v1/notifications/daily-digest/unsubscribe`).
En staging y producción hacen falta `UNSUBSCRIBE_TOKEN_SECRET` y `PUBLIC_API_URL` (https); sin
ellas el API no arranca.

**Correo al cliente con los profesionales que compraron.** Sale una sola vez por solicitud
(clave única `lead_completed` + id del lead en la cola de correos), por el primero de dos
caminos:

- Al pagarse la última plaza (webhook o saldo), en la misma transacción que el pago (#82).
- A las 24 h de publicarse, con los que haya, si hay al menos una compra pagada (#83). Una
  compra posterior a ese correo no genera otro. Se programa **cada hora**:
  `POST /api/v1/internal/jobs/send-client-notices` con `X-Cron-Token`; responde
  `200 {"queued": N, "skipped": N, "failed": N}`. O sin HTTP:
  `cd apps/api && uv run python -m app.jobs.send_client_notices`. Mira 7 días atrás: cubre
  una caída del planificador sin escribir, al desplegar, a clientes de solicitudes antiguas.

Las compras reembolsadas ocupan plaza pero no salen en el correo, y una solicitud sin email
(anterior a #77) no recibe nada. Lo entrega el job de `send-notifications` (abajo).

**Programar la entrega de correos.** Los avisos (resumen diario, correo al cliente…) no se
envían en la petición que los provoca: se guardan en la tabla `outbound_emails` dentro de
la misma transacción y un job los entrega. Un fallo del proveedor no rompe la publicación
ni el pago, y la clave única `(kind, business_key)` impide que el mismo aviso salga dos
veces. Igual que la liberación de reservas, lo programa un servicio externo, **cada 5
minutos**:

- `POST /api/v1/internal/jobs/send-notifications` con la cabecera `X-Cron-Token` (mismo
  `CRON_TOKEN` y mismas respuestas `401`/`404`).
- `200 {"sent": N, "retrying": N, "failed": N}`: solo contadores, ni ids ni direcciones.
- Cada llamada procesa hasta 50 correos. Un fallo se reintenta a los 5, 10, 20 y 40 min;
  al quinto intento fallido el correo queda como `failed` y no se vuelve a intentar.
- Cada correo se bloquea con `FOR UPDATE SKIP LOCKED` mientras se envía: dos ejecuciones
  a la vez no mandan el mismo. Con `EMAIL_BACKEND=disabled` la cola espera sin enviar.

Alternativa sin HTTP: `cd apps/api && uv run python -m app.jobs.send_notifications`.

Una reserva propia vencida también se cierra al reintentar la compra del mismo lead. Si
esa compra falla después (cupo lleno, cuenta inactiva, deuda), el cierre se revierte con
la transacción y lo hace la siguiente ejecución del job.

**El contacto se desbloquea solo con el webhook.** Volver de la pasarela al frontend no
desbloquea nada: la confirmación tiene que venir firmada por Stripe. `processed_payment_events`
hace de cerrojo de idempotencia (clave primaria + `ON CONFLICT DO NOTHING`), así que
reenviar un evento no incrementa el contador dos veces.

**La PII del cliente vive en un tipo aparte.** `Lead.public_view()` devuelve un
`LeadPublicView` que _no tiene campos_ para el nombre completo, el teléfono ni el email, y
los schemas del explorador solo aceptan ese tipo. Antes de pagar se ven el nombre de pila y
el CP, solo si el consentimiento del cliente lo cubre. Filtrar datos de contacto por descuido requeriría
cambiar el tipo, no solo olvidar un `del`.

**Solo la Comunidad de Madrid, con el móvil verificado.** En la Etapa 1 solo se publican
solicitudes con CP 28xxx (`COVERED_POSTAL_PREFIXES`). El catálogo de CP de Madrid está
completo (323 códigos) y lo genera `scripts/import_postal_codes.py` a partir de
[GeoNames](https://www.geonames.org) (CC BY 4.0: hay que citarlo en la web). Antes de
publicar, el cliente confirma su móvil con un SMS (`PhoneVerificationPort`). El proveedor es
Twilio Verify (`PHONE_VERIFICATION_BACKEND=twilio` y las tres `TWILIO_*`); `disabled`
publica sin código y, en local, `console` escribe el código en el log del API.

**El catálogo tiene dos niveles** —categoría → servicios— y lo gestiona el admin desde el
panel (`/admin/catalogo`): crear, renombrar, reordenar, cambiar el precio sugerido y
desactivar. El slug sale del nombre al crear y no cambia al renombrar (lo usan las URL).
Lo que usa algún lead o profesional solo se desactiva; borrar solo vale para lo que nada
usa. `categories.csv` y `services.csv` son la carga inicial: `pnpm api:seed` crea lo que
falta y no pisa lo que el admin cambió.

**Las tarjetas de la landing son los servicios destacados.** El admin marca un servicio como
destacado en el catálogo, sube su foto (obligatoria; va al bucket público) y, si quiere, le
pone un nombre corto para la tarjeta ("Baños" en vez de "Reformas de baños"). La landing enlaza
la foto por una URL estable del API (`/catalog/services/{id}/image`) que redirige a una URL
vigente del bucket: con GCS las firmadas caducan en minutos y la página se cachea. La landing
y el formulario son estáticos: se regeneran cuando el admin guarda un cambio del catálogo o de
la mensualidad (ruta `/api/revalidate` de Next, solo admin) y, como respaldo, una vez al día.
En un entorno nuevo, `pnpm api:seed` marca los destacados de `featured_services.csv` y sube
sus fotos (`data/featured/`), solo si todavía no hay ninguno.

**El consentimiento RGPD es un registro auditable.** `lead_consents` guarda versión de
política, IP y user-agent tomados del servidor (nunca del cuerpo de la petición), y el
dominio rechaza construir un lead orgánico sin él.

**El precio es una decisión por contacto, no una propiedad del oficio.** Cada categoría
tiene un precio _sugerido_ (`categories.suggested_lead_price_cents`), y el admin puede
fijar otro para un lead concreto (`leads.price_override_cents`) desde
`PUT /api/v1/admin/leads/{id}/price`. Quién gana lo resuelve un solo método del dominio,
`Lead.sale_price(suggested=...)`, y el importe se congela dentro del bloqueo de fila de la
reserva: cambiar el precio después no altera compras ya creadas ni la sesión de checkout
que se emitió. Subir el precio sugerido de un oficio tampoco toca los leads que ya tienen
precio propio. El admin lo hace desde el panel (`/admin`) o con
`PUT /api/v1/admin/leads/{id}/price`.

**Compra solo un profesional con el alta aprobada.** Tras registrarse, el profesional
aporta tipo de alta, datos fiscales y documentos y la envía a revisión; hasta que el admin
la aprueba ve solicitudes pero no compra. Si la rechaza, se reembolsa el primer cobro de la
recarga y se cancela la suscripción, llamando a la pasarela antes de guardar para que un
fallo se pueda reintentar sin reembolsar dos veces. Cada decisión queda en
`professional_verification_events`.

**Una compra reembolsada sigue ocupando plaza.** El dato personal ya se cedió al
profesional, así que la plaza no se reutiliza; para retirar un lead problemático se
deshabilita el lead completo.

**El reloj es un puerto.** `created_at` y los TTL los decide `ClockPort`, no el
`server_default` de Postgres, para que los tests de caducidad sean deterministas.

---

## Estado de la verificación

Comprobado end-to-end en local contra Postgres+PostGIS real, el emulador de Firebase Auth
y el adaptador real de Stripe (webhook firmado con HMAC): publicación con consentimiento
auditado, explorador filtrando por radio sin filtrar PII, confirmación por webhook,
idempotencia ante reenvíos, agotamiento del lead a las 5 compras, `409 LEAD_CAP_REACHED`
al sexto profesional y el lead agotado visible como cerrado.

**Lo único no ejercitado contra el servicio real es la sesión de Stripe Checkout**, que
requiere una clave de test de Stripe. El camino está cubierto por los tests con pasarela
falsa y por los tests del adaptador real de webhooks.
