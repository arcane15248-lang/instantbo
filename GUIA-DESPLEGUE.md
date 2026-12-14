# 🚀 Guía de despliegue — InstantViewBot (100% desde el navegador)

Guía completa para publicar el bot en GitHub y dejarlo funcionando **24/7 en GitHub Actions** sin usar terminal ni comandos: todo se hace haciendo clic en tu navegador.

<p align="center"><img src="step-deploy.png" width="120" alt="Despliegue"></p>

> **Antes de empezar** necesitas: una cuenta de GitHub (gratis) y las credenciales del bot que se te entregaron en el chat (`CREDENCIALES.txt`). La contraseña y el passphrase **jamás** se suben al repositorio — solo van en los *Secrets*.

---

## Paso 1 — Crear el repositorio

1. En tu navegador, entra a **github.com** e inicia sesión.
2. Pulsa el botón **＋** (esquina superior derecha) → **New repository**.
3. Rellena:
   - **Repository name**: `instantviewbot` (o el nombre que quieras).
   - **Description**: `Bot de previews de enlaces para Delta Chat / ArcaneChat`.
   - Selecciona **Public** ⚠️ *(imprescindible: los repositorios públicos tienen Actions ilimitado gratis; en privado se agotarían los 2000 minutos mensuales)*.
   - **No** marques "Add a README file" (subiremos los nuestros).
4. Pulsa **Create repository**.

---

## Paso 2 — Subir los archivos del proyecto

1. En la página del repo vacío, pulsa **Add file → Upload files**.
2. Arrastra **estos archivos** desde tu carpeta del proyecto (selecciona varios a la vez):

   | Archivo | Qué es |
   | --- | --- |
   | `bot.py` | Lógica del bot |
   | `preview.py` | Motor de previews |
   | `test_preview.py` | Tests unitarios |
   | `requirements.txt` | Dependencias |
   | `bot-account.backup.enc` | Backup cifrado de la cuenta (recuperación) |
   | `icon.png` | Icono/avatar del bot |
   | `invite-qr.png` | QR del invite link |
   | `banner.png` | Cabecera del README |
   | `preview-sample.png` | Ejemplo de preview |
   | `step-deploy.png` | Icono de la guía |
   | `step-secrets.png` | Icono de la guía |
   | `step-actions.png` | Icono de la guía |
   | `step-chat.png` | Icono de la guía |
   | `README.md` | Documentación |
   | `GUIA-DESPLEGUE.md` | Esta guía |

   ⚠️ **NO subas** la carpeta `bot-data/` ni ningún `.pyc`. Tampoco `CREDENCIALES.txt` (ese es solo tuyo).

3. Si tu sistema no te deja arrastrar archivos ocultos como `.gitignore`, créalo a mano: **Add file → Create new file**, escribe exactamente `.gitignore` como nombre y pega este contenido:

   ```
   bot-data/
   __pycache__/
   *.pyc
   .venv/
   venv/
   export_tmp/
   *.tar
   ```

4. Pulsa **Commit changes**.

<p align="center"><img src="step-secrets.png" width="120" alt="Secrets"></p>

---

## Paso 3 — Crear el workflow de GitHub Actions

El workflow es el archivo que hará que el bot corra 24/7. GitHub solo reconoce la ruta `.github/workflows/…`, así que se crea con "Create new file" escribiendo la ruta completa:

1. **Add file → Create new file**.
2. En el campo de nombre escribe exactamente:
   ```
   .github/workflows/bot.yml
   ```
   *(GitHub interpretará las barras como carpetas).*
3. Pega dentro **todo** el contenido del archivo `.github/workflows/bot.yml` de tu carpeta del proyecto.
4. Pulsa **Commit changes**.

---

## Paso 4 — Añadir los secretos (credenciales)

Los secretos van a **Settings → Secrets and variables → Actions**:

