import os
import json
import time
import random
import asyncio
import sqlite3
import logging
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
        "unauthorized": "⛔ **Access Denied.** This system is strictly restricted to the verified AlfaQuant AI founder.",
        "paused_warn": "🛑 **Emergency Pause is ACTIVE.** Resume system operations in `/security` before executing trades.",
        "welcome": (
            "🛡️ **AlfaQuant AI — Private Wallet & Market Intelligence System**\n\n"
            "• **Registered Token:** `$QUANT` (`{ca}`)\n"
            "• **Managed Wallets:** `{count} / 1000`\n"
            "• **System Status:** `{status}` | **Alerts:** `{monitor}`\n"
            "• **Active Language:** English 🇬🇧\n\n"
            "Select an operational module below:"
        ),
        "btn_wallets": "👛 Wallets ({count}/1000)",
        "btn_trade": "⚡ Selective Buy / Sell",
        "btn_intel": "🧠 AI Market Intel",
        "btn_monitor": "📡 Alerts: {status}",
        "btn_security": "🔐 Security & Keys",
        "btn_lang": "🌐 Language: EN / TR",
        "btn_back": "⬅️ Main Dashboard",
        "wallet_menu": (
            "👛 **Multi-Wallet Vault Management**\n\n"
            "• **Total Wallets Generated:** `{count}` (Max: 1,000)\n"
            "• **Wallet #1 (Master Funding):** `{master}`\n"
            "• **Master BNB Balance:** `{bnb:.4f} BNB`\n"
            "• **Master $QUANT Balance:** `{qbal:,.2f} $QUANT`\n\n"
            "Fund Wallet #1 with BNB to power automatic batch distributions:"
        ),
        "btn_gen_10": "➕ +10 Wallets",
        "btn_gen_50": "➕ +50 Wallets",
        "btn_gen_200": "➕ +200 Wallets",
        "btn_disperse": "💸 Manual BNB Disperse",
        "btn_sweep": "🧹 Sweep All to Master",
        "gen_done": "✅ Generated **{added}** new AES-256 encrypted wallets. Total active: **{total}/1000**.",
        "gen_limit": "⚠️ Maximum capacity of 1,000 wallets reached.",
        "ask_disperse": "💸 Send `<bnb_per_wallet> <wallet_count>` (e.g., `0.005 20` distributes 0.005 BNB from Wallet #1 to Wallets #2–#21):",
        "trade_menu": (
            "⚡ **Founder-Controlled Selective Execution ($QUANT)**\n\n"
            "• **Auto-Funding:** Automatically splits BNB from Wallet #1 into your chosen number of wallets before buying.\n"
            "• **Selective Exit:** Sell from any chosen subset of holding wallets (e.g., 10 out of 100).\n\n"
            "Choose an operation:"
        ),
        "btn_batch_buy": "🟢 Selective Buy $QUANT",
        "btn_batch_sell": "🔴 Selective Sell $QUANT",
        "ask_buy": (
            "🟢 **Selective Multi-Wallet Buy**\n"
            "Reply with: `<wallet_count> <total_amount>`\n\n"
            "• **In BNB:** `5 0.05` (splits 0.05 BNB across 5 wallets = 0.01 BNB each)\n"
            "• **In USD:** `5 $15` (splits $15 worth of BNB across 5 wallets)"
        ),
        "ask_sell": (
            "🔴 **Selective Multi-Wallet Sell**\n"
            "Reply with: `<wallet_count> <sell_percent>`\n\n"
            "• Example: `10 100` (sells 100% of `$QUANT` from 10 holding wallets, leaving all other wallets untouched)."
        ),
        "confirm_buy": (
            "⚠️ **Founder Authorization Required — Selective Buy**\n\n"
            "• **Wallets Selected:** `{count}`\n"
            "• **Total Allocation:** `{total_bnb:.5f} BNB` (~`${usd:.2f}`)\n"
            "• **Per Wallet:** `{each_bnb:.5f} BNB`\n"
            "• **Execution:** Organic randomized delays\n\n"
            "Approve transaction execution?"
        ),
        "confirm_sell": (
            "⚠️ **Founder Authorization Required — Selective Sell**\n\n"
            "• **Wallets Selected:** `{count}` holding wallets\n"
            "• **Sell Percentage:** `{pct}%` of `$QUANT` per wallet\n"
            "• **Execution:** Organic randomized delays\n\n"
            "Approve transaction execution?"
        ),
        "btn_approve": "✅ Approve & Execute",
        "btn_cancel": "❌ Cancel",
        "exec_start": "⏳ Executing authorized operation across **{count}** wallets...",
        "exec_done": "✅ **Execution Complete**\n• **Successful:** `{ok}/{total}`\n• **Skipped/Failed:** `{fail}`\n• **Latest Tx:** `https://bscscan.com/tx/{tx}`",
        "intel_loading": "🧠 Analyzing live on-chain liquidity, order flow, and risk metrics for `$QUANT`...",
        "intel_report": (
            "🧠 **AlfaQuant AI — Market Intelligence Report**\n\n"
            "• **Price:** `${price}`\n"
            "• **Market Cap / FDV:** `${mcap:,.0f}`\n"
            "• **Liquidity Pool:** `${liq:,.2f}`\n"
            "• **24h Volume:** `${vol24:,.2f}` (1h: `${vol1:,.2f}`)\n"
            "• **24h Txns:** `{buys} Buys` / `{sells} Sells`\n"
            "• **Price Change (1h / 24h):** `{chg1}%` / `{chg24}%`\n\n"
            "📊 **AI Risk & Trend Assessment:**\n{assessment}"
        ),
        "security_menu": (
            "🔐 **Security Architecture & Founder Custody**\n\n"
            "• **Encryption:** AES-256 (Fernet) at rest\n"
            "• **Access Lock:** Verified Founder ID (`{owner}`)\n"
            "• **Emergency State:** `{status}`\n\n"
            "Manage system lock or export your recovery keys:"
        ),
        "btn_pause": "🛑 Toggle Emergency Pause",
        "btn_export": "📥 Export Recovery Keys (JSON)",
        "export_warn": "🔐 **Founder Credential Backup**\nSave this JSON file securely offline and delete this message from Telegram.",
        "alert_tx": (
            "📡 **$QUANT On-Chain Activity Alert**\n"
            "• **Type:** {kind}\n"
            "• **Amount:** `{amount:,.2f} $QUANT`\n"
            "• **Wallet:** `{wallet}`\n"
            "• **Tx:** `https://bscscan.com/tx/{tx}`"
        ),
    },
    "tr": {
        "unauthorized": "⛔ **Erişim Reddedildi.** Bu sistem yalnızca doğrulanmış AlfaQuant AI kurucusuna özeldir.",
        "paused_warn": "🛑 **Acil Durdurma AKTİF.** İşlem yapmadan önce `/security` menüsünden sistemi devam ettirin.",
        "welcome": (
            "🛡️ **AlfaQuant AI — Özel Cüzdan ve Piyasa İstihbarat Sistemi**\n\n"
            "• **Kayıtlı Token:** `$QUANT` (`{ca}`)\n"
            "• **Yönetilen Cüzdanlar:** `{count} / 1000`\n"
            "• **Sistem Durumu:** `{status}` | **Uyarılar:** `{monitor}`\n"
            "• **Aktif Dil:** Türkçe 🇹🇷\n\n"
            "Aşağıdan bir işlem modülü seçin:"
        ),
        "btn_wallets": "👛 Cüzdanlar ({count}/1000)",
        "btn_trade": "⚡ Seçimli Alım / Satım",
        "btn_intel": "🧠 AI Piyasa İstihbaratı",
        "btn_monitor": "📡 Uyarılar: {status}",
        "btn_security": "🔐 Güvenlik ve Anahtarlar",
        "btn_lang": "🌐 Dil: EN / TR",
        "btn_back": "⬅️ Ana Panel",
        "wallet_menu": (
            "👛 **Çoklu Cüzdan Kasası Yönetimi**\n\n"
            "• **Oluşturulan Toplam Cüzdan:** `{count}` (Maks: 1.000)\n"
            "• **Cüzdan #1 (Ana Fonlama):** `{master}`\n"
            "• **Ana Cüzdan BNB Bakiyesi:** `{bnb:.4f} BNB`\n"
            "• **Ana Cüzdan $QUANT Bakiyesi:** `{qbal:,.2f} $QUANT`\n\n"
            "Otomatik toplu dağıtımlar için Cüzdan #1'e BNB yükleyin:"
        ),
        "btn_gen_10": "➕ +10 Cüzdan",
        "btn_gen_50": "➕ +50 Cüzdan",
        "btn_gen_200": "➕ +200 Cüzdan",
        "btn_disperse": "💸 Manuel BNB Dağıt",
        "btn_sweep": "🧹 Tümünü Ana Cüzdana Topla",
        "gen_done": "✅ **{added}** yeni AES-256 şifreli cüzdan oluşturuldu. Toplam aktif: **{total}/1000**.",
        "gen_limit": "⚠️ Maksimum 1.000 cüzdan kapasitesine ulaşıldı.",
        "ask_disperse": "💸 `<cüzdan_başına_bnb> <cüzdan_sayısı>` gönderin (örn: `0.005 20` Cüzdan #1'den #2–#21 arasına 0.005 BNB gönderir):",
        "trade_menu": (
            "⚡ **Kurucu Kontrollü Seçimli İşlem ($QUANT)**\n\n"
            "• **Otomatik Fonlama:** Alım öncesi Cüzdan #1'deki BNB'yi seçtiğiniz sayıda cüzdana otomatik böler.\n"
            "• **Seçimli Satış:** Bakiyesi olan cüzdanların istediğiniz kadarından satış yapın (örn. 100 cüzdandan 10 tanesi).\n\n"
            "Bir işlem seçin:"
        ),
        "btn_batch_buy": "🟢 Seçimli $QUANT Al",
        "btn_batch_sell": "🔴 Seçimli $QUANT Sat",
        "ask_buy": (
            "🟢 **Seçimli Çoklu Cüzdan Alımı**\n"
            "Şu formatta yanıtlayın: `<cüzdan_sayısı> <toplam_miktar>`\n\n"
            "• **BNB ile:** `5 0.05` (0.05 BNB'yi 5 cüzdana böler = her biri 0.01 BNB)\n"
            "• **USD ile:** `5 $15` (15$ değerinde BNB'yi 5 cüzdana böler)"
        ),
        "ask_sell": (
            "🔴 **Seçimli Çoklu Cüzdan Satışı**\n"
            "Şu formatta yanıtlayın: `<cüzdan_sayısı> <satış_yüzdesi>`\n\n"
            "• Örnek: `10 100` (bakiyesi olan 10 cüzdandaki `$QUANT`'ın %100'ünü satar, diğer cüzdanlara dokunmaz)."
        ),
        "confirm_buy": (
            "⚠️ **Kurucu Onayı Gerekli — Seçimli Alım**\n\n"
            "• **Seçilen Cüzdan:** `{count}`\n"
            "• **Toplam Tahsisat:** `{total_bnb:.5f} BNB` (~`${usd:.2f}`)\n"
            "• **Cüzdan Başına:** `{each_bnb:.5f} BNB`\n"
            "• **Yürütme:** Organik rastgele gecikmeler\n\n"
            "İşlemi onaylıyor musunuz?"
        ),
        "confirm_sell": (
            "⚠️ **Kurucu Onayı Gerekli — Seçimli Satış**\n\n"
            "• **Seçilen Cüzdan:** `{count}` bakiyeli cüzdan\n"
            "• **Satış Yüzdesi:** Cüzdan başına `%{pct}` `$QUANT`\n"
            "• **Yürütme:** Organik rastgele gecikmeler\n\n"
            "İşlemi onaylıyor musunuz?"
        ),
        "btn_approve": "✅ Onayla ve Çalıştır",
        "btn_cancel": "❌ İptal",
        "exec_start": "⏳ Onaylanan işlem **{count}** cüzdan üzerinde çalıştırılıyor...",
        "exec_done": "✅ **İşlem Tamamlandı**\n• **Başarılı:** `{ok}/{total}`\n• **Atlanan/Başarısız:** `{fail}`\n• **Son İşlem:** `https://bscscan.com/tx/{tx}`",
        "intel_loading": "🧠 `$QUANT` için canlı likidite, işlem hacmi ve risk metrikleri analiz ediliyor...",
        "intel_report": (
            "🧠 **AlfaQuant AI — Piyasa İstihbarat Raporu**\n\n"
            "• **Fiyat:** `${price}`\n"
            "• **Piyasa Değeri / FDV:** `${mcap:,.0f}`\n"
            "• **Likidite Havuzu:** `${liq:,.2f}`\n"
            "• **24s Hacim:** `${vol24:,.2f}` (1s: `${vol1:,.2f}`)\n"
            "• **24s İşlemler:** `{buys} Alım` / `{sells} Satım`\n"
            "• **Fiyat Değişimi (1s / 24s):** `{chg1}%` / `{chg24}%`\n\n"
            "📊 **AI Risk ve Trend Değerlendirmesi:**\n{assessment}"
        ),
        "security_menu": (
            "🔐 **Güvenlik Mimarisi ve Kurucu Kontrolü**\n\n"
            "• **Şifreleme:** AES-256 (Fernet)\n"
            "• **Erişim Kilidi:** Doğrulanmış Kurucu ID (`{owner}`)\n"
            "• **Acil Durum:** `{status}`\n\n"
            "Sistem kilidini yönetin veya kurtarma anahtarlarını dışa aktarın:"
        ),
        "btn_pause": "🛑 Acil Durdurmayı Aç/Kapat",
        "btn_export": "📥 Kurtarma Anahtarlarını İndir (JSON)",
        "export_warn": "🔐 **Kurucu Kimlik Bilgisi Yedeği**\nBu JSON dosyasını çevrimdışı güvenli bir yere kaydedin ve mesajı Telegram'dan silin.",
        "alert_tx": (
            "📡 **$QUANT Zincir Üstü İşlem Uyarısı**\n"
            "• **Tür:** {kind}\n"
            "• **Miktar:** `{amount:,.2f} $QUANT`\n"
            "• **Cüzdan:** `{wallet}`\n"
            "• **İşlem:** `https://bscscan.com/tx/{tx}`"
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
        [InlineKeyboardButton(t("btn_disperse"), callback_data="ask_disperse")],
        [InlineKeyboardButton(t("btn_sweep"), callback_data="sweep_all")],
        [InlineKeyboardButton(t("btn_back"), callback_data="main_menu")],
    ])


