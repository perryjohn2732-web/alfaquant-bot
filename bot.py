import os
import io
import json
import time
import random
import asyncio
import sqlite3
import logging
import html
from decimal import Decimal
import aiohttp
from cryptography.fernet import Fernet
from web3 import Web3
from eth_account import Account
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("AlfaQuantBot")

# ================= CONFIGURATION =================
BOT_TOKEN = os.getenv("BOT_TOKEN", "")
OWNER_ID = int(os.getenv("OWNER_ID", "0"))
QUANT_CA = Web3.to_checksum_address(
    os.getenv("QUANT_CA", "0x397397895FAC99De11F5893bc46E32324D313D92")
)
BSC_RPC_URL = os.getenv("BSC_RPC_URL", "https://bsc-dataseed.binance.org/")
MASTER_KEY = os.getenv("MASTER_KEY", Fernet.generate_key().decode()).encode()
cipher = Fernet(MASTER_KEY)

# BNB Chain Mainnet Constants
WBNB_ADDRESS = Web3.to_checksum_address("0xbb4CdB9CBd36B01bD1cBaEBF2De08d9173bc095c")
PANCAKE_V2_ROUTER = Web3.to_checksum_address("0x10ED43C718714eb63d5aa57b78b54704e256024e")
MAX_WALLETS = 1000
DB_PATH = "alfaquant_vault.db"

w3 = Web3(Web3.HTTPProvider(BSC_RPC_URL))

ROUTER_ABI = json.loads("""[
    {"inputs":[{"internalType":"uint256","name":"amountOutMin","type":"uint256"},{"internalType":"address[]","name":"path","type":"address[]"},{"internalType":"address","name":"to","type":"address"},{"internalType":"uint256","name":"deadline","type":"uint256"}],"name":"swapExactETHForTokensSupportingFeeOnTransferTokens","outputs":[],"stateMutability":"payable","type":"function"},
    {"inputs":[{"internalType":"uint256","name":"amountIn","type":"uint256"},{"internalType":"uint256","name":"amountOutMin","type":"uint256"},{"internalType":"address[]","name":"path","type":"address[]"},{"internalType":"address","name":"to","type":"address"},{"internalType":"uint256","name":"deadline","type":"uint256"}],"name":"swapExactTokensForETHSupportingFeeOnTransferTokens","outputs":[],"stateMutability":"nonpayable","type":"function"}
]""")

ERC20_ABI = json.loads("""[
    {"constant":true,"inputs":[{"name":"_owner","type":"address"}],"name":"balanceOf","outputs":[{"name":"balance","type":"uint256"}],"type":"function"},
    {"constant":true,"inputs":[],"name":"decimals","outputs":[{"name":"","type":"uint8"}],"type":"function"},
    {"constant":true,"inputs":[],"name":"symbol","outputs":[{"name":"","type":"string"}],"type":"function"},
    {"constant":false,"inputs":[{"name":"_spender","type":"address"},{"name":"_value","type":"uint256"}],"name":"approve","outputs":[{"name":"","type":"bool"}],"type":"function"},
    {"constant":true,"inputs":[{"name":"_owner","type":"address"},{"name":"_spender","type":"address"}],"name":"allowance","outputs":[{"name":"","type":"uint256"}],"type":"function"},
    {"anonymous":false,"inputs":[{"indexed":true,"name":"from","type":"address"},{"indexed":true,"name":"to","type":"address"},{"indexed":false,"name":"value","type":"uint256"}],"name":"Transfer","type":"event"}
]""")

router_contract = w3.eth.contract(address=PANCAKE_V2_ROUTER, abi=ROUTER_ABI)
token_contract = w3.eth.contract(address=QUANT_CA, abi=ERC20_ABI)

