# LEYRA-001 — Propuesta de estabilización técnica

**Propietario:** FRANCISCO JAVIER NUÑES REYES  
**Proyecto:** LEYRA IA OMEGA  
**Repositorio auditado:** `reyesxavier083-blip/LMArenaBridge`  
**Rama de trabajo:** `leyra-001-gateway-stabilization-20261211`  
**PR:** #13 (borrador)  
**Fecha de revisión:** 2026-12-11  
**Estado del documento:** propuesta técnica; no autoriza despliegues, cambios de cuentas, gastos, fusiones ni modificaciones de licenciamiento.

## 1. Resumen ejecutivo

Se corrigieron dos defectos concretos del Gateway LEYRA en una rama nueva basada en el `main` actual:

1. Normalización de la URL upstream para evitar barras duplicadas cuando la URL base termina en `/`.
2. Prueba de registro de rutas FastAPI mediante el esquema OpenAPI público, sin asumir que todos los elementos internos de `app.routes` exponen `.path`.

La rama superó las ejecuciones de CI consultadas: pruebas específicas del Gateway; compilación y smoke tests para Python 3.10, 3.11 y 3.12; validación de estructura, sintaxis, dependencias, formato, tipado, complejidad, documentación y escaneo de seguridad Bandit/Semgrep. Esto valida los checks ejecutados, no constituye una auditoría de penetración ni una certificación de producción.

El despliegue de Render continúa desactualizado respecto de `main`, y la inspección previa del workspace no encontró instancias provisionadas de PostgreSQL ni Key Value/Redis. No se modificó Render.

## 2. Alcance, límites y decisiones preservadas

Se conservan los siete módulos oficiales de LEYRA IA OMEGA:

1. Security & Privacy.
2. Compliance Engine.
3. Content Authenticity.
4. Retention Manager.
5. EFS Adapter.
6. AI Gateway.
7. Audit & Monitoring.

Se mantienen las tecnologías aprobadas: PostgreSQL 16 + pgvector, FastAPI, Redis + asyncio, OpenAI como proveedor principal, Ollama como alternativa local, nomic-embed-text, SearXNG/Tavily y RAG con fragmentación documental de 1200 caracteres.

**Fuera de alcance en esta fase:** protección/separación del núcleo propietario, cambios de titularidad o licencia, cambio de visibilidad del repositorio, fusión de PR, despliegue de producción, modificación de cuentas externas, provisionamiento de recursos con coste y rotación de credenciales.

## 3. Evidencia de la corrección y CI

### Cambios de código

- `src/leyra_gateway.py`: `upstream_url()` aplica `rstrip('/')` a la base y `lstrip('/')` al path.
- `tests/test_leyra_gateway.py`: la prueba de rutas consulta `app.openapi()["paths"]`.

### Validaciones observadas

- LEYRA Gateway Tests: éxito.
- Build and Test: éxito en Python 3.10, 3.11 y 3.12.
- Compatibility Check: éxito.
- Test Structure Validation: éxito.
- Dependency Validation: éxito.
- Python Syntax Validation: éxito.
- Code Quality Checks: éxito.
- Lint and Type Check (Ruff, Black, isort, mypy, pyright): éxito.
- Code Formatting: éxito.
- Security Scan (Bandit, comprobación de secretos y Semgrep): éxito.
- Documentación, métricas, complejidad y detección de código muerto: éxito.

**Limitación del pipeline:** el paso general de recolección de pruebas del repositorio utiliza `continue-on-error: true`; por tanto, un CI verde no demuestra que toda la suite de integración del repositorio se ejecute y apruebe. Debe separarse la recolección de tests obligatorios y opcionales y eliminar tolerancias para las pruebas críticas.

## 4. Hallazgos de seguridad y operación

### Críticos antes de exposición pública

**S1 — Modo stdlib no apto para producción.**  
La documentación del proyecto indica que `src.leyra_stdlib_server` usa `http.server`/ `ThreadingHTTPServer` y está destinado a pruebas y uso local. No debe exponerse directamente a Internet. La producción debe usar FastAPI/Uvicorn o un servidor ASGI de producción, detrás de HTTPS y controles de acceso.

**S2 — Superficie de red del servicio Render.**  
La revisión previa observó una regla de entrada `0.0.0.0/0`. Debe restringirse según la topología real, usando proxy/edge seguro, autenticación y TLS. No se debe asumir que el token Bearer por sí solo sustituye un perímetro de red.

