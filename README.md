<p align="center">
  <img src="banner.png" alt="InstantViewBot" width="100%">
</p>

# InstantViewBot 🖼️

**Bot de vistas previas de enlaces para Delta Chat / ArcaneChat.**
Cuando alguien envía un enlace web (en un chat privado o en un grupo), el bot responde con una **imagen del sitio** (su `og:image` o una tarjeta generada con el dominio) más una **descripción breve** del contenido — al estilo de los previews de Telegram, pero funcionando sobre el protocolo de chatmail cifrado de Delta Chat.

<p align="center">
  <img src="preview-sample.png" alt="Ejemplo de preview" width="640">
</p>

## ✨ Características

- **Respuesta en grupos y privado**: añade el bot a un grupo; cada enlace compartido recibe su preview.
- **Tarjeta de imagen + descripción**: título, descripción, dominio y branding; si el sitio trae `og:image` se usa esa imagen.
- **Imágenes directas**: si el enlace apunta directo a un `.png/.jpg/...`, reenvía la imagen original.
- **Comandos**: `/help`, `/link` (invite link para compartir el bot), `/about`.
- **Bienvenida automática**: saluda a quien escanea su invite link y a los grupos a los que se une.
- **Alojado en GitHub Actions 24/7**: sin servidor propio; ciclos de 5 minutos con estado persistente (caché) y backup cifrado como red de seguridad.
- **Sin CLI para ti**: todo el despliegue se hace desde el navegador — ver [GUIA-DESPLEGUE.md](GUIA-DESPLEGUE.md).

## 🧪 Pruebas realizadas (verificadas antes de la entrega)

| Prueba | Resultado |
| --- | --- |
| Creación de cuenta real en `arcanechat.me` | ✅ |
| Cuenta de prueba en `nine.testrun.org` (federación entre relays) | ✅ |
| Unión al bot por invite link (securejoin) + bienvenida | ✅ |
| Enlace enviado en privado → respuesta con imagen + descripción | ✅ |
| Comando `/help` → respuesta | ✅ |
| Bot añadido a un grupo → saludo | ✅ |
| Enlace enviado en el grupo → respuesta con imagen | ✅ |
| Arranque en frío desde backup cifrado (mismo usuario y enlace) | ✅ |
| Apagado limpio por señal (ciclo de GitHub Actions) | ✅ |
| 32 tests unitarios (extracción, metadata, SSRF, tarjetas) | ✅ |

## 📁 Estructura del proyecto

```
├── bot.py                     # Lógica del bot (deltachat2 / core JSON-RPC)
├── preview.py                 # Motor de previews: fetch + metadata + tarjeta PNG
├── test_preview.py            # Tests unitarios (puerta del CI)
├── requirements.txt           # Dependencias Python
├── bot-account.backup.enc     # Backup cifrado de la cuenta del bot (recuperación)
├── icon.png                   # Icono / avatar del bot (ArcaneChat y Delta Chat)
├── invite-qr.png              # QR del invite link del bot
├── banner.png                 # Cabecera del README
├── preview-sample.png         # Ejemplo de preview generado
├── step-*.png                 # Iconos de la guía de despliegue
├── .gitignore                 # Excluye bot-data/ (estado en runtime)
└── .github/workflows/bot.yml  # Workflow 24/7 de GitHub Actions
```

## 🚀 Despliegue

Sigue la guía paso a paso (solo navegador): **[GUIA-DESPLEGUE.md](GUIA-DESPLEGUE.md)**.

Resumen en 4 pasos:

1. Crea un repo **público** en GitHub y sube los archivos.
2. Crea el archivo `.github/workflows/bot.yml` pegando su contenido.
3. Añade los secretos `BOT_BACKUP_PASSPHRASE` (y opcionalmente `BOT_ADDR`/`BOT_PASSWORD`).
4. Activa Actions y pulsa **Run workflow** — el enlace de invitación aparece en los logs.

## 🔐 Credenciales

Las credenciales de la cuenta del bot (usuario, contraseña y invite link) se entregan **fuera del repositorio** (en el chat de entrega y en `CREDENCIALES.txt` local). **Nunca** subas la contraseña o el passphrase al repo: van exclusivamente en los *Secrets* de GitHub Actions.

## 🛡️ Notas de seguridad

- El bot solo acepta URLs `http(s)` y bloquea direcciones privadas/internas (protección SSRF).
- `bot-account.backup.enc` está cifrado con AES por core de Delta Chat; sin el passphrase de los secretos es inútil.
- El estado en runtime (`bot-data/`) nunca se sube al repo (`.gitignore`).
- Los mensajes en el bot se auto-eliminan del dispositivo a los 7 días.

## 📖 Referencias

- [adbenitez/instantview](https://github.com/adbenitez/instantview) — bot original de web previews (inspiración)
- [ArcaneChat/arcanebot-cli-py](https://github.com/ArcaneChat/arcanebot-cli-py) — librería de bots para ArcaneChat
- [deltachat-bot/simplebot](https://github.com/simplebot-org/simplebot) · [deltachat-bot](https://github.com/deltachat-bot) — ecosistema de bots
- [aidik/delta-chat-ai-bot](https://github.com/aidik/delta-chat-ai-bot) — bot de IA para Delta Chat
- [ArcaneChat/public-bots](https://github.com/ArcaneChat/public-bots) — índice de bots públicos chatmail