1. En tu repo, pestaña **Settings** (barra superior del repo).
2. Menú lateral → **Secrets and variables** → **Actions**.
3. Pestaña **Secrets** → botón **New repository secret**. Crea estos tres:

| Nombre del secret | Valor (de tu `CREDENCIALES.txt`) | Obligatorio |
| --- | --- | --- |
| `BOT_BACKUP_PASSPHRASE` | el passphrase del backup | ✅ sí |
| `BOT_ADDR` | el usuario/Email del bot (p. ej. `xxxxx@arcanechat.me`) | recomendado |
| `BOT_PASSWORD` | la contraseña del bot | recomendado |

> Con el passphrase el bot recupera su cuenta exacta (mismo usuario, misma clave, **mismo invite link**). `BOT_ADDR`/`BOT_PASSWORD` son un plan B adicional por si el backup no pudiera leerse.

---

## Paso 5 — Activar GitHub Actions

1. Pestaña **Actions** del repo (barra superior).
2. Si aparece el aviso *"I understand my workflows, go ahead and enable them"* → márcalo y pulsa **I understand, enable them**.
3. En el menú lateral verás **InstantViewBot 24/7**.

<p align="center"><img src="step-actions.png" width="120" alt="Actions"></p>

---

## Paso 6 — Primer arranque y localizar el invite link en los logs

1. Dentro de **InstantViewBot 24/7** pulsa **Run workflow** → **Run workflow** (esquina superior derecha).
2. Espera ~1 minuto y entra a la ejecución reciente (aparece en la lista).
3. En los logs de `Run bot (invite link is printed in these logs)` busca estas líneas (Ctrl+F en el navegador):

   ```
   BOT_ADDRESS=xxxxxxxx@arcanechat.me
   INVITE_LINK=https://i.delta.chat/#...
   Listening at: https://i.delta.chat/#...
   ```

   ✅ **`INVITE_LINK=` es el enlace de invitación del bot** (también sale en cada arranque posterior). Compártelo para que te agreguen al chat, o úsalo para añadirlo a un grupo.

4. Cada ~5 minutos aparecerá una ejecución nueva programada — eso es el bot vivo 24/7.

---

## Paso 7 — Verificar que funciona 24/7

- **Programación**: el workflow corre cada 5 minutos (`cron */5 * * * *`, horario UTC). En **Actions → InstantViewBot 24/7** verás la lista de ejecuciones: deben encadenarse sin huecos largos.
- **Entre ciclos**: el bot está ~250 s activo por cada ciclo de ~5 min. Los mensajes que llegan mientras reinicia **no se pierden**: el servidor chatmail los retiene y el bot los procesa al arrancar (latencia máxima ≈ 5–6 min en el peor caso; normalmente segundos).
- **Estado**: cada ejecución guarda/restaura `bot-data` con la caché de Actions (la cuenta, claves y chats persisten).
- **Regla de los 60 días**: GitHub desactiva los workflows de repos con más de 60 días sin actividad. Si un día deja de programarse ejecuciones, entra a **Actions**, rehábilo con un clic (te llegará también aviso por correo), o haz cualquier commit en el repo para reactivarlo.
- **Prueba manual en cualquier momento**: **Run workflow** → mira los logs → debe aparecer `INVITE_LINK=` otra vez.

---

## Paso 8 — Chatear con el bot y probarlo

> ℹ️ **Nota honesta**: Delta Chat **no tiene cliente web oficial** en este momento (no existe una web tipo Telegram Web; ArcaneChat es solo Android). Por eso, para *chatear* necesitas una app gratuita — no es terminal ni línea de comandos, es simplemente instalar la app e iniciar sesión. Todas las pruebas de chat reales (bienvenida, previews, comandos, grupos, federación entre servidores) **ya están verificadas** y están documentadas en el README.

