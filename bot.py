import asyncio
import json
import os
import re
import time
import threading
from pathlib import Path
from telegram import Update, ReplyKeyboardMarkup, KeyboardButton
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    ContextTypes,
    filters,
)
from RuN____Me import app as flask_app, manager, ACCOUNTS_FILE

# ================= CONFIGURATION =================
BOT_TOKEN = "9117150260:AAFJ4YHI2bt_1Y2rDWvdyn6ZZvsca_2wiDc"
OWNER_ID = 8590714243  # Your main Telegram User ID (Owner)
ADMINS_FILE = Path(__file__).resolve().parent / "admins.json"

USER_STATE = {}
SESSION_START_TIME = 0.0


# ================= ADMIN & STORAGE HELPERS =================

def load_admins() -> set:
    admins = {OWNER_ID}
    if ADMINS_FILE.exists():
        try:
            data = json.loads(ADMINS_FILE.read_text(encoding="utf-8"))
            if isinstance(data, list):
                admins.update(int(x) for x in data if str(x).isdigit())
        except Exception:
            pass
    return admins


def save_admins(admins: set):
    admins.add(OWNER_ID)
    ADMINS_FILE.write_text(json.dumps(sorted(list(admins)), indent=2), encoding="utf-8")


def is_admin(update: Update) -> bool:
    u = update.effective_user
    return bool(u and u.id in load_admins())


