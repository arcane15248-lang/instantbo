#!/usr/bin/env python3
"""InstantViewBot — link previews for Delta Chat / ArcaneChat.

When someone sends a web link (in a DM or in a group), the bot replies with
a preview card image of the site plus a short description.

Built on deltachat2 (Delta Chat core JSON-RPC). Designed to run 24/7 on
GitHub Actions: state lives in BOT_DATA_DIR (persisted between runs with the
Actions cache), and an encrypted account backup provides cold-start recovery
with a stable invite link.

Environment variables
---------------------
BOT_DATA_DIR             state directory (default: bot-data)
RUN_SECONDS              stop gracefully after N seconds (0 = run forever)
BOT_ADDR/BOT_PASSWORD    fallback login credentials for the bot account
BOT_BACKUP_PASSPHRASE    passphrase of bot-account.backup.enc (cold start)
BOT_ONBOARD              onboarding QR URI (default: dcaccount:arcanechat.me)
BOT_NAME                 display name (default: InstantViewBot)
LOG_LEVEL                default: INFO
"""

from __future__ import annotations

import logging
import os
import signal
import sys
import tempfile
import threading
import time
from pathlib import Path

from deltachat2 import (
    Bot,
    ChatType,
    EnteredLoginParam,
    EventTypeSecurejoinInviterProgress,
    IOTransport,
    MessageData,
    Rpc,
    SpecialContactId,
    SystemMessageType,
    Viewtype,
    events,
)
from deltachat2.events import RawEvent

from preview import build_caption, extract_url, fetch_preview, make_card

# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #

BASE_DIR = Path(__file__).resolve().parent
ICON_PATH = BASE_DIR / "icon.png"
BACKUP_FILE = BASE_DIR / "bot-account.backup.enc"

DATA_DIR = Path(os.environ.get("BOT_DATA_DIR", "bot-data"))
RUN_SECONDS = int(os.environ.get("RUN_SECONDS", "0"))
BOT_ADDR = os.environ.get("BOT_ADDR", "").strip()
BOT_PASSWORD = os.environ.get("BOT_PASSWORD", "").strip()
BACKUP_PASSPHRASE = os.environ.get("BOT_BACKUP_PASSPHRASE", "").strip()
ONBOARD_URI = os.environ.get("BOT_ONBOARD", "dcaccount:arcanechat.me")
BOT_NAME = os.environ.get("BOT_NAME", "InstantViewBot")
LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO").upper()

HELP_TEXT = (
    "👋 ¡Hola! Soy InstantViewBot, tu visor de enlaces al instante.\n"
    "\n"
    "Pégame cualquier enlace (https://…) y te devuelvo una imagen del sitio "
    "con su título y una descripción breve. También funciona en grupos: "
    "añádeme y responderé a los enlaces que compartan.\n"
    "\n"
    "Comandos:\n"
    "/help — esta ayuda\n"
    "/link — mi enlace de invitación para compartirme\n"
    "/about — quién soy\n"
)

ABOUT_TEXT = (
    "🤖 InstantViewBot\n"
    "Vista previa de enlaces con imagen + descripción.\n"
    "Código abierto · funciona sobre Delta Chat / ArcaneChat · "
    "alojado en GitHub Actions 24/7."
)

GROUP_GREETING = (
    "👋 ¡Hola! Soy InstantViewBot. Envíen un enlace (https://…) y les "
    "respondo con una imagen del sitio y su descripción. "
    "Escriban /help en privado para ver los comandos."
)

logger = logging.getLogger("instantviewbot")

# Chats de grupo donde ya se envió el saludo (persisted across runs).
GREETED_FILE: Path | None = None  # set in main()
_greeted: set[int] = set()

# Group messages older than this are backlog (e.g. group history synced when
# the bot joins) and must not trigger previews; real-time gap messages are
# always younger than the 5-minute Actions cycle + margin.
GROUP_MAX_AGE = 600

# Cooldown per (chat, url) to avoid flooding groups.
_COOLDOWN_TTL = 90.0
_cooldowns: dict[tuple[int, str], float] = {}

# Global outgoing preview rate limit.
_RATE_WINDOW = 60.0
_RATE_MAX = 10
_rate_stamps: list[float] = []

BOOT_TIME = time.time()
COLD_START = False


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #


def _single_chat(bot: Bot, accid: int, chat_id: int) -> bool:
    try:
        chat = bot.rpc.get_basic_chat_info(accid, chat_id)
        return chat.chat_type == ChatType.SINGLE
    except Exception:  # noqa: BLE001
        return False


def _markseen(bot: Bot, accid: int, msg_id: int) -> None:
    try:
        bot.rpc.markseen_msgs(accid, [msg_id])
    except Exception:  # noqa: BLE001
        pass