> ⚠️ **Importante**: las credenciales de `CREDENCIALES.txt` son la cuenta **del propio bot** (la que corre en GitHub). Guárdalas como referencia y para los *Secrets*; **no** agregues esa cuenta como "segundo dispositivo" en tu teléfono iniciando sesión solo con contraseña — las claves cifradas no se sincronizarían así y romperías la lectura de mensajes. Para chatear con el bot, crea un **perfil normal y nuevo** en tu app.

**Opción A — ArcaneChat (Android, recomendada para probar ArcaneChat):**

1. Instala **ArcaneChat** desde Google Play o F-Droid.
2. Abre la app y **crea un perfil nuevo** (anónimo, sin número de teléfono).
3. Escanea el QR `invite-qr.png` (o pega el enlace `INVITE_LINK=`) con la opción de escanear/pegar código → acepta el chat → el bot saluda automáticamente.
4. Pega cualquier enlace, p. ej. `https://arcanechat.me` → en segundos recibirás la **imagen del sitio con su descripción**.

**Opción B — Delta Chat (Android / iPhone / Windows / Mac / Linux):**

1. Descarga desde **delta.chat** (botón de descarga de tu plataforma).
2. Crea un perfil nuevo (anónimo, sin teléfono).
3. Abre el enlace `INVITE_LINK=` (menú → *QR & Invite links* → *Paste content*) → acepta el chat con el bot → envía un enlace, p. ej. `https://arcanechat.me`.
4. En segundos recibirás una **imagen con título y descripción** del sitio.

**Comandos para probar**: `/help`, `/link`, `/about` — y en un grupo: pega cualquier enlace y el bot responderá con su preview.

**Desde el navegador (sin app)**: puedes *observar* la actividad del bot en tiempo real en **Actions → ejecución → Run bot** (los logs muestran `Preview requested` / `Preview sent` cada vez que alguien escribe un enlace).

---

## Paso 9 — Añadir el bot a un grupo

1. Comparte en el grupo el enlace `INVITE_LINK=` (o el QR `invite-qr.png`).
2. Cualquier miembro lo abre con su app de Delta Chat/ArcaneChat → *aceptar* → el bot entra y saluda.
3. A partir de ahí, **cualquier enlace** que publique cualquier miembro recibe su preview (imagen + descripción).
4. El bot tiene protección anti-flood: no repite el mismo enlace en el mismo chat cada menos de 90 s y limita los previews a 10/minuto.

---

## 🔧 Solución de problemas

| Síntoma | Solución |
| --- | --- |
| No hay ejecuciones programadas | **Actions → Enable** / haz un commit; recuerda la regla de los 60 días |
| `Backup import failed` en los logs | Comprueba el secret `BOT_BACKUP_PASSPHRASE` (mayúsculas/minúsculas exactas) |
| El bot no responde | Mira el último log `Run bot`: ¿aparece `Bot ready`? ¿Hubo error? Reintenta con **Run workflow** |
| Cambió el invite link | Solo si se perdió la caché Y el backup: usa el `INVITE_LINK=` más reciente de los logs |
| Quiero cambiar nombre/icono | Edita `BOT_NAME` / `icon.png` en el repo (pestaña Edit) y haz commit |
| El repo es privado | Cámbialo a **Public** (Settings → General → Danger Zone → Change visibility) para que Actions sea gratis e ilimitado |

---

## ✅ Checklist final

- [ ] Repo **público** con todos los archivos subidos
- [ ] `.github/workflows/bot.yml` creado y commiteado
- [ ] Secrets `BOT_BACKUP_PASSPHRASE`, `BOT_ADDR`, `BOT_PASSWORD` creados
- [ ] Actions activado
- [ ] Primer **Run workflow** OK y `INVITE_LINK=` visible en los logs
- [ ] Ejecuciones programadas apareciendo cada ~5 minutos
- [ ] Prueba de chat: enlace enviado → respuesta con imagen + descripción
- [ ] Bot añadido a un grupo de prueba

**¡Listo! Tu bot está en línea 24/7.** 🎉