# ================= BILINGUAL ENGINE (EN / TR) =================
STRINGS = {
    "en": {
        "unauthorized": "⛔ <b>Access Denied</b>\n<i>Restricted to the verified AlfaQuant AI founder.</i>",
        "paused_warn": "🛑 <b>Emergency Pause Active</b>\nResume operations in <b>Security &amp; Keys</b> before trading.",
        "welcome": (
            "⚡ <b>ALFAQUANT AI</b>  <code>BNB MAINNET</code>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "• <b>Token:</b> <code>$QUANT</code> · <code>{ca}</code>\n"
            "• <b>Vault:</b> <code>{count} / 1000</code> wallets\n"
            "• <b>Engine:</b> <code>{status}</code> · <b>Alerts:</b> <code>{monitor}</code>\n"
            "• <b>Locale:</b> English 🇬🇧\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "<i>Select a module below:</i>"
        ),
        "btn_wallets": "👛 Wallets ({count}/1000)",
        "btn_trade": "⚡ Buy / Sell",
        "btn_intel": "🧠 Market Intel",
        "btn_monitor": "📡 Alerts: {status}",
        "btn_security": "🔐 Security",
        "btn_lang": "🌐 EN / TR",
        "btn_back": "⬅️ Dashboard",
        "wallet_menu": (
            "👛 <b>MULTI-WALLET VAULT</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "• <b>Active Wallets:</b> <code>{count} / 1000</code>\n"
            "• <b>Master (#1):</b> <code>{master}</code>\n"
            "• <b>Master BNB:</b> <code>{bnb:.4f} BNB</code>\n"
            "• <b>Master $QUANT:</b> <code>{qbal:,.2f}</code>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "<i>Fund Wallet #1 with BNB for batch runs.</i>"
        ),
        "btn_gen_10": "➕ +10",
        "btn_gen_50": "➕ +50",
        "btn_gen_200": "➕ +200",
        "btn_disperse": "💸 Disperse BNB",
        "btn_sweep": "🧹 Sweep to Master",
        "gen_done": "✅ Added <b>{added}</b> encrypted wallets.\nVault total: <b>{total} / 1000</b>.",
        "gen_limit": "⚠️ Vault is already at the <b>1,000</b> wallet maximum.",
        "ask_disperse": (
            "💸 <b>Manual BNB Disperse</b>\n"
            "Send: <code>&lt;bnb_each&gt; &lt;wallet_count&gt;</code>\n"
            "Example: <code>0.005 20</code>"
        ),
        "trade_menu": (
            "⚡ <b>SELECTIVE EXECUTION ($QUANT)</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "• <b>Auto-Fund:</b> Splits BNB from Wallet #1 before buying\n"
            "• <b>Selective Exit:</b> Sell from any subset of holders\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "<i>Choose an execution mode:</i>"
        ),
        "btn_batch_buy": "🟢 Selective Buy",
        "btn_batch_sell": "🔴 Selective Sell",
        "ask_buy": (
            "🟢 <b>Selective Multi-Wallet Buy</b>\n"
            "Send: <code>&lt;wallets&gt; &lt;total_amount&gt;</code>\n\n"
            "• BNB: <code>5 0.05</code> (0.05 BNB across 5 wallets)\n"
            "• USD: <code>5 $15</code> ($15 worth of BNB across 5 wallets)"
        ),
        "ask_sell": (
            "🔴 <b>Selective Multi-Wallet Sell</b>\n"
            "Send: <code>&lt;wallets&gt; &lt;sell_percent&gt;</code>\n\n"
            "• Example: <code>10 100</code> (sells 100% from 10 holding wallets)"
        ),
        "confirm_buy": (
            "🛡️ <b>CONFIRM BUY ORDER</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "• <b>Wallets:</b> <code>{count}</code>\n"
            "• <b>Total:</b> <code>{total_bnb:.5f} BNB</code> (~<code>${usd:.2f}</code>)\n"
            "• <b>Per Wallet:</b> <code>{each_bnb:.5f} BNB</code>\n"
            "• <b>Pacing:</b> Randomized delays\n"
            "━━━━━━━━━━━━━━━━━━━━"
        ),
        "confirm_sell": (
            "🛡️ <b>CONFIRM SELL ORDER</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "• <b>Wallets:</b> Up to <code>{count}</code> holders\n"
            "• <b>Sell Share:</b> <code>{pct}%</code> $QUANT per wallet\n"
            "• <b>Pacing:</b> Randomized delays\n"
            "━━━━━━━━━━━━━━━━━━━━"
        ),
        "btn_approve": "✅ Execute",
        "btn_cancel": "❌ Cancel",
        "exec_start": "⏳ Running across <b>{count}</b> wallets...",
        "exec_done": (
            "✅ <b>EXECUTION COMPLETE</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "• <b>Success:</b> <code>{ok}/{total}</code>\n"
            "• <b>Skipped/Failed:</b> <code>{fail}</code>\n"
            "• <b>Latest Tx:</b> <a href=\"https://bscscan.com/tx/{tx}\">View on BscScan</a>"
        ),
        "intel_loading": "🧠 Pulling live <code>$QUANT</code> pool &amp; flow data...",
        "intel_report": (
            "🧠 <b>ALFAQUANT MARKET INTEL</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "• <b>Price:</b> <code>${price}</code>\n"
            "• <b>MCap / FDV:</b> <code>${mcap:,.0f}</code>\n"
            "• <b>Liquidity:</b> <code>${liq:,.2f}</code>\n"
            "• <b>Vol (24h / 1h):</b> <code>${vol24:,.2f}</code> / <code>${vol1:,.2f}</code>\n"
            "• <b>Txns (24h):</b> <code>{buys}B</code> · <code>{sells}S</code>\n"
            "• <b>Change (1h / 24h):</b> <code>{chg1}%</code> / <code>{chg24}%</code>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "<b>Assessment</b>\n{assessment}"
        ),
        "security_menu": (
            "🔐 <b>SECURITY &amp; CUSTODY</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "• <b>Cipher:</b> AES-256 (Fernet)\n"
            "• <b>Founder ID:</b> <code>{owner}</code>\n"
            "• <b>Engine State:</b> <code>{status}</code>\n"
            "━━━━━━━━━━━━━━━━━━━━"
        ),
        "btn_pause": "🛑 Toggle Pause",
        "btn_export": "📥 Export Keys (JSON)",
        "export_warn": "🔐 <b>Founder Key Backup</b> — Store offline and delete this message.",
        "alert_tx": (
            "📡 <b>$QUANT TRANSFER ALERT</b>\n"
            "• <b>Side:</b> {kind}\n"
            "• <b>Amount:</b> <code>{amount:,.2f} $QUANT</code>\n"
            "• <b>Wallet:</b> <code>{wallet}</code>\n"
            "• <b>Tx:</b> <a href=\"https://bscscan.com/tx/{tx}\">BscScan</a>"
        ),
    },
    "tr": {
        "unauthorized": "⛔ <b>Erişim Reddedildi</b>\n<i>Yalnızca doğrulanmış AlfaQuant AI kurucusuna özeldir.</i>",
        "paused_warn": "🛑 <b>Acil Durdurma Aktif</b>\nİşlem öncesi <b>Güvenlik</b> menüsünden sistemi açın.",
        "welcome": (
            "⚡ <b>ALFAQUANT AI</b>  <code>BNB MAINNET</code>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "• <b>Token:</b> <code>$QUANT</code> · <code>{ca}</code>\n"
            "• <b>Kasa:</b> <code>{count} / 1000</code> cüzdan\n"
            "• <b>Motor:</b> <code>{status}</code> · <b>Uyarı:</b> <code>{monitor}</code>\n"
            "• <b>Dil:</b> Türkçe 🇹🇷\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "<i>Bir modül seçin:</i>"
        ),
        "btn_wallets": "👛 Cüzdanlar ({count}/1000)",
        "btn_trade": "⚡ Alım / Satım",
        "btn_intel": "🧠 Piyasa Analizi",
        "btn_monitor": "📡 Uyarı: {status}",
        "btn_security": "🔐 Güvenlik",
        "btn_lang": "🌐 EN / TR",
        "btn_back": "⬅️ Ana Panel",
        "wallet_menu": (
            "👛 <b>ÇOKLU CÜZDAN KASASI</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "• <b>Aktif Cüzdan:</b> <code>{count} / 1000</code>\n"
            "• <b>Ana (#1):</b> <code>{master}</code>\n"
            "• <b>Ana BNB:</b> <code>{bnb:.4f} BNB</code>\n"
            "• <b>Ana $QUANT:</b> <code>{qbal:,.2f}</code>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "<i>Toplu işlemler için Cüzdan #1'e BNB yükleyin.</i>"
        ),
        "btn_gen_10": "➕ +10",
        "btn_gen_50": "➕ +50",
        "btn_gen_200": "➕ +200",
        "btn_disperse": "💸 BNB Dağıt",
        "btn_sweep": "🧹 Ana Cüzdana Topla",
        "gen_done": "✅ <b>{added}</b> şifreli cüzdan eklendi.\nToplam: <b>{total} / 1000</b>.",
        "gen_limit": "⚠️ Maksimum <b>1.000</b> cüzdan sınırına ulaşıldı.",
        "ask_disperse": (
            "💸 <b>Manuel BNB Dağıtım</b>\n"
            "Gönderin: <code>&lt;cüzdan_başı_bnb&gt; &lt;adet&gt;</code>\n"
            "Örnek: <code>0.005 20</code>"
        ),
        "trade_menu": (
            "⚡ <b>SEÇİMLİ İŞLEM ($QUANT)</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "• <b>Oto-Fonlama:</b> Alım öncesi #1'den BNB böler\n"
            "• <b>Seçimli Satış:</b> Seçili cüzdanlardan satış yapar\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "<i>İşlem türü seçin:</i>"
        ),
        "btn_batch_buy": "🟢 Seçimli Al",
        "btn_batch_sell": "🔴 Seçimli Sat",
        "ask_buy": (
            "🟢 <b>Seçimli Çoklu Alım</b>\n"
            "Gönderin: <code>&lt;cüzdan&gt; &lt;toplam&gt;</code>\n\n"
            "• BNB: <code>5 0.05</code> (5 cüzdana 0.05 BNB)\n"
            "• USD: <code>5 $15</code> (5 cüzdana 15$ karşılığı BNB)"
        ),
        "ask_sell": (
            "🔴 <b>Seçimli Çoklu Satış</b>\n"
            "Gönderin: <code>&lt;cüzdan&gt; &lt;yüzde&gt;</code>\n\n"
            "• Örnek: <code>10 100</code> (10 bakiyeli cüzdandan %100 satış)"
        ),
        "confirm_buy": (
            "🛡️ <b>ALIM ONAYI</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "• <b>Cüzdan:</b> <code>{count}</code>\n"
            "• <b>Toplam:</b> <code>{total_bnb:.5f} BNB</code> (~<code>${usd:.2f}</code>)\n"
            "• <b>Cüzdan Başı:</b> <code>{each_bnb:.5f} BNB</code>\n"
            "• <b>Hız:</b> Rastgele gecikmeli\n"
            "━━━━━━━━━━━━━━━━━━━━"
        ),
        "confirm_sell": (
            "🛡️ <b>SATIŞ ONAYI</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "• <b>Cüzdan:</b> En fazla <code>{count}</code> bakiyeli cüzdan\n"
            "• <b>Satış Oranı:</b> Cüzdan başı <code>%{pct}</code> $QUANT\n"
            "• <b>Hız:</b> Rastgele gecikmeli\n"
            "━━━━━━━━━━━━━━━━━━━━"
        ),
        "btn_approve": "✅ Onayla",
        "btn_cancel": "❌ İptal",
        "exec_start": "⏳ <b>{count}</b> cüzdan üzerinde çalıştırılıyor...",
        "exec_done": (
            "✅ <b>İŞLEM TAMAMLANDI</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "• <b>Başarılı:</b> <code>{ok}/{total}</code>\n"
            "• <b>Atlanan/Hata:</b> <code>{fail}</code>\n"
            "• <b>Son İşlem:</b> <a href=\"https://bscscan.com/tx/{tx}\">BscScan'de Gör</a>"
        ),
        "intel_loading": "🧠 Canlı <code>$QUANT</code> likidite ve işlem verileri çekiliyor...",
        "intel_report": (
            "🧠 <b>ALFAQUANT PİYASA ANALİZİ</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "• <b>Fiyat:</b> <code>${price}</code>\n"
            "• <b>MCap / FDV:</b> <code>${mcap:,.0f}</code>\n"
            "• <b>Likidite:</b> <code>${liq:,.2f}</code>\n"
            "• <b>Hacim (24s / 1s):</b> <code>${vol24:,.2f}</code> / <code>${vol1:,.2f}</code>\n"
            "• <b>İşlem (24s):</b> <code>{buys}A</code> · <code>{sells}S</code>\n"
            "• <b>Değişim (1s / 24s):</b> <code>{chg1}%</code> / <code>{chg24}%</code>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "<b>Değerlendirme</b>\n{assessment}"
        ),
        "security_menu": (
            "🔐 <b>GÜVENLİK VE KONTROL</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "• <b>Şifreleme:</b> AES-256 (Fernet)\n"
            "• <b>Kurucu ID:</b> <code>{owner}</code>\n"
            "• <b>Motor Durumu:</b> <code>{status}</code>\n"
            "━━━━━━━━━━━━━━━━━━━━"
        ),
        "btn_pause": "🛑 Durdur / Aç",
        "btn_export": "📥 Anahtarları İndir (JSON)",
        "export_warn": "🔐 <b>Kurucu Yedeği</b> — Çevrimdışı saklayın ve mesajı silin.",
        "alert_tx": (
            "📡 <b>$QUANT TRANSFER UYARISI</b>\n"
            "• <b>Yön:</b> {kind}\n"
            "• <b>Miktar:</b> <code>{amount:,.2f} $QUANT</code>\n"
            "• <b>Cüzdan:</b> <code>{wallet}</code>\n"
            "• <b>İşlem:</b> <a href=\"https://bscscan.com/tx/{tx}\">BscScan</a>"
        ),
    },
}