def _allow(chat_id: int, url: str) -> bool:
    now = time.time()
    if len(_cooldowns) > 1000:
        for key in [k for k, t in _cooldowns.items() if now - t > _COOLDOWN_TTL]:
            _cooldowns.pop(key, None)
    key = (chat_id, url)
    if now - _cooldowns.get(key, 0.0) < _COOLDOWN_TTL:
        return False
    _cooldowns[key] = now
    return True


def _rate_ok() -> bool:
    now = time.time()
    while _rate_stamps and now - _rate_stamps[0] > _RATE_WINDOW:
        _rate_stamps.pop(0)
    if len(_rate_stamps) >= _RATE_MAX:
        return False
    _rate_stamps.append(now)
    return True


def _reply(bot: Bot, accid: int, msg, text: str) -> None:
    bot.rpc.send_msg(
        accid,
        msg.chat_id,
        MessageData(text=text, quoted_message_id=msg.id),
    )


def _load_greeted() -> set[int]:
    if GREETED_FILE and GREETED_FILE.exists():
        try:
            import json

            return set(json.loads(GREETED_FILE.read_text()))
        except Exception:  # noqa: BLE001
            return set()
    return set()


def _mark_greeted(chat_id: int) -> bool:
    """Return True the first time the bot greets the given group chat."""
    if chat_id in _greeted:
        return False
    _greeted.add(chat_id)
    if GREETED_FILE:
        try:
            import json

            GREETED_FILE.parent.mkdir(parents=True, exist_ok=True)
            GREETED_FILE.write_text(json.dumps(sorted(_greeted)))
        except Exception as exc:  # noqa: BLE001
            logger.debug("could not persist greeted set: %s", exc)
    return True


def _wait_configured(rpc: Rpc, accid: int, timeout: int = 120) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if rpc.is_configured(accid):
                return True
        except Exception:  # noqa: BLE001
            pass
        time.sleep(1)
    return False


# --------------------------------------------------------------------------- #
# Account bootstrap
# --------------------------------------------------------------------------- #


def _configure_account(rpc: Rpc, accid: int) -> bool:
    """Ensure the account is configured. Returns True on a cold start.

    Cold start = this run had to (re)create account state, so messages fetched
    right now may be an old backlog and must not trigger previews.
    """
    rpc.set_config(accid, "bot", "1")

    # 1) Encrypted backup committed to the repository (stable invite link).
    if BACKUP_FILE.exists() and BACKUP_PASSPHRASE:
        try:
            logger.info("Cold start: restoring encrypted account backup…")
            rpc.import_backup(accid, str(BACKUP_FILE), BACKUP_PASSPHRASE)
            logger.info("Backup restored successfully.")
            return True
        except Exception as exc:  # noqa: BLE001
            logger.warning("Backup import failed (%s); falling back.", exc)
            try:
                rpc.remove_account(accid)
            except Exception:  # noqa: BLE001
                pass
            accid = rpc.add_account()
            rpc.set_config(accid, "bot", "1")

    # 2) Login credentials from repository secrets (same mailbox, new device).
    if BOT_ADDR and BOT_PASSWORD:
        logger.info("Cold start: logging in as %s …", BOT_ADDR)
        rpc.add_or_update_transport(
            accid, EnteredLoginParam(addr=BOT_ADDR, password=BOT_PASSWORD)
        )
        if _wait_configured(rpc, accid):
            return True
        logger.error("Login with BOT_ADDR/BOT_PASSWORD failed.")

    # 3) Fresh anonymous account on the chatmail relay.
    logger.info("Cold start: creating fresh account via %s …", ONBOARD_URI)
    rpc.add_transport_from_qr(accid, ONBOARD_URI)
    if _wait_configured(rpc, accid):
        return True
    raise RuntimeError("could not configure any account")


def _ensure_profile(rpc: Rpc, accid: int) -> None:
    if not rpc.get_config(accid, "displayname"):
        rpc.set_config(accid, "displayname", BOT_NAME)
    if not rpc.get_config(accid, "selfstatus"):
        rpc.set_config(
            accid,
            "selfstatus",
            "Envíame un enlace y te devuelvo una imagen con su descripción 🖼",
        )
    if not rpc.get_config(accid, "selfavatar") and ICON_PATH.exists():
        try:
            rpc.set_config(accid, "selfavatar", str(ICON_PATH))
            logger.info("Profile avatar set from %s", ICON_PATH.name)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Could not set avatar: %s", exc)
    if not rpc.get_config(accid, "delete_device_after"):
        rpc.set_config(accid, "delete_device_after", str(7 * 24 * 60 * 60))