def trade_menu_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(t("btn_batch_buy"), callback_data="ask_buy")],
        [InlineKeyboardButton(t("btn_batch_sell"), callback_data="ask_sell")],
        [InlineKeyboardButton(t("btn_back"), callback_data="main_menu")],
    ])


def security_menu_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(t("btn_pause"), callback_data="toggle_pause")],
        [InlineKeyboardButton(t("btn_export"), callback_data="export_keys")],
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
            "⚠️ No active DEX pair data found yet for `$QUANT`."
            if lang == "en"
            else "⚠️ `$QUANT` için henüz aktif DEX havuz verisi bulunamadı."
        )

    pair = max(data, key=lambda p: float((p.get("liquidity") or {}).get("usd", 0)))
    price = pair.get("priceUsd", "0")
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
            "• **Thin Liquidity Risk:** Pool depth is under $5k; large orders will cause high slippage. Gradual liquidity expansion is advised."
            if lang == "en"
            else "• **Düşük Likidite Riski:** Havuz derinliği 5.000$ altında; büyük işlemler yüksek kaymaya yol açabilir. Kademeli likidite artışı önerilir."
        )
    else:
        notes.append(
            "• **Liquidity Health:** Adequate pool depth for steady organic scaling."
            if lang == "en"
            else "• **Likidite Sağlığı:** İstikrarlı organik büyüme için yeterli havuz derinliği mevcut."
        )

    if sells > buys * 1.4 and sells > 5:
        notes.append(
            "• **Sell Pressure Alert:** Outflows exceed inflows over the past 24h; defend key support levels."
            if lang == "en"
            else "• **Satış Baskısı Uyarısı:** Son 24 saatte satışlar alımları aştı; kritik destek seviyeleri korunmalı."
        )
    else:
        notes.append(
            "• **Order Flow:** Balanced-to-bullish buyer ratio detected."
            if lang == "en"
            else "• **Emir Akışı:** Dengeli ve alıcı ağırlıklı işlem oranı tespit edildi."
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
            msg = t("alert_tx").format(
                kind=kind,
                amount=amt,
                wallet=f"{receiver[:6]}...{receiver[-4:]}",
                tx=ev["transactionHash"].hex(),
            )
            await context.bot.send_message(chat_id=OWNER_ID, text=msg, parse_mode="Markdown")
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
    master_addr = wallets[0][1] if wallets else "None (Generate first)"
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
        await update.message.reply_text(t("unauthorized"), parse_mode="Markdown")
        return
    context.user_data.clear()
    await update.message.reply_text(render_welcome(), reply_markup=main_menu_kb(), parse_mode="Markdown")


async def wallets_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_founder(update):
        return
    await update.message.reply_text(render_wallets_text(), reply_markup=wallet_menu_kb(), parse_mode="Markdown")


async def trade_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_founder(update):
        return
    await update.message.reply_text(t("trade_menu"), reply_markup=trade_menu_kb(), parse_mode="Markdown")


async def market_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_founder(update):
        return
    msg = await update.message.reply_text(t("intel_loading"), parse_mode="Markdown")
    report = await build_intel_report()
    await msg.edit_text(report, reply_markup=main_menu_kb(), parse_mode="Markdown")


async def alerts_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_founder(update):
        return
    cur = get_setting("monitor", "ON")
    set_setting("monitor", "OFF" if cur == "ON" else "ON")
    await update.message.reply_text(render_welcome(), reply_markup=main_menu_kb(), parse_mode="Markdown")


async def security_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_founder(update):
        return
    text = t("security_menu").format(owner=OWNER_ID, status=get_setting("paused", "ACTIVE"))
    await update.message.reply_text(text, reply_markup=security_menu_kb(), parse_mode="Markdown")


async def language_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_founder(update):
        return
    cur = get_setting("lang", "en")
    set_setting("lang", "tr" if cur == "en" else "en")
    await update.message.reply_text(render_welcome(), reply_markup=main_menu_kb(), parse_mode="Markdown")


async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not is_founder(update):
        await query.answer("Unauthorized", show_alert=True)
        return
    await query.answer()
    data = query.data

    if data == "main_menu":
        context.user_data.clear()
        await query.edit_message_text(render_welcome(), reply_markup=main_menu_kb(), parse_mode="Markdown")

    elif data == "toggle_lang":
        cur = get_setting("lang", "en")
        set_setting("lang", "tr" if cur == "en" else "en")
        await query.edit_message_text(render_welcome(), reply_markup=main_menu_kb(), parse_mode="Markdown")

    elif data == "toggle_monitor":
        cur = get_setting("monitor", "ON")
        set_setting("monitor", "OFF" if cur == "ON" else "ON")
        await query.edit_message_text(render_welcome(), reply_markup=main_menu_kb(), parse_mode="Markdown")

    elif data == "menu_wallets":
        await query.edit_message_text(render_wallets_text(), reply_markup=wallet_menu_kb(), parse_mode="Markdown")

    elif data.startswith("gen_"):
        n = int(data.split("_")[1])
        added = generate_wallets(n)
        msg = (
            t("gen_done").format(added=added, total=get_wallet_count())
            if added > 0
            else t("gen_limit")
        )
        await query.edit_message_text(msg, reply_markup=wallet_menu_kb(), parse_mode="Markdown")

    elif data == "ask_disperse":
        context.user_data["state"] = "DISPERSE"
        await query.edit_message_text(t("ask_disperse"), parse_mode="Markdown")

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
            f"🧹 Swept BNB from **{ok}** wallets back to Master (`{master_addr[:8]}...`).",
            reply_markup=wallet_menu_kb(),
            parse_mode="Markdown",
        )

    elif data == "menu_trade":
        context.user_data.clear()
        if get_setting("paused", "ACTIVE") != "ACTIVE":
            await query.edit_message_text(t("paused_warn"), reply_markup=main_menu_kb(), parse_mode="Markdown")
            return
        await query.edit_message_text(t("trade_menu"), reply_markup=trade_menu_kb(), parse_mode="Markdown")

    elif data == "ask_buy":
        context.user_data["state"] = "SELECTIVE_BUY"
        await query.edit_message_text(t("ask_buy"), parse_mode="Markdown")

    elif data == "ask_sell":
        context.user_data["state"] = "SELECTIVE_SELL"
        await query.edit_message_text(t("ask_sell"), parse_mode="Markdown")

    elif data == "confirm_exec":
        if get_setting("paused", "ACTIVE") != "ACTIVE":
            await query.edit_message_text(t("paused_warn"), reply_markup=main_menu_kb(), parse_mode="Markdown")
            return
        pending = context.user_data.pop("pending_trade", None)
        if not pending:
            await query.edit_message_text(t("trade_menu"), reply_markup=trade_menu_kb(), parse_mode="Markdown")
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
            await query.edit_message_text(t("exec_start").format(count=len(targets)), parse_mode="Markdown")

            # Step 1: Auto-fund sub-wallets from Wallet #1 if needed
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

            # Step 2: Execute organic multi-wallet buys
            ok, fail, last_tx = 0, 0, "N/A"
            for _, _, pk in targets:
                try:
                    last_tx = swap_bnb_for_quant(pk, each_bnb)
                    ok += 1
                    await asyncio.sleep(random.uniform(0.9, 2.4))
                except Exception as e:
                    fail += 1
                    logger.error(f"Selective buy error: {e}")

            await query.message.reply_text(
                t("exec_done").format(ok=ok, total=len(targets), fail=fail, tx=last_tx),
                reply_markup=main_menu_kb(),
                parse_mode="Markdown",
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

            await query.edit_message_text(t("exec_start").format(count=len(holding)), parse_mode="Markdown")
            ok, fail, last_tx = 0, 0, "N/A"
            for _, _, pk in holding:
                try:
                    last_tx = swap_quant_for_bnb(pk, pct)
                    ok += 1
                    await asyncio.sleep(random.uniform(0.9, 2.4))
                except Exception as e:
                    fail += 1
                    logger.error(f"Selective sell error: {e}")

            await query.message.reply_text(
                t("exec_done").format(ok=ok, total=len(holding), fail=fail, tx=last_tx),
                reply_markup=main_menu_kb(),
                parse_mode="Markdown",
            )

    elif data == "menu_intel":
        await query.edit_message_text(t("intel_loading"), parse_mode="Markdown")
        report = await build_intel_report()
        await query.edit_message_text(report, reply_markup=main_menu_kb(), parse_mode="Markdown")

    elif data == "menu_security":
        text = t("security_menu").format(owner=OWNER_ID, status=get_setting("paused", "ACTIVE"))
        await query.edit_message_text(text, reply_markup=security_menu_kb(), parse_mode="Markdown")

    elif data == "toggle_pause":
        cur = get_setting("paused", "ACTIVE")
        set_setting("paused", "PAUSED" if cur == "ACTIVE" else "ACTIVE")
        text = t("security_menu").format(owner=OWNER_ID, status=get_setting("paused", "ACTIVE"))
        await query.edit_message_text(text, reply_markup=security_menu_kb(), parse_mode="Markdown")

    elif data == "export_keys":
        wallets = get_wallets(limit=1000)
        payload = json.dumps(
            [{"id": wid, "address": addr, "private_key": pk} for wid, addr, pk in wallets],
            indent=2,
        ).encode()
        await context.bot.send_document(
            chat_id=OWNER_ID,
            document=payload,
            filename="alfaquant_founder_wallets.json",
            caption=t("export_warn"),
            parse_mode="Markdown",
        )


async def text_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_founder(update):
        return
    state = context.user_data.get("state")
    if not state:
        return
    parts = update.message.text.strip().split()
    context.user_data.pop("state", None)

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
            f"✅ Dispersed `{bnb_each} BNB` to **{ok}** wallets.",
            reply_markup=wallet_menu_kb(),
            parse_mode="Markdown",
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
        await update.message.reply_text(msg, reply_markup=confirm_kb(), parse_mode="Markdown")

    elif state == "SELECTIVE_SELL" and len(parts) == 2:
        count = max(1, min(MAX_WALLETS, int(parts[0])))
        pct = max(1, min(100, int(parts[1])))
        context.user_data["pending_trade"] = {
            "type": "SELL",
            "count": count,
            "pct": pct,
        }
        msg = t("confirm_sell").format(count=count, pct=pct)
        await update.message.reply_text(msg, reply_markup=confirm_kb(), parse_mode="Markdown")


def main():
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