**S3 — Entorno desplegado desactualizado.**  
El servicio Render consultado ejecutaba un commit anterior al `main` actual. Antes de cualquier promoción debe identificarse con precisión el servicio, comando de inicio, commit, variables, health checks y ruta de rollback. No promover directamente la rama de trabajo.

### Altos

**S4 — Autenticación y gestión de secretos.**  
El Gateway exige token Bearer y usa comparación de tiempo constante. Antes de producción, definir longitud/entropía mínima, procedimiento de rotación, almacenamiento en secret manager, caducidad/revocación y separación de tokens por entorno/cliente. No registrar tokens ni claves upstream.

**S5 — Ausencia de límites operativos por cliente.**  
Hay límites de tamaño de cuerpo y mensajes, pero no se acreditó rate limiting, cuotas por consumidor, límites de concurrencia ni presupuestos de consumo. Añadir límites distribuidos con Redis, protección contra abuso y métricas de consumo antes de abrir acceso externo.

**S6 — Destino upstream configurable.**  
La URL del proveedor proviene de configuración de entorno y valida HTTPS (HTTP solo loopback). Mantener esa configuración bajo control administrativo; añadir política de destinos permitidos y bloqueo de rangos privados/metadata cuando el entorno no requiera upstream local, para reducir riesgo de SSRF por configuración indebida.

**S7 — Pruebas de seguridad incompletas como garantía de producción.**  
Bandit y Semgrep son señales útiles, no sustituyen revisión de amenazas, pruebas de autorización negativas, fuzzing de entradas, dependencias/SBOM, análisis de contenedores ni prueba de penetración autorizada.

### Medios

**S8 — Endpoints de salud y documentación.**  
Mantener health checks sin secretos ni datos internos. Separar liveness/readiness; limitar o deshabilitar documentación OpenAPI interactiva en producción si la política lo requiere.

**S9 — Auditoría y observabilidad.**  
Añadir identificador de petición, logs estructurados sin secretos ni contenido privado, métricas de latencia/errores/proveedor/modelo, trazas correlacionadas y retención controlada. Registrar acciones administrativas y de herramientas.

**S10 — Streaming y resiliencia.**  
Probar desconexión del cliente, cancelación, timeout de conexión/lectura, límites de duración y cierre de recursos HTTPX. Añadir reintentos solo para operaciones idempotentes y con backoff; evitar duplicar solicitudes de generación.

**S11 — Dependencias y reproducibilidad.**  
Fijar versiones y hashes de dependencias de producción, revisar vulnerabilidades de forma periódica y generar SBOM. La matriz actual verifica compatibilidad, pero no sustituye reproducibilidad de builds.

## 5. Arquitectura objetivo de estabilización

### Fase A — Gateway y CI

1. Mantener el PR 13 en borrador hasta completar revisión final.
2. Añadir pruebas de URL join (base con/sin slash, path con/sin slash).
3. Ampliar pruebas para autenticación, configuración inválida, límites de cuerpo, respuestas upstream, timeouts, streaming y cancelación.
4. Hacer obligatorias las pruebas críticas; eliminar `continue-on-error` en jobs que bloqueen releases.
5. Ejecutar suite completa en entorno reproducible y publicar artefactos de test/SBOM.

### Fase B — Seguridad de servicio

1. Definir threat model y límites de confianza.
2. Aplicar TLS extremo a extremo o TLS en proxy de confianza bien definido.
3. Restringir red de entrada y destinos upstream.
4. Implementar rate limit/cuotas por cliente con Redis.
5. Establecer política de secretos y rotación.
6. Incorporar logs, métricas y auditoría sin datos sensibles.
7. Realizar revisión de seguridad independiente antes de producción.

### Fase C — Infraestructura de pruebas

1. Crear un entorno de staging aislado de producción.
2. Provisionar PostgreSQL 16 + pgvector y Redis únicamente después de aprobar coste/cuenta/recursos.
3. Aplicar migraciones versionadas, backups y prueba de restauración.
4. Configurar secretos separados por entorno.
5. Verificar health/readiness, alertas, límites de recursos y rollback.

### Fase D — AI Gateway multimodelo

