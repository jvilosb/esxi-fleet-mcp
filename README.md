# ESXi Fleet MCP

**Servidor MCP de solo lectura para flotas de VMware ESXi multi-cliente.**
Una sola consulta recorre todos los hosts en paralelo y devuelve el estado de
cada cliente/sede, incluso si alguno está caído.

```text
Tú:   "¿cómo está todo?"
LLM → fleet_overview
    → 7 hosts en 3,2 s: 6 OK, 1 sin respuesta (VPN Cliente B)
       Cliente A · Madrid   R640 · 12 VMs (11 running) · RAM 71 %
       Cliente C · Bilbao   R730 · 8 VMs (8 running) · datastore1 al 88 %
```

## Por qué

Los MCP de vSphere que existen asumen **un** vCenter. En una consultora o un
proveedor pequeño lo normal es lo contrario: varios ESXi standalone, cada uno en
la red de un cliente, todos accesibles desde un VPS que mantiene las VPN.

Este servidor:

- Registra **N hosts** con cliente, sede y credenciales independientes.
- Abre **una sesión SOAP por host** y las consulta **en paralelo** en una sola
  llamada de herramienta.
- Devuelve **resultados parciales**: si la VPN de un cliente está caída, el resto
  responde igual y el fallo se ve en `summary.failed`.
- Es **solo lectura**: no hay ninguna operación de escritura.

## Herramientas

| Herramienta | Qué responde |
|---|---|
| `list_hosts` | Qué hosts hay, de qué cliente/sede y cómo se conectan |
| `fleet_overview` | CPU, RAM, VMs, datastores y sensores de **todos** los hosts |
| `fleet_vms` | VMs de toda la flota, filtrables por host, estado o nombre |
| `fleet_datastores` | Capacidad, libre y % usado; filtro por poco espacio |
| `fleet_snapshots` | Snapshots de toda la flota, con antigüedad |
| `fleet_events` | Errores, alarmas y tareas recientes por host |
| `fleet_health` | Sensores de hardware que no están en verde |
| `host_detail` | Hardware, BIOS, uptime, NICs y datastores de un host |
| `vm_detail` | Recursos, IP, discos y snapshots de una VM |

## Instalación

Requiere Python 3.10+ y acceso de red a los ESXi (normalmente por las VPN).

```bash
git clone https://github.com/jvilosb/esxi-fleet-mcp.git
cd esxi-fleet-mcp
python -m venv .venv
. .venv/bin/activate
pip install -e .
```

### Registro de hosts

```bash
cp configs/hosts.example.yaml configs/hosts.yaml
$EDITOR configs/hosts.yaml
```

```yaml
defaults:
  user: mcp-readonly
  port: 443
  verify_ssl: false      # ESXi suele usar certificado autofirmado
  timeout: 20

max_workers: 8           # hosts consultados a la vez
cache_ttl: 30            # segundos de caché para fleet_overview

hosts:
  - id: acme-madrid
    client: Acme
    site: Madrid
    host: 192.0.2.20
    password_env: ESXI_ACME_MADRID_PASSWORD

  - id: beta-bilbao
    client: Beta
    site: Bilbao
    host: 198.51.100.30
    password_env: ESXI_BETA_BILBAO_PASSWORD
```

La contraseña **no va en el YAML**: se referencia con `password_env`. Si no se
indica, se busca `ESXI_<ID>_PASSWORD` y, como último recurso,
`ESXI_FLEET_PASSWORD`.

```bash
# ~/.secrets/esxi-fleet.env  (modo 600)
ESXI_ACME_MADRID_PASSWORD=...
ESXI_BETA_BILBAO_PASSWORD=...
```

El registro se busca en `ESXI_FLEET_CONFIG`, `./configs/hosts.yaml` o
`~/.config/esxi-fleet/hosts.yaml`.

### OpenCode

```json
{
  "mcp": {
    "esxi-fleet": {
      "type": "local",
      "command": ["/ruta/al/.venv/bin/esxi-fleet-mcp"],
      "environment": {
        "ESXI_FLEET_CONFIG": "/home/tu-usuario/.config/esxi-fleet/hosts.yaml"
      }
    }
  }
}
```

Las contraseñas se pueden cargar antes de arrancar (`set -a; . ~/.secrets/esxi-fleet.env`)
o desde el gestor de secretos del sistema. No las pongas en `opencode.json`.

## Seguridad

- **Solo lectura.** El código únicamente lee propiedades y usa
  `CreateContainerView`, `QueryEvents`, `CreateCollectorForEvents` y
  `ReadNextEvents`. No hay métodos de escritura.
- Usa en cada ESXi un usuario dedicado con rol **ReadOnly+Browse** (`Host →
  Actions → Permissions`). Aunque el servidor intentara escribir, ESXi lo
  rechazaría.
- TLS: por defecto se acepta el certificado autofirmado del ESXi. Si tienes CA
  interna, pon `verify_ssl: true` y `ca_bundle` en el registro.
- Las contraseñas viven en variables de entorno o en el llavero, nunca en el
  repositorio.

## Cómo funciona el multi-sitio

```text
                 ┌──────────────────────────┐
                 │  MCP (este proyecto)     │
                 │  registro hosts.yaml     │
                 └────────────┬─────────────┘
        ┌─────────────────────┼─────────────────────┐
        ▼                     ▼                     ▼
   VPN cliente A         VPN cliente B         VPN cliente C
        ▼                     ▼                     ▼
   ESXi 192.0.2.20     ESXi 198.51.100.30        ESXi 203.0.113.10
```

Cada host se consulta en su propio hilo con una sesión reutilizada y un timeout.
`fleet_overview` cachea el resultado `cache_ttl` segundos para que preguntas
seguidas no golpeen los ESXi.

## Estado

Alpha. La lógica de fan-out, caché, configuración y normalización está cubierta
con tests y respuestas simuladas. **Pendiente:** validación contra ESXi reales
(6.7/7/8) y decidir el modelo de credenciales para compartir con colegas.

## Hoja de ruta

- [ ] Modo vCenter además de ESXi standalone
- [ ] Performance por VM (CPU Ready, latencia de disco) por host
- [ ] Salud de hardware vía CIM/IPMI cuando esté disponible
- [ ] Exportar a Prometheus / healthcheck HTTP
- [ ] Auditoría de cada consulta (quién preguntó qué host)
- [ ] Límite de hosts y de tamaño de respuesta por cliente

## Créditos

La idea de las métricas de diagnóstico está inspirada en
[`nicolasboattini/esxi-readonly-mcp`](https://github.com/nicolasboattini/esxi-readonly-mcp)
(MIT). Este proyecto añade el registro multi-cliente y el fan-out concurrente.

## Licencia

MIT