def _print_invite(rpc: Rpc, accid: int) -> str:
    link = rpc.get_chat_securejoin_qr_code(accid, None)
    addr = rpc.get_config(accid, "configured_addr") or ""
    # Prominent, greppable lines — these are what the Actions logs must show.
    print(f"BOT_ADDRESS={addr}", flush=True)
    print(f"INVITE_LINK={link}", flush=True)
    logger.info("Listening at: %s", link)
    try:
        import qrcode

        img = qrcode.make(link)
        qr_path = DATA_DIR / "invite-qr.png"
        qr_path.parent.mkdir(parents=True, exist_ok=True)
        img.save(qr_path)
        logger.info("Invite QR saved to %s", qr_path)
    except Exception as exc:  # noqa: BLE001
        logger.debug("QR generation skipped: %s", exc)
    return link


# --------------------------------------------------------------------------- #
# Event handlers
# --------------------------------------------------------------------------- #

hooks = events.HookCollection()


@hooks.on(RawEvent)
def _on_raw(bot: Bot, accid: int, event) -> None:
    if isinstance(event, EventTypeSecurejoinInviterProgress):
        # Someone scanned the bot's invite link → greet them in a new chat.
        if event.progress == 1000:
            try:
                contact = bot.rpc.get_contact(accid, event.contact_id)
                if contact.is_bot:
                    return
                chat_id = bot.rpc.create_chat_by_contact_id(accid, event.contact_id)
                bot.rpc.send_msg(accid, chat_id, MessageData(text=HELP_TEXT))
                logger.info(
                    "New contact: %s — welcome sent", contact.address
                )
            except Exception as exc:  # noqa: BLE001
                logger.exception("securejoin welcome failed: %s", exc)


@hooks.on(events.NewMessage(is_info=True))
def _on_info(bot: Bot, accid: int, event) -> None:
    """Say hello when the bot is added to a group (system-message path)."""
    msg = event.msg
    try:
        if (
            msg.system_message_type == SystemMessageType.MEMBER_ADDED_TO_GROUP
            and msg.info_contact_id == int(SpecialContactId.SELF)
        ):
            chat = bot.rpc.get_basic_chat_info(accid, msg.chat_id)
            if chat.chat_type != ChatType.SINGLE and _mark_greeted(msg.chat_id):
                bot.rpc.send_msg(accid, msg.chat_id, MessageData(text=GROUP_GREETING))
                logger.info("Added to group id=%s — greeting sent", msg.chat_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("info-message hook failed: %s", exc)


def _send_command_reply(bot: Bot, accid: int, event, text: str) -> None:
    msg = event.msg
    if _single_chat(bot, accid, msg.chat_id):
        _markseen(bot, accid, msg.id)
    bot.rpc.send_msg(
        accid, msg.chat_id, MessageData(text=text, quoted_message_id=msg.id)
    )


@hooks.on(events.NewMessage(command="/help"))
@hooks.on(events.NewMessage(command="/start"))
def _cmd_help(bot: Bot, accid: int, event) -> None:
    _send_command_reply(bot, accid, event, HELP_TEXT)


@hooks.on(events.NewMessage(command="/link"))
def _cmd_link(bot: Bot, accid: int, event) -> None:
    link = bot.rpc.get_chat_securejoin_qr_code(accid, None)
    _send_command_reply(
        bot,
        accid,
        event,
        "🔗 Mi enlace de invitación (compártilo para agregarme a un grupo "
        "o para chatear conmigo):\n" + link,
    )


@hooks.on(events.NewMessage(command="/about"))
def _cmd_about(bot: Bot, accid: int, event) -> None:
    _send_command_reply(bot, accid, event, ABOUT_TEXT)


@hooks.on(events.NewMessage(is_info=False))
def on_msg(bot: Bot, accid: int, event) -> None:
    """Main handler: reply to links with a preview card image."""
    msg = event.msg
    if bot.has_command(event.command):
        return

    is_single = _single_chat(bot, accid, msg.chat_id)
    if is_single:
        _markseen(bot, accid, msg.id)

    # Cold start: ignore the backlog restored from backup/state so we never
    # spam old conversations. Fresh messages (after BOOT_TIME) are served.
    if COLD_START and (msg.timestamp or 0) < BOOT_TIME:
        logger.debug("Skipping backlog message id=%s", msg.id)
        return

    text = msg.text or ""
    url = extract_url(text)

    if not is_single:
        # Group chat: ignore old backlog (e.g. history synced on join), but
        # still serve real-time messages including those from run gaps.
        age = time.time() - (msg.timestamp or 0)
        if age > GROUP_MAX_AGE:
            logger.debug("Skipping old group message id=%s (%.0fs old)", msg.id, age)
            return
        # Greet once per group on the first live message (when no system
        # message about the join ever arrives, e.g. groups created on the fly).
        if _mark_greeted(msg.chat_id):
            if not url:
                bot.rpc.send_msg(
                    accid, msg.chat_id, MessageData(text=GROUP_GREETING)
                )
                logger.info("Joined group id=%s — greeting sent", msg.chat_id)
                return

    if not url:
        # Nudge for unknown slash-commands in DMs.
        if (
            text.startswith("/")
            and _single_chat(bot, accid, msg.chat_id)
        ):
            _reply(bot, accid, msg, "🤔 Comando no reconocido.\n\n" + HELP_TEXT)
        return

    if not _allow(msg.chat_id, url):
        logger.debug("Cooldown: ignored %s in chat %s", url, msg.chat_id)
        return
    if not _rate_ok():
        logger.warning("Rate limit reached — ignoring %s", url)
        return

    logger.info("Preview requested: %s (chat id=%s)", url, msg.chat_id)
    try:
        pv = fetch_preview(url)
        if not pv.ok:
            logger.warning("Fetch failed for %s: %s", url, pv.error)
            _reply(
                bot,
                accid,
                msg,
                "⚠️ No pude previsualizar ese enlace.\n"
                f"Detalle: {pv.error[:180]}",
            )
            return

        with tempfile.TemporaryDirectory() as tmp:
            if pv.image_is_direct:
                ext = pv.direct_ext or ".img"
                img_path = Path(tmp) / f"image{ext}"
                img_path.write_bytes(pv.image)
                viewtype = Viewtype.GIF if ext == ".gif" else Viewtype.IMAGE
                caption = f"\U0001F5BC {pv.domain.replace('www.', '')}"
                bot.rpc.send_msg(
                    accid,
                    msg.chat_id,
                    MessageData(
                        file=str(img_path),
                        viewtype=viewtype,
                        text=caption,
                        quoted_message_id=msg.id,
                    ),
                )
            else:
                card = make_card(pv, ICON_PATH, Path(tmp) / "preview.png")
                bot.rpc.send_msg(
                    accid,
                    msg.chat_id,
                    MessageData(
                        file=str(card),
                        viewtype=Viewtype.IMAGE,
                        text=build_caption(pv),
                        quoted_message_id=msg.id,
                    ),
                )
        logger.info("Preview sent for %s", pv.final_url)
    except Exception as exc:  # noqa: BLE001
        logger.exception("Preview failed for %s", url)
        try:
            _reply(bot, accid, msg, f"⚠️ Error al generar la vista previa: {exc}")
        except Exception:  # noqa: BLE001
            pass


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #


def _install_shutdown_handlers() -> None:
    def _handler(signum, _frame):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, _handler)
    signal.signal(signal.SIGINT, _handler)