def read_accounts() -> list:
    if not ACCOUNTS_FILE.exists():
        return []
    try:
        data = json.loads(ACCOUNTS_FILE.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return data
        if isinstance(data, dict):
            return [{"uid": str(k), "password": str(v)} for k, v in data.items()]
    except Exception:
        pass
    return []


def get_accounts_count() -> int:
    return len(read_accounts())


def parse_accounts(text: str) -> list:
    accounts = []
    seen = set()

    def add_pair(uid, pw):
        u, p = str(uid).strip(), str(pw).strip()
        if u and p and u not in seen:
            seen.add(u)
            accounts.append({"uid": u, "password": p})

    try:
        parsed = json.loads(text)
        if isinstance(parsed, list):
            for item in parsed:
                if isinstance(item, dict) and "uid" in item and "password" in item:
                    add_pair(item["uid"], item["password"])
            if accounts:
                return accounts
        elif isinstance(parsed, dict):
            if "uid" in parsed and "password" in parsed:
                add_pair(parsed["uid"], parsed["password"])
                return accounts
            for k, v in parsed.items():
                if str(k).isdigit() and isinstance(v, str):
                    add_pair(k, v)
            if accounts:
                return accounts
    except Exception:
        pass

    for line in text.splitlines():
        m = re.match(r"^(\d{6,15})\s*[:|\-\s,]\s*(\S+)$", line.strip())
        if m:
            add_pair(m.group(1), m.group(2))
    return accounts


def append_accounts(new_items: list) -> tuple[int, int, int]:
    """Appends/merges new accounts into existing accounts.json without deleting old ones"""
    existing_list = read_accounts()
    acc_map = {}
    for item in existing_list:
        if isinstance(item, dict) and "uid" in item and "password" in item:
            acc_map[str(item["uid"]).strip()] = item

    added = 0
    updated = 0
    for item in new_items:
        uid = str(item["uid"]).strip()
        pw = str(item["password"]).strip()
        if not uid or not pw:
            continue
        if uid in acc_map:
            acc_map[uid]["password"] = pw
            updated += 1
        else:
            acc_map[uid] = {"uid": uid, "password": pw}
            added += 1

    ACCOUNTS_FILE.write_text(
        json.dumps(list(acc_map.values()), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return added, updated, len(acc_map)


# ================= PREMIUM KEYBOARD UI =================

def get_main_keyboard() -> ReplyKeyboardMarkup:
    st = manager.status()
    acc_count = get_accounts_count()

    primary_btn = "🛑 Stop Session" if st["running"] else "🚀 Start Craftland"

    keyboard = [
        [KeyboardButton(primary_btn), KeyboardButton("➕ Add Accounts")],
        [KeyboardButton(f"📦 Loaded ({acc_count})"), KeyboardButton("🗑️ Clear Accounts")],
        [KeyboardButton("📊 System Status"), KeyboardButton("👥 Admin List")],
        [KeyboardButton("➕ Add Admin"), KeyboardButton("➖ Remove Admin")],
        [KeyboardButton("ℹ️ How to Use")],
    ]
    return ReplyKeyboardMarkup(keyboard, resize_keyboard=True)


# ================= LIVE PROGRESS UPDATER =================

async def live_progress_task(bot, chat_id: int, message_id: int):
    while True:
        await asyncio.sleep(5)
        st = manager.status()
        done = st["total_done"]
        target = st["target"] or 1
        pct = min(100, int((done / target) * 100))
        elapsed = int(time.time() - SESSION_START_TIME) if SESSION_START_TIME else 0

        latest_uid = "Syncing..."
        for line in reversed(st["logs"]):
            m = re.search(r"\b(\d{8,12})\b", line)
            if m:
                latest_uid = m.group(1)
                break

        if not st["running"]:
            status_header = "✅ **CRAFTLAND SESSION COMPLETED**" if done >= target else "🛑 **CRAFTLAND SESSION STOPPED**"
            text = (
                f"{status_header}\n\n"
                f"🗺️ **Map Code:** `{st['map_code'] or 'N/A'}`\n"
                f"📊 **Final Progress:** `{done}/{target} ({pct}%)`\n"
                f"🆔 **Latest UID:** `{latest_uid}`\n"
                f"⏱️ **Elapsed Time:** `{elapsed}s`"
            )
            try:
                await bot.edit_message_text(
                    chat_id=chat_id,
                    message_id=message_id,
                    text=text,
                    parse_mode="Markdown",
                )
            except Exception:
                pass
            break

        text = (
            f"⚡ **RUNNING CRAFTLAND SESSION**\n\n"
            f"🗺️ **Map Code:** `{st['map_code']}`\n"
            f"📊 **Progress:** `{done}/{target} ({pct}%)`\n"
            f"🆔 **Latest UID:** `{latest_uid}`\n"
            f"⏱️ **Elapsed Time:** `{elapsed}s`"
        )
        try:
            await bot.edit_message_text(
                chat_id=chat_id,
                message_id=message_id,
                text=text,
                parse_mode="Markdown",
            )
        except Exception:
            pass


# ================= COMMAND & BUTTON HANDLERS =================

async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return
    USER_STATE.pop(update.effective_user.id, None)
    st = manager.status()
    acc_total = get_accounts_count()

    await update.message.reply_text(
        f"⚡ **RISHUX CRAFTLAND CONTROL PANEL**\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"📦 **Accounts Loaded:** `{acc_total}`\n"
        f"📡 **Engine Status:** {'🟢 ONLINE (RUNNING)' if st['running'] else '⚪ STANDBY (IDLE)'}\n"
        f"🏆 **Matches Completed:** `{st['total_done']} / {st['target']}`\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"Select an option from the control panel below:",
        reply_markup=get_main_keyboard(),
        parse_mode="Markdown",
    )


async def handle_document(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return
    uid = update.effective_user.id

    doc = update.message.document
    if not doc:
        return

    file = await context.bot.get_file(doc.file_id)
    text = (await file.download_as_bytearray()).decode("utf-8", errors="ignore")
    new_accounts = parse_accounts(text)

    if not new_accounts:
        await update.message.reply_text(
            "❌ **Invalid File:** No valid `uid:password` records found.",
            reply_markup=get_main_keyboard(),
            parse_mode="Markdown",
        )
        return

    USER_STATE.pop(uid, None)
    added, updated, total = append_accounts(new_accounts)

    await update.message.reply_text(
        f"✅ **ACCOUNTS MERGED SUCCESSFULLY**\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"➕ **Newly Added:** `{added} IDs`\n"
        f"🔄 **Updated:** `{updated} IDs`\n"
        f"📦 **Total Loaded:** `{total} IDs`\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"Send more files anytime to keep adding, or tap **🚀 Start Craftland**.",
        reply_markup=get_main_keyboard(),
        parse_mode="Markdown",
    )


async def message_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    global SESSION_START_TIME
    if not is_admin(update):
        return

    user_id = update.effective_user.id
    text = (update.message.text or "").strip()
    state = USER_STATE.get(user_id)

    # ---- 1. KEYBOARD BUTTON ACTIONS ----
    if text == "🚀 Start Craftland":
        if manager.running:
            await update.message.reply_text("⚠️ Session is already active.", reply_markup=get_main_keyboard())
            return
        if get_accounts_count() == 0:
            await update.message.reply_text("❌ **No Accounts Loaded!** Tap **➕ Add Accounts** first.", reply_markup=get_main_keyboard(), parse_mode="Markdown")
            return
        USER_STATE[user_id] = "WAIT_MAP"
        await update.message.reply_text(
            "🗺️ **ENTER CRAFTLAND MAP CODE**\n\n"
            "Send your 36-character Map Code below:\n"
            "*(Optional: Add target count after space, e.g. `CODE 1000`)*",
            parse_mode="Markdown",
        )
        return

    if text == "🛑 Stop Session":
        USER_STATE.pop(user_id, None)
        res = manager.stop()
        msg = "🛑 **Session Terminated Successfully.**" if res.get("ok") else f"⚠️ {res.get('error')}"
        await update.message.reply_text(msg, reply_markup=get_main_keyboard(), parse_mode="Markdown")
        return

    if text == "➕ Add Accounts":
        USER_STATE[user_id] = "WAIT_UPLOAD"
        await update.message.reply_text(
            "➕ **ADD GUEST ACCOUNTS**\n\n"
            "Send your `.json` / `.txt` files or paste `uid:password` text.\n"
            "*(All new accounts will be appended to your existing list)*",
            parse_mode="Markdown",
        )
        return

    if text == "🗑️ Clear Accounts":
        if manager.running:
            await update.message.reply_text(
                "⚠️ **Action Blocked:** Stop the active session before deleting accounts.",
                reply_markup=get_main_keyboard(),
                parse_mode="Markdown",
            )
            return
        USER_STATE.pop(user_id, None)
        if ACCOUNTS_FILE.exists():
            ACCOUNTS_FILE.unlink()
        ACCOUNTS_FILE.write_text("[]", encoding="utf-8")
        await update.message.reply_text(
            "🗑️ **ALL ACCOUNTS DELETED**\n"
            "━━━━━━━━━━━━━━━━━━━━━━\n"
            "📦 **Total Loaded:** `0 IDs`\n"
            "Database is now completely clean.",
            reply_markup=get_main_keyboard(),
            parse_mode="Markdown",
        )
        return

    if text.startswith("📦 Loaded"):
        accs = read_accounts()
        total = len(accs)
        preview = "\n".join(f"• `{a.get('uid')}`" for a in accs[:10]) or "No accounts available."
        more = f"\n*...and {total - 10} more accounts*" if total > 10 else ""
        await update.message.reply_text(
            f"📦 **LOADED ACCOUNTS ({total} IDs)**\n\n{preview}{more}",
            reply_markup=get_main_keyboard(),
            parse_mode="Markdown",
        )
        return

    if text == "📊 System Status":
        st = manager.status()
        acc_total = get_accounts_count()
        done = st["total_done"]
        target = st["target"] or 1000
        pct = min(100, int((done / target) * 100))
        elapsed = int(time.time() - SESSION_START_TIME) if (st["running"] and SESSION_START_TIME) else 0
        recent_logs = "\n".join(st["logs"][-5:]) or "No active logs."

        await update.message.reply_text(
            f"📊 **SYSTEM TELEMETRY & STATUS**\n"
            f"━━━━━━━━━━━━━━━━━━━━━━\n"
            f"📡 **State:** {'🟢 RUNNING' if st['running'] else '🔴 IDLE'}\n"
            f"📦 **Accounts Loaded:** `{acc_total}`\n"
            f"🗺️ **Active Map:** `{st['map_code'] or 'None'}`\n"
            f"🏆 **Progress:** `{done}/{target} ({pct}%)`\n"
            f"⏱️ **Uptime:** `{elapsed}s`\n"
            f"━━━━━━━━━━━━━━━━━━━━━━\n"
            f"📜 **Recent Logs:**\n```\n{recent_logs}\n```",
            reply_markup=get_main_keyboard(),
            parse_mode="Markdown",
        )
        return

    if text == "👥 Admin List":
        admins = sorted(list(load_admins()))
        admin_lines = "\n".join(
            f"• `{aid}` {'👑 (Owner)' if aid == OWNER_ID else ''}" for aid in admins
        )
        await update.message.reply_text(
            f"👥 **AUTHORIZED ADMINS ({len(admins)})**\n\n{admin_lines}",
            reply_markup=get_main_keyboard(),
            parse_mode="Markdown",
        )
        return

    if text == "➕ Add Admin":
        if user_id != OWNER_ID:
            await update.message.reply_text("⛔ **Access Denied:** Only the Owner can manage admins.", parse_mode="Markdown")
            return
        USER_STATE[user_id] = "WAIT_ADD_ADMIN"
        await update.message.reply_text("🆔 Enter the **Telegram User ID** to grant admin access:", parse_mode="Markdown")
        return

    if text == "➖ Remove Admin":
        if user_id != OWNER_ID:
            await update.message.reply_text("⛔ **Access Denied:** Only the Owner can manage admins.", parse_mode="Markdown")
            return
        USER_STATE[user_id] = "WAIT_REM_ADMIN"
        await update.message.reply_text("🆔 Enter the **Telegram User ID** to revoke admin access:", parse_mode="Markdown")
        return

    if text == "ℹ️ How to Use":
        await update.message.reply_text(
            "ℹ️ **QUICK OPERATION GUIDE**\n"
            "━━━━━━━━━━━━━━━━━━━━━━\n"
            "1️⃣ Tap **➕ Add Accounts** and send `.json`/`.txt` files or `uid:password` text — they keep adding up.\n"
            "2️⃣ Tap **🗑️ Clear Accounts** anytime to wipe all saved IDs.\n"
            "3️⃣ Tap **🚀 Start Craftland** and send your 36-character Map Code.\n"
            "4️⃣ Track real-time progress or tap **🛑 Stop Session** anytime.",
            reply_markup=get_main_keyboard(),
            parse_mode="Markdown",
        )
        return

    # ---- 2. CONVERSATION STATES ----
    if state == "WAIT_MAP":
        parts = text.split()
        map_code = re.sub(r"(?i)^#?FREEFIRE", "", parts[0]).split("/")[0].strip()
        target = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 1000
        USER_STATE.pop(user_id, None)

        res = manager.start(map_code, target)
        if res.get("ok"):
            SESSION_START_TIME = time.time()

            await update.message.reply_text(
                f"⚡ **Starting Craftland Session ({target} Matches)...**",
                reply_markup=get_main_keyboard(),
                parse_mode="Markdown",
            )
            progress_msg = await update.message.reply_text(
                f"⚡ **RUNNING CRAFTLAND SESSION**\n\n"
                f"🗺️ **Map Code:** `{map_code}`\n"
                f"📊 **Progress:** `0/{target} (0%)`\n"
                f"🆔 **Latest UID:** `Initializing...`\n"
                f"⏱️ **Elapsed Time:** `0s`",
                parse_mode="Markdown",
            )
            asyncio.create_task(
                live_progress_task(context.bot, update.effective_chat.id, progress_msg.message_id)
            )
        else:
            await update.message.reply_text(f"❌ **Error:** {res.get('error')}", reply_markup=get_main_keyboard(), parse_mode="Markdown")
        return

    if state == "WAIT_ADD_ADMIN":
        USER_STATE.pop(user_id, None)
        if not text.isdigit():
            await update.message.reply_text("❌ Invalid User ID. Must be numeric.", reply_markup=get_main_keyboard())
            return
        admins = load_admins()
        admins.add(int(text))
        save_admins(admins)
        await update.message.reply_text(f"✅ User `{text}` added as Admin.", reply_markup=get_main_keyboard(), parse_mode="Markdown")
        return

    if state == "WAIT_REM_ADMIN":
        USER_STATE.pop(user_id, None)
        if not text.isdigit() or int(text) == OWNER_ID:
            await update.message.reply_text("❌ Cannot remove Owner or invalid ID.", reply_markup=get_main_keyboard())
            return
        admins = load_admins()
        admins.discard(int(text))
        save_admins(admins)
        await update.message.reply_text(f"🗑️ User `{text}` removed from Admins.", reply_markup=get_main_keyboard(), parse_mode="Markdown")
        return

    # Direct paste of uid:password text (Appends to existing list)
    if state == "WAIT_UPLOAD" or re.match(r"^\d{6,15}\s*[:|\-\s,]\s*\S+", text):
        new_accounts = parse_accounts(text)
        if not new_accounts:
            await update.message.reply_text("❌ Invalid format. Send a `.json` file or `uid:password`.", reply_markup=get_main_keyboard(), parse_mode="Markdown")
            return
        USER_STATE.pop(user_id, None)
        added, updated, total = append_accounts(new_accounts)
        await update.message.reply_text(
            f"✅ **Accounts Added:** `+{added}` new | `~{updated}` updated\n"
            f"📦 **Total Loaded:** `{total} IDs`",
            reply_markup=get_main_keyboard(),
            parse_mode="Markdown",
        )


if __name__ == "__main__":
    save_admins(load_admins())
    port = int(os.getenv("PORT", "5000"))
    threading.Thread(
        target=lambda: flask_app.run(host="0.0.0.0", port=port, use_reloader=False),
        daemon=True,
    ).start()

    tg_app = Application.builder().token(BOT_TOKEN).build()
    tg_app.add_handler(CommandHandler("start", start_cmd))
    tg_app.add_handler(MessageHandler(filters.Document.ALL, handle_document))
    tg_app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, message_handler))

    print(f"Premium Craftland Control Bot & Web Dashboard Running on port {port}...")
    tg_app.run_polling()