# ================= DATABASE & VAULT =================
def init_db():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute(
        """CREATE TABLE IF NOT EXISTS wallets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            address TEXT UNIQUE NOT NULL,
            enc_key TEXT NOT NULL,
            created_at INTEGER NOT NULL
        )"""
    )
    c.execute(
        """CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )"""
    )
    c.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('lang', 'en')")
    c.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('monitor', 'ON')")
    c.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('paused', 'ACTIVE')")
    conn.commit()
    conn.close()


def get_setting(key: str, default: str = "") -> str:
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT value FROM settings WHERE key = ?", (key,))
    row = c.fetchone()
    conn.close()
    return row[0] if row else default


def set_setting(key: str, value: str):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("REPLACE INTO settings (key, value) VALUES (?, ?)", (key, value))
    conn.commit()
    conn.close()


def get_wallet_count() -> int:
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT COUNT(*) FROM wallets")
    count = c.fetchone()[0]
    conn.close()
    return count


def get_wallets(limit: int = 1000, offset: int = 0):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute(
        "SELECT id, address, enc_key FROM wallets ORDER BY id ASC LIMIT ? OFFSET ?",
        (limit, offset),
    )
    rows = c.fetchall()
    conn.close()
    return [
        (r[0], r[1], cipher.decrypt(r[2].encode()).decode())
        for r in rows
    ]