1. Normalizar adaptadores para OpenAI, Gemini, xAI, OpenRouter y Ollama.
2. Definir capacidades por proveedor/modelo: chat, streaming, tools, visión, embeddings y Responses API.
3. Implementar selección y enrutamiento con políticas configurables.
4. Incorporar fallback solo cuando sea seguro y observable.
5. Añadir control de presupuesto, consumo, timeouts y circuit breakers.
6. Mantener claves exclusivamente en backend.

### Fase E — Memoria y RAG

1. PostgreSQL 16 + pgvector para documentos, metadatos, embeddings y permisos.
2. Redis para caché, colas y coordinación asíncrona.
3. Embeddings con nomic-embed-text, versionados.
4. Fragmentación documental de 1200 caracteres, con solapamiento configurable y metadatos.
5. Recuperación semántica/híbrida, filtros de permisos y citas de origen.
6. Retención, borrado controlado, aislamiento por usuario/proyecto y auditoría.

### Fase F — Agentes

1. LUNA como coordinadora conversacional.
2. SOL para procesamiento especializado.
3. ASTRO para investigación y análisis.
4. Orquestador con límites de pasos, presupuesto, timeout, cancelación y permisos.
5. Contexto compartido solo mediante scopes autorizados.
6. Aprobación humana para acciones sensibles y herramientas con efectos externos.

### Fase G — Integraciones, voz y Console

1. Registro de herramientas con esquema, permisos, timeout y auditoría.
2. Integración de investigación (Exa, Hydrafetch, SearXNG/Tavily).
3. Voz con ElevenLabs, controles de consentimiento, interrupción y retención.
4. OMEGA Console conectada a APIs reales, no simulaciones.
5. Panel de salud de proveedores, agentes, memoria, colas y consumo.

## 6. Criterios de aceptación antes de producción

- [ ] PR revisado y aprobado por el propietario; no auto-fusión.
- [ ] CI obligatorio completo y suite crítica sin tolerancias.
- [ ] Pruebas de integración contra proveedor simulado y staging.
- [ ] Autenticación, autorización, límites y rotación verificados.
- [ ] Red de entrada restringida; TLS y upstream allowlist verificados.
- [ ] No hay secretos en repositorio, logs, artefactos ni frontend.
- [ ] PostgreSQL/Redis provisionados, cifrados, respaldados y restauración probada.
- [ ] Migraciones reproducibles y rollback documentado.
- [ ] Observabilidad y alertas activas.
- [ ] Pruebas de carga, fallos, streaming y desconexiones.
- [ ] Threat model y revisión de seguridad completados.
- [ ] Staging aprobado antes de cualquier promoción.
- [ ] Autorización explícita para despliegue de producción.

## 7. Registro de trabajo LEYRA-001

| ID | Módulo | Estado | Evidencia/resultado | Siguiente paso |
|---|---|---|---|---|
| 001-A | Arquitectura | Completado | Inventario no destructivo | Mantener |
| 001-B | CI/PR | Completado | PR 13 y checks CI consultados en verde | Revisión del PR |
| 001-C | Security & Privacy | Parcial | Revisión estática y configuración Render; sin pentest | Threat model y controles |
| 001-D | AI Gateway | Implementado y probado por CI | URL join y test de rutas corregidos | Revisión final y tests ampliados |
| 001-E | Infraestructura/estabilización | En propuesta | Staging, DB, Redis, CI y operación definidos | Ejecutar fases autorizadas |
| 001-F | Licenciamiento/núcleo | Diferido | No se realizaron cambios | Esperar autorización posterior |
| 001-G | Producción | Pendiente | No se desplegó ni modificó producción | Solo tras aceptación y autorización |

## 8. Decisiones que requieren autorización independiente

- Fusión del PR 13 a `main`.
- Cambios de configuración o red en Render.
- Creación/provisionamiento de bases de datos, Redis u otros recursos facturables.
- Rotación de credenciales de servicios externos.
- Despliegue/promoción a producción.
- Cambio de visibilidad del repositorio, separación del código heredado, licencias y protección del núcleo propietario.

**Conclusión:** la corrección acotada del Gateway está implementada en rama independiente y sus checks de CI observados están aprobados. LEYRA aún no debe considerarse lista para producción. La prioridad siguiente es cerrar la revisión del PR, endurecer controles del Gateway y preparar un staging aislado antes de integrar memoria, agentes y la Console.
