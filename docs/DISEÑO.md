# Diseño: ESXi Fleet MCP

Documento para discutir con colegas. Aquí están las decisiones tomadas y las
preguntas abiertas.

## Problema

N hosts ESXi standalone, cada uno en la red de un cliente, accesibles desde un
VPS que mantiene las VPN. Queremos que un asistente responda en **una sola
pregunta**:

- ¿cómo está todo?
- ¿qué VMs están apagadas?
- ¿qué datastore se va a llenar?
- ¿hay snapshots viejos o errores esta noche?

No queremos que el modelo tenga que elegir host ni encadenar N llamadas.

## Decisiones

### 1. Un registro, no variables sueltas

`hosts.yaml` describe la flota: `id`, `client`, `site`, `host`, `user`,
`password_env`, TLS y timeout. Las contraseñas se resuelven del entorno, nunca
del YAML. Esto permite versionar el registro sin secretos y añadir clientes sin
tocar código.

### 2. Fan-out con hilos, no asyncio

pyVmomi es síncrono. Cada host tiene su `HostSession` con un lock y se consulta
en un `ThreadPoolExecutor` acotado por `max_workers`. Ventajas:

- Aislamiento: un host lento no bloquea a los demás.
- Límite claro de concurrencia (ESXi no agradece 100 sesiones simultáneas).
- Timeout por host y resultados parciales.

### 3. Resultados parciales

Nunca se lanza una excepción global por un cliente caído. Cada host devuelve
`{ok, host_id, client, site, ...}` y el resumen agrega `hosts_ok`,
`hosts_failed` y `failed[]`. El LLM puede decir “6 de 7, el cliente B no
responde” en lugar de fallar entero.

### 4. Solo lectura por diseño

No hay tools de escritura, ni siquiera detrás de un flag. Los métodos usados son
de consulta (`CreateContainerView`, `QueryEvents`, `ReadNextEvents`). Además se
recomienda un rol `ReadOnly+Browse` en ESXi: doble garantía.

### 5. Caché corta

`fleet_overview` cachea `cache_ttl` segundos por host. Evita que tres preguntas
seguidas abran tres rondas de sesiones. El resto de tools van en vivo porque son
más específicas y menos frecuentes.

## Preguntas abiertas (para pulir con el equipo)

1. **Credenciales compartidas.** ¿Variable de entorno por host, llavero del
   sistema, Vault, o un `secrets.yaml` cifrado? Hoy: entorno.
2. **Escala.** ¿Cuántos hosts/clientes como máximo? Con 50 hosts y 8 workers el
   overview tarda varias rondas. ¿Subimos workers, cacheamos más, o separamos
   “resumen rápido” de “diagnóstico completo”?
3. **Tamaño de respuesta.** `fleet_vms` con 500 VMs puede ser enorme para el
   contexto. ¿Paginamos, resumimos por host, o dejamos que el filtro sea
   obligatorio?
4. **vCenter.** Algunos clientes tendrán vCenter. ¿Un modo `type: vcenter` en el
   mismo registro (una entrada = un vCenter) o un proyecto aparte?
5. **Salud física.** En ESXi 8 los proveedores CIM del fabricante desaparecen.
   ¿Complementamos con iDRAC/IPMI por host? ¿Lo dejamos fuera y usamos el MCP de
   iDRAC?
6. **Alertas.** ¿El MCP solo responde, o además expone un endpoint `/health` y
   métricas Prometheus para monitorización?
7. **Multi-tenant real.** Si los colegas lo usan, ¿cada uno con su registro y sus
   VPN, o un servidor central con control de acceso por cliente?
8. **Auditoría.** ¿Registramos cada consulta (usuario, host, tool) para saber
   quién miró qué?

## Alternativas descartadas

- **Un MCP por cliente**: simple, pero el asistente tendría que elegir a mano y
  no hay vista de flota.
- **vCenter central**: exige Desired State / licencias y no cubre a los clientes
  sin vCenter.
- **Scripts + SSH**: más frágil que la API SOAP y mezcla credenciales de shell.

## Próximos pasos

1. Probar contra 2–3 ESXi reales (uno por VPN) y medir latencia.
2. Decidir el modelo de secretos.
3. Añadir performance por VM (CPU Ready, latencia) reutilizando la idea de
   `esxi-readonly-mcp`.
4. Publicar imagen Docker y config de ejemplo para OpenCode/Claude.