def generate_wallets(count: int) -> int:
    current = get_wallet_count()
    allowed = min(count, MAX_WALLETS - current)
    if allowed <= 0:
        return 0
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    now = int(time.time())
    for _ in range(allowed):
        acct = Account.create()
        enc = cipher.encrypt(acct.key.hex().encode()).decode()
        c.execute(
            "INSERT INTO wallets (address, enc_key, created_at) VALUES (?, ?, ?)",
            (acct.address, enc, now),
        )
    conn.commit()
    conn.close()
    return allowed


def t(key: str) -> str:
    lang = get_setting("lang", "en")
    return STRINGS.get(lang, STRINGS["en"]).get(key, key)


def is_founder(update: Update) -> bool:
    user = update.effective_user
    return bool(user and OWNER_ID != 0 and user.id == OWNER_ID)


# ================= KEYBOARDS =================
def main_menu_kb() -> InlineKeyboardMarkup:
    count = get_wallet_count()
    mon = get_setting("monitor", "ON")
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(t("btn_wallets").format(count=count), callback_data="menu_wallets")],
        [
            InlineKeyboardButton(t("btn_trade"), callback_data="menu_trade"),
            InlineKeyboardButton(t("btn_intel"), callback_data="menu_intel"),
        ],
        [
            InlineKeyboardButton(t("btn_monitor").format(status=mon), callback_data="toggle_monitor"),
            InlineKeyboardButton(t("btn_lang"), callback_data="toggle_lang"),
        ],
        [InlineKeyboardButton(t("btn_security"), callback_data="menu_security")],
    ])


def wallet_menu_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(t("btn_gen_10"), callback_data="gen_10"),
            InlineKeyboardButton(t("btn_gen_50"), callback_data="gen_50"),
            InlineKeyboardButton(t("btn_gen_200"), callback_data="gen_200"),
        ],
        [
            InlineKeyboardButton(t("btn_disperse"), callback_data="ask_disperse"),
            InlineKeyboardButton(t("btn_sweep"), callback_data="sweep_all"),
        ],
        [InlineKeyboardButton(t("btn_back"), callback_data="main_menu")],
    ])


def trade_menu_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(t("btn_batch_buy"), callback_data="ask_buy"),
            InlineKeyboardButton(t("btn_batch_sell"), callback_data="ask_sell"),
        ],
        [InlineKeyboardButton(t("btn_back"), callback_data="main_menu")],
    ])


def security_menu_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(t("btn_pause"), callback_data="toggle_pause"),
            InlineKeyboardButton(t("btn_export"), callback_data="export_keys"),
        ],
        [InlineKeyboardButton(t("btn_back"), callback_data="main_menu")],
    ])


def confirm_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(t("btn_approve"), callback_data="confirm_exec"),
            InlineKeyboardButton(t("btn_cancel"), callback_data="menu_trade"),
        ]
    ])


# ================= BLOCKCHAIN & PRICE HELPERS =================
async def get_bnb_usd_price() -> float:
    url = "https://api.dexscreener.com/token-pairs/v1/bsc/0xbb4CdB9CBd36B01bD1cBaEBF2De08d9173bc095c"
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(url, timeout=8) as resp:
                data = await resp.json()
                if isinstance(data, list) and data:
                    return float(data[0].get("priceUsd", 600.0))
    except Exception:
        pass
    return 600.0