def main() -> int:
    logging.basicConfig(
        level=getattr(logging, LOG_LEVEL, logging.INFO),
        format="%(asctime)s %(levelname)-7s %(message)s",
        datefmt="%H:%M:%S",
        stream=sys.stdout,
        force=True,
    )
    _install_shutdown_handlers()

    if RUN_SECONDS > 0:
        threading.Timer(
            RUN_SECONDS, lambda: os.kill(os.getpid(), signal.SIGTERM)
        ).start()
        logger.info("Auto-shutdown armed after %ss (GitHub Actions cycle)", RUN_SECONDS)

    accounts_dir = DATA_DIR / "accounts"
    accounts_dir.mkdir(parents=True, exist_ok=True)

    global COLD_START, GREETED_FILE
    GREETED_FILE = DATA_DIR / "greeted_chats.json"
    _greeted.update(_load_greeted())

    with IOTransport(accounts_dir=str(accounts_dir)) as transport:
        rpc = Rpc(transport)
        bot = Bot(rpc, hooks, logger)

        accids = rpc.get_all_account_ids()
        if accids:
            accid = accids[0]
            if rpc.is_configured(accid):
                logger.info("Warm start: reusing account state in %s", DATA_DIR)
            else:
                COLD_START = _configure_account(rpc, accid)
        else:
            accid = rpc.add_account()
            COLD_START = _configure_account(rpc, accid)

        _ensure_profile(rpc, accid)
        addr = rpc.get_config(accid, "configured_addr")
        _print_invite(rpc, accid)
        logger.info(
            "Bot ready — address=%s cold_start=%s data_dir=%s",
            addr,
            COLD_START,
            DATA_DIR,
        )

        try:
            bot.run_until(lambda _event: False, accid)
        except (SystemExit, KeyboardInterrupt):
            logger.info("Shutdown signal received — saving state and exiting.")
        except Exception as exc:  # noqa: BLE001
            logger.exception("Event loop crashed: %s", exc)
            return 1

    logger.info("Stopped cleanly.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