def send_bnb_tx(priv_key: str, to_addr: str, amount_wei: int, nonce: int = None) -> str:
    acct = Account.from_key(priv_key)
    if nonce is None:
        nonce = w3.eth.get_transaction_count(acct.address, "pending")
    gas_price = w3.eth.gas_price
    tx = {
        "chainId": 56,
        "nonce": nonce,
        "to": Web3.to_checksum_address(to_addr),
        "value": amount_wei,
        "gas": 21000,
        "gasPrice": gas_price,
    }
    signed = w3.eth.account.sign_transaction(tx, priv_key)
    return w3.eth.send_raw_transaction(signed.raw_transaction).hex()


def swap_bnb_for_quant(priv_key: str, bnb_amount: float) -> str:
    acct = Account.from_key(priv_key)
    amount_in = w3.to_wei(Decimal(str(round(bnb_amount, 8))), "ether")
    nonce = w3.eth.get_transaction_count(acct.address, "pending")
    gas_price = w3.eth.gas_price
    deadline = int(time.time()) + 300
    tx = router_contract.functions.swapExactETHForTokensSupportingFeeOnTransferTokens(
        0, [WBNB_ADDRESS, QUANT_CA], acct.address, deadline
    ).build_transaction({
        "chainId": 56,
        "from": acct.address,
        "value": amount_in,
        "gas": 300000,
        "gasPrice": gas_price,
        "nonce": nonce,
    })
    signed = w3.eth.account.sign_transaction(tx, priv_key)
    return w3.eth.send_raw_transaction(signed.raw_transaction).hex()


def swap_quant_for_bnb(priv_key: str, percent: int) -> str:
    acct = Account.from_key(priv_key)
    bal = token_contract.functions.balanceOf(acct.address).call()
    if bal <= 0:
        raise ValueError("Zero token balance")
    sell_amount = (bal * percent) // 100
    if sell_amount <= 0:
        raise ValueError("Sell amount zero")

    gas_price = w3.eth.gas_price
    nonce = w3.eth.get_transaction_count(acct.address, "pending")
    allowance = token_contract.functions.allowance(acct.address, PANCAKE_V2_ROUTER).call()
    if allowance < sell_amount:
        app_tx = token_contract.functions.approve(
            PANCAKE_V2_ROUTER, 2**256 - 1
        ).build_transaction({
            "chainId": 56,
            "from": acct.address,
            "gas": 70000,
            "gasPrice": gas_price,
            "nonce": nonce,
        })
        signed_app = w3.eth.account.sign_transaction(app_tx, priv_key)
        w3.eth.send_raw_transaction(signed_app.raw_transaction)
        nonce += 1
        time.sleep(2)

    deadline = int(time.time()) + 300
    tx = router_contract.functions.swapExactTokensForETHSupportingFeeOnTransferTokens(
        sell_amount, 0, [QUANT_CA, WBNB_ADDRESS], acct.address, deadline
    ).build_transaction({
        "chainId": 56,
        "from": acct.address,
        "gas": 320000,
        "gasPrice": gas_price,
        "nonce": nonce,
    })
    signed = w3.eth.account.sign_transaction(tx, priv_key)
    return w3.eth.send_raw_transaction(signed.raw_transaction).hex()


# ================= AI MARKET INTELLIGENCE =================
async def build_intel_report() -> str:
    lang = get_setting("lang", "en")
    url = f"https://api.dexscreener.com/token-pairs/v1/bsc/{QUANT_CA}"
    async with aiohttp.ClientSession() as session:
        async with session.get(url, timeout=12) as resp:
            data = await resp.json()

    if not data or not isinstance(data, list):
        return (
            "⚠️ No active DEX pair data found yet for <code>$QUANT</code>."
            if lang == "en"
            else "⚠️ <code>$QUANT</code> için henüz aktif DEX havuz verisi bulunamadı."
        )

    pair = max(data, key=lambda p: float((p.get("liquidity") or {}).get("usd", 0)))
    price = html.escape(str(pair.get("priceUsd", "0")))
    mcap = float(pair.get("marketCap") or pair.get("fdv") or 0)
    liq = float((pair.get("liquidity") or {}).get("usd", 0))
    vol24 = float((pair.get("volume") or {}).get("h24", 0))
    vol1 = float((pair.get("volume") or {}).get("h1", 0))
    tx24 = (pair.get("txns") or {}).get("h24", {})
    buys = int(tx24.get("buys", 0))
    sells = int(tx24.get("sells", 0))
    chg1 = float((pair.get("priceChange") or {}).get("h1", 0))
    chg24 = float((pair.get("priceChange") or {}).get("h24", 0))

    notes = []
    if liq < 5000:
        notes.append(
            "• <b>Thin Liquidity:</b> Pool under $5k; size orders carefully."
            if lang == "en"
            else "• <b>Düşük Likidite:</b> Havuz 5.000$ altında; işlem boyutuna dikkat edin."
        )
    else:
        notes.append(
            "• <b>Liquidity:</b> Healthy depth for steady scaling."
            if lang == "en"
            else "• <b>Likidite:</b> Düzenli büyüme için yeterli derinlik."
        )

    if sells > buys * 1.4 and sells > 5:
        notes.append(
            "• <b>Sell Pressure:</b> Sells outpace buys over 24h."
            if lang == "en"
            else "• <b>Satış Baskısı:</b> Son 24 saatte satışlar alımlardan fazla."
        )
    else:
        notes.append(
            "• <b>Order Flow:</b> Balanced to buyer-favored activity."
            if lang == "en"
            else "• <b>Emir Akışı:</b> Dengeli veya alıcı ağırlıklı görünüm."
        )

    return t("intel_report").format(
        price=price,
        mcap=mcap,
        liq=liq,
        vol24=vol24,
        vol1=vol1,
        buys=buys,
        sells=sells,
        chg1=chg1,
        chg24=chg24,
        assessment="\n".join(notes),
    )


# ================= BACKGROUND ON-CHAIN SURVEILLANCE =================
async def surveillance_job(context: ContextTypes.DEFAULT_TYPE):
    if OWNER_ID == 0 or get_setting("monitor", "ON") != "ON" or get_setting("paused", "ACTIVE") != "ACTIVE":
        return
    last_block = int(get_setting("last_block", "0"))
    try:
        latest = w3.eth.block_number
        if last_block == 0:
            set_setting("last_block", str(latest))
            return
        if latest <= last_block:
            return
        from_blk = max(last_block + 1, latest - 15)
        logs = token_contract.events.Transfer().get_logs(from_block=from_blk, to_block=latest)
        decimals = token_contract.functions.decimals().call()
        for ev in logs:
            amt = ev["args"]["value"] / (10 ** decimals)
            if amt <= 0:
                continue
            sender = ev["args"]["from"]
            receiver = ev["args"]["to"]
            kind = "🟢 BUY / INFLOW" if sender.lower() != QUANT_CA.lower() else "🔴 TRANSFER / SELL"
            tx_hex = ev["transactionHash"].hex()
            if not tx_hex.startswith("0x"):
                tx_hex = f"0x{tx_hex}"
            msg = t("alert_tx").format(
                kind=kind,
                amount=amt,
                wallet=f"{receiver[:6]}...{receiver[-4:]}",
                tx=tx_hex,
            )
            await context.bot.send_message(
                chat_id=OWNER_ID,
                text=msg,
                parse_mode="HTML",
                disable_web_page_preview=True,
            )
        set_setting("last_block", str(latest))
    except Exception as e:
        logger.warning(f"Surveillance poll skipped: {e}")


# ================= DASHBOARD RENDERERS =================
def render_welcome() -> str:
    return t("welcome").format(
        ca=f"{QUANT_CA[:6]}...{QUANT_CA[-4:]}",
        count=get_wallet_count(),
        status=get_setting("paused", "ACTIVE"),
        monitor=get_setting("monitor", "ON"),
    )


def render_wallets_text() -> str:
    wallets = get_wallets(limit=1)
    master_addr = wallets[0][1] if wallets else "None"
    bnb_bal, q_bal = 0.0, 0.0
    if wallets:
        try:
            bnb_bal = float(w3.from_wei(w3.eth.get_balance(wallets[0][1]), "ether"))
            dec = token_contract.functions.decimals().call()
            q_bal = token_contract.functions.balanceOf(wallets[0][1]).call() / (10 ** dec)
        except Exception:
            pass
    return t("wallet_menu").format(
        count=get_wallet_count(), master=master_addr, bnb=bnb_bal, qbal=q_bal
    )


# ================= COMMAND & CALLBACK HANDLERS =================
async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_founder(update):
        await update.message.reply_text(t("unauthorized"), parse_mode="HTML")
        return
    context.user_data.clear()
    await update.message.reply_text(render_welcome(), reply_markup=main_menu_kb(), parse_mode="HTML")


async def wallets_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_founder(update):
        return
    await update.message.reply_text(render_wallets_text(), reply_markup=wallet_menu_kb(), parse_mode="HTML")


async def trade_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_founder(update):
        return
    await update.message.reply_text(t("trade_menu"), reply_markup=trade_menu_kb(), parse_mode="HTML")


async def market_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_founder(update):
        return
    msg = await update.message.reply_text(t("intel_loading"), parse_mode="HTML")
    report = await build_intel_report()
    await msg.edit_text(report, reply_markup=main_menu_kb(), parse_mode="HTML")


async def alerts_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_founder(update):
        return
    cur = get_setting("monitor", "ON")
    set_setting("monitor", "OFF" if cur == "ON" else "ON")
    await update.message.reply_text(render_welcome(), reply_markup=main_menu_kb(), parse_mode="HTML")


async def security_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_founder(update):
        return
    text = t("security_menu").format(owner=OWNER_ID, status=get_setting("paused", "ACTIVE"))
    await update.message.reply_text(text, reply_markup=security_menu_kb(), parse_mode="HTML")


async def language_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_founder(update):
        return
    cur = get_setting("lang", "en")
    set_setting("lang", "tr" if cur == "en" else "en")
    await update.message.reply_text(render_welcome(), reply_markup=main_menu_kb(), parse_mode="HTML")


async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not is_founder(update):
        await query.answer("Unauthorized", show_alert=True)
        return
    await query.answer()
    data = query.data

    if data == "main_menu":
        context.user_data.clear()
        await query.edit_message_text(render_welcome(), reply_markup=main_menu_kb(), parse_mode="HTML")

    elif data == "toggle_lang":
        cur = get_setting("lang", "en")
        set_setting("lang", "tr" if cur == "en" else "en")
        await query.edit_message_text(render_welcome(), reply_markup=main_menu_kb(), parse_mode="HTML")

    elif data == "toggle_monitor":
        cur = get_setting("monitor", "ON")
        set_setting("monitor", "OFF" if cur == "ON" else "ON")
        await query.edit_message_text(render_welcome(), reply_markup=main_menu_kb(), parse_mode="HTML")

    elif data == "menu_wallets":
        await query.edit_message_text(render_wallets_text(), reply_markup=wallet_menu_kb(), parse_mode="HTML")

    elif data.startswith("gen_"):
        n = int(data.split("_")[1])
        added = generate_wallets(n)
        msg = (
            t("gen_done").format(added=added, total=get_wallet_count())
            if added > 0
            else t("gen_limit")
        )
        await query.edit_message_text(msg, reply_markup=wallet_menu_kb(), parse_mode="HTML")

    elif data == "ask_disperse":
        context.user_data["state"] = "DISPERSE"
        await query.edit_message_text(t("ask_disperse"), parse_mode="HTML")

    elif data == "sweep_all":
        wallets = get_wallets(limit=1000)
        if len(wallets) < 2:
            await query.edit_message_text("⚠️ Need at least 2 wallets.", reply_markup=wallet_menu_kb())
            return
        master_addr = wallets[0][1]
        ok = 0
        gas_cost = 21000 * w3.eth.gas_price
        for _, addr, pk in wallets[1:]:
            try:
                bal = w3.eth.get_balance(addr)
                if bal > gas_cost * 2:
                    send_bnb_tx(pk, master_addr, bal - gas_cost)
                    ok += 1
                    await asyncio.sleep(0.25)
            except Exception:
                pass
        await query.edit_message_text(
            f"🧹 Swept BNB from <b>{ok}</b> wallets to Master (<code>{master_addr[:8]}...</code>).",
            reply_markup=wallet_menu_kb(),
            parse_mode="HTML",
        )

    elif data == "menu_trade":
        context.user_data.clear()
        if get_setting("paused", "ACTIVE") != "ACTIVE":
            await query.edit_message_text(t("paused_warn"), reply_markup=main_menu_kb(), parse_mode="HTML")
            return
        await query.edit_message_text(t("trade_menu"), reply_markup=trade_menu_kb(), parse_mode="HTML")

    elif data == "ask_buy":
        context.user_data["state"] = "SELECTIVE_BUY"
        await query.edit_message_text(t("ask_buy"), parse_mode="HTML")

    elif data == "ask_sell":
        context.user_data["state"] = "SELECTIVE_SELL"
        await query.edit_message_text(t("ask_sell"), parse_mode="HTML")

    elif data == "confirm_exec":
        if get_setting("paused", "ACTIVE") != "ACTIVE":
            await query.edit_message_text(t("paused_warn"), reply_markup=main_menu_kb(), parse_mode="HTML")
            return
        pending = context.user_data.pop("pending_trade", None)
        if not pending:
            await query.edit_message_text(t("trade_menu"), reply_markup=trade_menu_kb(), parse_mode="HTML")
            return

        if pending["type"] == "BUY":
            count = pending["count"]
            each_bnb = pending["each_bnb"]
            all_wallets = get_wallets(limit=1000)
            if len(all_wallets) < count:
                generate_wallets(count - len(all_wallets))
                all_wallets = get_wallets(limit=1000)

            master_addr, master_pk = all_wallets[0][1], all_wallets[0][2]
            targets = all_wallets[:count]
            await query.edit_message_text(t("exec_start").format(count=len(targets)), parse_mode="HTML")

            gas_buffer = w3.to_wei(Decimal("0.0012"), "ether")
            each_wei = w3.to_wei(Decimal(str(round(each_bnb, 8))), "ether")
            nonce = w3.eth.get_transaction_count(master_addr, "pending")
            for _, addr, _ in targets[1:]:
                try:
                    cur_bal = w3.eth.get_balance(addr)
                    needed = (each_wei + gas_buffer) - cur_bal
                    if needed > 0:
                        send_bnb_tx(master_pk, addr, needed, nonce=nonce)
                        nonce += 1
                        await asyncio.sleep(0.35)
                except Exception as e:
                    logger.error(f"Auto-fund error on {addr}: {e}")

            if len(targets) > 1:
                await asyncio.sleep(3.5)

            ok, fail, last_tx = 0, 0, ""
            for _, _, pk in targets:
                try:
                    tx_h = swap_bnb_for_quant(pk, each_bnb)
                    last_tx = tx_h if tx_h.startswith("0x") else f"0x{tx_h}"
                    ok += 1
                    await asyncio.sleep(random.uniform(0.9, 2.4))
                except Exception as e:
                    fail += 1
                    logger.error(f"Selective buy error: {e}")

            done_text = t("exec_done").format(ok=ok, total=len(targets), fail=fail, tx=last_tx or "0x0")
            if not last_tx:
                done_text = done_text.replace('<a href="https://bscscan.com/tx/0x0">View on BscScan</a>', "<code>N/A</code>").replace('<a href="https://bscscan.com/tx/0x0">BscScan\'de Gör</a>', "<code>N/A</code>")
            await query.message.reply_text(
                done_text,
                reply_markup=main_menu_kb(),
                parse_mode="HTML",
                disable_web_page_preview=True,
            )

        elif pending["type"] == "SELL":
            count = pending["count"]
            pct = pending["pct"]
            all_wallets = get_wallets(limit=1000)
            holding = []
            for wid, addr, pk in all_wallets:
                try:
                    if token_contract.functions.balanceOf(addr).call() > 0:
                        holding.append((wid, addr, pk))
                        if len(holding) >= count:
                            break
                except Exception:
                    pass

            await query.edit_message_text(t("exec_start").format(count=len(holding)), parse_mode="HTML")
            ok, fail, last_tx = 0, 0, ""
            for _, _, pk in holding:
                try:
                    tx_h = swap_quant_for_bnb(pk, pct)
                    last_tx = tx_h if tx_h.startswith("0x") else f"0x{tx_h}"
                    ok += 1
                    await asyncio.sleep(random.uniform(0.9, 2.4))
                except Exception as e:
                    fail += 1
                    logger.error(f"Selective sell error: {e}")

            done_text = t("exec_done").format(ok=ok, total=len(holding), fail=fail, tx=last_tx or "0x0")
            if not last_tx:
                done_text = done_text.replace('<a href="https://bscscan.com/tx/0x0">View on BscScan</a>', "<code>N/A</code>").replace('<a href="https://bscscan.com/tx/0x0">BscScan\'de Gör</a>', "<code>N/A</code>")
            await query.message.reply_text(
                done_text,
                reply_markup=main_menu_kb(),
                parse_mode="HTML",
                disable_web_page_preview=True,
            )

    elif data == "menu_intel":
        await query.edit_message_text(t("intel_loading"), parse_mode="HTML")
        report = await build_intel_report()
        await query.edit_message_text(report, reply_markup=main_menu_kb(), parse_mode="HTML")

    elif data == "menu_security":
        text = t("security_menu").format(owner=OWNER_ID, status=get_setting("paused", "ACTIVE"))
        await query.edit_message_text(text, reply_markup=security_menu_kb(), parse_mode="HTML")

    elif data == "toggle_pause":
        cur = get_setting("paused", "ACTIVE")
        set_setting("paused", "PAUSED" if cur == "ACTIVE" else "ACTIVE")
        text = t("security_menu").format(owner=OWNER_ID, status=get_setting("paused", "ACTIVE"))
        await query.edit_message_text(text, reply_markup=security_menu_kb(), parse_mode="HTML")

    elif data == "export_keys":
        wallets = get_wallets(limit=1000)
        payload = json.dumps(
            [{"id": wid, "address": addr, "private_key": pk} for wid, addr, pk in wallets],
            indent=2,
        ).encode()
        doc_stream = io.BytesIO(payload)
        doc_stream.name = "alfaquant_founder_wallets.json"
        await context.bot.send_document(
            chat_id=OWNER_ID,
            document=doc_stream,
            filename="alfaquant_founder_wallets.json",
            caption=t("export_warn"),
            parse_mode="HTML",
        )


async def text_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_founder(update):
        return
    state = context.user_data.get("state")
    if not state:
        return
    parts = update.message.text.strip().split()
    context.user_data.pop("state", None)

    try:
        if state == "DISPERSE" and len(parts) == 2:
            bnb_each = float(parts[0])
            count = int(parts[1])
            wallets = get_wallets(limit=count + 1)
            if len(wallets) < 2:
                await update.message.reply_text("⚠️ Generate wallets first.", reply_markup=wallet_menu_kb())
                return
            master_addr, master_pk = wallets[0][1], wallets[0][2]
            wei_each = w3.to_wei(Decimal(str(bnb_each)), "ether")
            nonce = w3.eth.get_transaction_count(master_addr, "pending")
            ok = 0
            for _, addr, _ in wallets[1:]:
                try:
                    send_bnb_tx(master_pk, addr, wei_each, nonce=nonce)
                    nonce += 1
                    ok += 1
                    await asyncio.sleep(0.35)
                except Exception as e:
                    logger.error(f"Disperse error: {e}")
            await update.message.reply_text(
                f"✅ Dispersed <code>{bnb_each} BNB</code> to <b>{ok}</b> wallets.",
                reply_markup=wallet_menu_kb(),
                parse_mode="HTML",
            )

        elif state == "SELECTIVE_BUY" and len(parts) == 2:
            count = max(1, min(MAX_WALLETS, int(parts[0])))
            raw_amt = parts[1].strip()
            bnb_usd = await get_bnb_usd_price()
            if raw_amt.startswith("$"):
                usd_total = float(raw_amt[1:])
                total_bnb = usd_total / bnb_usd
            else:
                total_bnb = float(raw_amt)
                usd_total = total_bnb * bnb_usd
            each_bnb = total_bnb / count
            context.user_data["pending_trade"] = {
                "type": "BUY",
                "count": count,
                "total_bnb": total_bnb,
                "each_bnb": each_bnb,
            }
            msg = t("confirm_buy").format(
                count=count, total_bnb=total_bnb, usd=usd_total, each_bnb=each_bnb
            )
            await update.message.reply_text(msg, reply_markup=confirm_kb(), parse_mode="HTML")

        elif state == "SELECTIVE_SELL" and len(parts) == 2:
            count = max(1, min(MAX_WALLETS, int(parts[0])))
            pct = max(1, min(100, int(parts[1])))
            context.user_data["pending_trade"] = {
                "type": "SELL",
                "count": count,
                "pct": pct,
            }
            msg = t("confirm_sell").format(count=count, pct=pct)
            await update.message.reply_text(msg, reply_markup=confirm_kb(), parse_mode="HTML")

        else:
            await update.message.reply_text("⚠️ Invalid format. Tap a button in the menu to try again.")
    except ValueError:
        await update.message.reply_text("⚠️ Please enter valid numbers (for example: <code>5 0.05</code>).", parse_mode="HTML")


def ensure_event_loop():
    try:
        asyncio.get_event_loop()
    except RuntimeError:
        asyncio.set_event_loop(asyncio.new_event_loop())


def main():
    ensure_event_loop()
    init_db()
    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler(["start", "dashboard"], start_cmd))
    app.add_handler(CommandHandler("wallets", wallets_cmd))
    app.add_handler(CommandHandler("trade", trade_cmd))
    app.add_handler(CommandHandler("market", market_cmd))
    app.add_handler(CommandHandler("alerts", alerts_cmd))
    app.add_handler(CommandHandler("security", security_cmd))
    app.add_handler(CommandHandler("language", language_cmd))
    app.add_handler(CallbackQueryHandler(button_handler))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_handler))
    app.job_queue.run_repeating(surveillance_job, interval=25, first=10)
    logger.info("AlfaQuant AI Private System running...")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
