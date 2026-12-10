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
from telegram.error import Conflict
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
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
OWNER_ID = int(os.getenv("OWNER_ID", "0"))
QUANT_CA = Web3.to_checksum_address(
    os.getenv("QUANT_CA", "0x397397895FAC99De11F5893bc46E32324D313D92").strip()
)
BSC_RPC_URL = os.getenv("BSC_RPC_URL", "https://bsc-dataseed.binance.org/").strip()
SLIPPAGE_BPS = max(10, min(4900, int(os.getenv("SLIPPAGE_BPS", "500"))))
BATCH_SIZE = max(1, min(100, int(os.getenv("BATCH_SIZE", "25"))))
BATCH_PAUSE_SEC = max(0.2, float(os.getenv("BATCH_PAUSE_SEC", "1.2")))

raw_master_key = os.getenv("MASTER_KEY", "").strip()
if raw_master_key:
    MASTER_KEY = raw_master_key.encode()
else:
    MASTER_KEY = Fernet.generate_key()
    logger.warning("MASTER_KEY not set in env; generated ephemeral key for this run.")
cipher = Fernet(MASTER_KEY)

# BNB Chain Mainnet Constants
CHAIN_ID = 56
WBNB_ADDRESS = Web3.to_checksum_address("0xbb4CdB9CBd36B01bD1cBaEBF2De08d9173bc095c")
PANCAKE_V2_ROUTER = Web3.to_checksum_address("0x10ED43C718714eb63d5aa57b78b54704e256024e")
MAX_WALLETS = 1000
DB_PATH = os.getenv("DB_PATH", "alfaquant_vault.db").strip()
LOGO_PATH = os.getenv("LOGO_PATH", "logo.png").strip()
LOGO_URL = os.getenv("LOGO_URL", "https://imglink.cc/cdn/zD1yGg0IxQ.jpeg").strip()

w3 = Web3(Web3.HTTPProvider(BSC_RPC_URL, request_kwargs={"timeout": 20}))

ROUTER_ABI = json.loads("""[
    {"inputs":[{"internalType":"uint256","name":"amountIn","type":"uint256"},{"internalType":"address[]","name":"path","type":"address[]"}],"name":"getAmountsOut","outputs":[{"internalType":"uint256[]","name":"amounts","type":"uint256[]"}],"stateMutability":"view","type":"function"},
    {"inputs":[{"internalType":"uint256","name":"amountOutMin","type":"uint256"},{"internalType":"address[]","name":"path","type":"address[]"},{"internalType":"address","name":"to","type":"address"},{"internalType":"uint256","name":"deadline","type":"uint256"}],"name":"swapExactETHForTokensSupportingFeeOnTransferTokens","outputs":[],"stateMutability":"payable","type":"function"},
    {"inputs":[{"internalType":"uint256","name":"amountIn","type":"uint256"},{"internalType":"uint256","name":"amountOutMin","type":"uint256"},{"internalType":"address[]","name":"path","type":"address[]"},{"internalType":"address","name":"to","type":"address"},{"internalType":"uint256","name":"deadline","type":"uint256"}],"name":"swapExactTokensForETHSupportingFeeOnTransferTokens","outputs":[],"stateMutability":"nonpayable","type":"function"}
]""")

ERC20_ABI = json.loads("""[
    {"constant":true,"inputs":[{"name":"_owner","type":"address"}],"name":"balanceOf","outputs":[{"name":"balance","type":"uint256"}],"type":"function"},
    {"constant":true,"inputs":[],"name":"decimals","outputs":[{"name":"","type":"uint8"}],"type":"function"},
    {"constant":true,"inputs":[],"name":"symbol","outputs":[{"name":"","type":"string"}],"type":"function"},
    {"constant":false,"inputs":[{"name":"_to","type":"address"},{"name":"_value","type":"uint256"}],"name":"transfer","outputs":[{"name":"","type":"bool"}],"type":"function"},
    {"constant":false,"inputs":[{"name":"_spender","type":"address"},{"name":"_value","type":"uint256"}],"name":"approve","outputs":[{"name":"","type":"bool"}],"type":"function"},
    {"constant":true,"inputs":[{"name":"_owner","type":"address"},{"name":"_spender","type":"address"}],"name":"allowance","outputs":[{"name":"","type":"uint256"}],"type":"function"},
    {"anonymous":false,"inputs":[{"indexed":true,"name":"from","type":"address"},{"indexed":true,"name":"to","type":"address"},{"indexed":false,"name":"value","type":"uint256"}],"name":"Transfer","type":"event"}
]""")

router_contract = w3.eth.contract(address=PANCAKE_V2_ROUTER, abi=ROUTER_ABI)
token_contract = w3.eth.contract(address=QUANT_CA, abi=ERC20_ABI)

# Deduplicated error tracker so loops never flood server logs
_last_error_sig = ""
_last_error_ts = 0.0
_suppressed_error_cnt = 0


def log_dedup_error(tag: str, err: Exception):
    global _last_error_sig, _last_error_ts, _suppressed_error_cnt
    msg = str(err).splitlines()[0][:180] if str(err) else "Unknown error"
    sig = f"{tag}:{msg}"
    now = time.time()
    if sig == _last_error_sig and (now - _last_error_ts) < 20.0:
        _suppressed_error_cnt += 1
        return
    if _suppressed_error_cnt > 0:
        logger.warning(f"[{tag}] Suppressed {_suppressed_error_cnt} identical errors.")
        _suppressed_error_cnt = 0
    _last_error_sig = sig
    _last_error_ts = now
    logger.error(f"{tag}: {msg}")


# ================= BILINGUAL ENGINE (EN / TR) =================
STRINGS = {
    "en": {
        "unauthorized": "⛔ <b>Access Denied</b>\n<i>Verified AlfaQuant AI founder only.</i>",
        "paused_warn": "🛑 <b>Emergency Pause Active</b>\nResume in <b>Security</b> first.",
        "welcome": (
            "⚡ <b>ALFAQUANT AI</b> · <code>BNB MAINNET</code>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "▸ <b>Token:</b> <code>$QUANT</code> (<code>{ca}</code>)\n"
            "▸ <b>Vault:</b> <code>{count}/1000</code> · <b>Slippage:</b> <code>{slippage:.2f}%</code>\n"
            "▸ <b>Engine:</b> <code>{status}</code> · <b>Alerts:</b> <code>{monitor}</code>\n"
            "▸ <b>Language:</b> English 🇬🇧\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "<i>➜ Choose a module below:</i>"
        ),
        "btn_master": "🏦 Master Wallet",
        "btn_wallets": "👛 Wallets ({count}/1000)",
        "btn_trade": "⚡ Buy / Sell",
        "btn_intel": "🧠 Market Intel",
        "btn_pnl": "📊 Live & PnL",
        "btn_monitor": "📡 Alerts: {status}",
        "btn_security": "🔐 Security",
        "btn_lang": "🌐 EN / TR",
        "btn_back": "⬅️ Dashboard",
        "master_setup": (
            "🏦 <b>MASTER WALLET SETUP</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "▸ <b>Status:</b> Not configured yet\n"
            "▸ <b>Network:</b> BNB Smart Chain\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "<i>➜ Create a fresh BNB wallet or import a key:</i>"
        ),
        "btn_create_master": "✨ Create New BNB Wallet",
        "btn_import_master": "📥 Import BNB Wallet",
        "ask_import_key": (
            "📥 <b>IMPORT BNB WALLET</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "▸ <b>Input:</b> Private key (<code>0x...</code> or 64 hex)\n"
            "▸ <b>Security:</b> Encrypted with AES-256\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "<i>➜ Delete your message right after sending.</i>"
        ),
        "master_ready_created": (
            "✅ <b>BNB MASTER WALLET READY</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "▸ <b>Address:</b> <code>{master}</code>\n"
            "▸ <b>Chain:</b> BNB Smart Chain\n"
            "━━━━━━━━━━━━━━━━━━━━"
        ),
        "master_ready_imported": (
            "✅ <b>BNB WALLET IMPORTED</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "▸ <b>Address:</b> <code>{master}</code>\n"
            "▸ <b>Chain:</b> BNB Smart Chain\n"
            "━━━━━━━━━━━━━━━━━━━━"
        ),
        "master_menu": (
            "🏦 <b>MASTER WALLET (#1)</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "▸ <b>Address:</b> <code>{master}</code>\n"
            "▸ <b>BNB:</b> <code>{bnb:.5f} BNB</code>\n"
            "▸ <b>$QUANT:</b> <code>{qbal:,.2f}</code>\n"
            "━━━━━━━━━━━━━━━━━━━━"
        ),
        "btn_withdraw_main": "📤 Withdraw All to Main Wallet",
        "ask_withdraw_addr": (
            "📤 <b>WITHDRAW TO MAIN WALLET</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "▸ <b>Send:</b> Destination <code>0x...</code> address\n"
            "▸ <b>Moves:</b> All <code>$QUANT</code> + BNB after gas\n"
            "━━━━━━━━━━━━━━━━━━━━"
        ),
        "confirm_withdraw": (
            "🛡️ <b>CONFIRM WITHDRAWAL</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "▸ <b>From:</b> <code>{master}</code>\n"
            "▸ <b>To:</b> <code>{dest}</code>\n"
            "▸ <b>$QUANT:</b> <code>{qbal:,.2f}</code>\n"
            "▸ <b>Est. BNB:</b> <code>{est_bnb:.5f} BNB</code>\n"
            "━━━━━━━━━━━━━━━━━━━━"
        ),
        "btn_confirm_withdraw": "✅ Confirm Withdraw All",
        "withdraw_done": (
            "✅ <b>WITHDRAWAL COMPLETE</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "▸ <b>To:</b> <code>{dest}</code>\n"
            "▸ <b>$QUANT Sent:</b> <code>{qbal:,.2f}</code>\n"
            "▸ <b>BNB Sent:</b> <code>{bnb:.5f} BNB</code>\n"
            "▸ <b>Tx:</b> {tx_link}\n"
            "━━━━━━━━━━━━━━━━━━━━"
        ),
        "wallet_menu": (
            "👛 <b>WALLET VAULT</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "▸ <b>Wallets:</b> <code>{count}/1000</code>\n"
            "▸ <b>Master (#1):</b> <code>{master}</code>\n"
            "▸ <b>Master BNB:</b> <code>{bnb:.4f} BNB</code>\n"
            "▸ <b>Master $QUANT:</b> <code>{qbal:,.2f}</code>\n"
            "━━━━━━━━━━━━━━━━━━━━"
        ),
        "btn_gen_10": "➕ +10",
        "btn_gen_50": "➕ +50",
        "btn_gen_200": "➕ +200",
        "btn_disperse": "💸 Disperse BNB",
        "btn_sweep": "🧹 Sweep to Master",
        "gen_done": "✅ Created <b>{added}</b> wallets (<code>{total}/1000</code>).",
        "gen_limit": "⚠️ Vault is at the <b>1,000</b> wallet limit.",
        "ask_disperse": (
            "💸 <b>MANUAL BNB DISPERSE</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "▸ <b>Format:</b> <code>bnb_each  wallet_count</code>\n"
            "▸ <b>Example:</b> <code>0.005 20</code>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "<i>➜ Sends 0.005 BNB from #1 to 20 sub-wallets.</i>"
        ),
        "trade_menu": (
            "⚡ <b>SELECTIVE TRADE ($QUANT)</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "▸ <b>1.</b> Wallet count\n"
            "▸ <b>2.</b> Wallet selection\n"
            "▸ <b>3.</b> USD amount (Buy) or % (Sell)\n"
            "▸ <b>Batch Size:</b> <code>{batch}</code> wallets/group\n"
            "▸ <b>Slippage:</b> <code>{slippage:.2f}%</code>\n"
            "━━━━━━━━━━━━━━━━━━━━"
        ),
        "btn_batch_buy": "🟢 Buy $QUANT",
        "btn_batch_sell": "🔴 Sell $QUANT",
        "ask_wallet_count": (
            "{icon} <b>STEP 1/3 · WALLET COUNT</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "▸ <b>Range:</b> <code>1</code> to <code>1000</code>\n"
            "▸ <b>Example:</b> <code>5</code>\n"
            "━━━━━━━━━━━━━━━━━━━━"
        ),
        "pick_wallet_mode": (
            "{icon} <b>STEP 2/3 · SELECT WALLETS</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "▸ <b>Count:</b> <code>{count}</code> wallets\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "<i>➜ Pick how to select them:</i>"
        ),
        "btn_pick_first": "🔢 First {count}",
        "btn_pick_random": "🎲 Random {count}",
        "btn_pick_custom": "🎯 Custom IDs",
        "ask_custom_ids": (
            "🎯 <b>CUSTOM WALLET IDs</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "▸ <b>Max IDs:</b> <code>{count}</code>\n"
            "▸ <b>Example:</b> <code>1,2,4,7</code>\n"
            "━━━━━━━━━━━━━━━━━━━━"
        ),
        "ask_buy_usd": (
            "🟢 <b>STEP 3/3 · BUY AMOUNT (USD)</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "▸ <b>Wallets:</b> <code>{count}</code> ({mode_label})\n"
            "▸ <b>Example:</b> <code>25</code> or <code>$25</code>\n"
            "━━━━━━━━━━━━━━━━━━━━"
        ),
        "ask_sell_pct": (
            "🔴 <b>STEP 3/3 · SELL SHARE (%)</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "▸ <b>Wallets:</b> <code>{count}</code> ({mode_label})\n"
            "▸ <b>Range &amp; Ex.:</b> <code>1</code>–<code>100</code> · <code>100</code>\n"
            "━━━━━━━━━━━━━━━━━━━━"
        ),
        "confirm_buy": (
            "🛡️ <b>CONFIRM BUY</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "▸ <b>Wallets:</b> <code>{count}</code> ({mode_label})\n"
            "▸ <b>Spend:</b> <code>${usd:.2f} USD</code>\n"
            "▸ <b>Est. BNB:</b> <code>{total_bnb:.5f} BNB</code>\n"
            "▸ <b>Per Wallet:</b> <code>{each_bnb:.5f} BNB</code> (~<code>${each_usd:.2f}</code>)\n"
            "▸ <b>Groups:</b> <code>{groups}</code> (up to <code>{batch}</code>/group)\n"
            "▸ <b>Max Slippage:</b> <code>{slippage:.2f}%</code>\n"
            "━━━━━━━━━━━━━━━━━━━━"
        ),
        "confirm_sell": (
            "🛡️ <b>CONFIRM SELL</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "▸ <b>Wallets:</b> <code>{count}</code> ({mode_label})\n"
            "▸ <b>Sell Share:</b> <code>{pct}%</code> $QUANT/wallet\n"
            "▸ <b>Groups:</b> <code>{groups}</code> (up to <code>{batch}</code>/group)\n"
            "▸ <b>Max Slippage:</b> <code>{slippage:.2f}%</code>\n"
            "━━━━━━━━━━━━━━━━━━━━"
        ),
        "btn_approve": "✅ Execute",
        "btn_cancel": "❌ Cancel",
        "exec_start": "⏳ Starting group-by-group execution on <b>{count}</b> wallets (<code>{groups}</code> groups)...",
        "insufficient_fund_up": (
            "💸 <b>INSUFFICIENT BNB — FUND UP REQUIRED</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "▸ <b>Funded Wallets:</b> <code>0/{total}</code> ready\n"
            "▸ <b>Needed / Wallet:</b> <code>{need_bnb:.5f} BNB</code> (~<code>${need_usd:.2f}</code>)\n"
            "▸ <b>Master BNB:</b> <code>{master_bnb:.5f} BNB</code>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "<i>➜ Fund your Master/target wallets or reduce buy size/wallet count, then try again.</i>"
        ),
        "exec_done": (
            "✅ <b>EXECUTION COMPLETE</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "▸ <b>Groups Run:</b> <code>{groups_done}/{groups_total}</code>\n"
            "▸ <b>Success:</b> <code>{ok}/{total}</code>\n"
            "▸ <b>Skipped (Low BNB):</b> <code>{low_bnb}</code>\n"
            "▸ <b>Other Failed:</b> <code>{fail}</code>\n"
            "▸ <b>Tx:</b> {tx_link}\n"
            "{fund_note}"
            "━━━━━━━━━━━━━━━━━━━━"
        ),
        "intel_loading": "🧠 Loading <code>$QUANT</code> market data...",
        "intel_report": (
            "🧠 <b>$QUANT MARKET INTEL</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "▸ <b>Price:</b> <code>${price}</code>\n"
            "▸ <b>MCap / FDV:</b> <code>${mcap:,.0f}</code>\n"
            "▸ <b>Liquidity:</b> <code>${liq:,.2f}</code>\n"
            "▸ <b>Vol (24h/1h):</b> <code>${vol24:,.2f}</code> / <code>${vol1:,.2f}</code>\n"
            "▸ <b>Txns (24h):</b> <code>{buys}B</code> · <code>{sells}S</code>\n"
            "▸ <b>Chg (1h/24h):</b> <code>{chg1}%</code> / <code>{chg24}%</code>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "<b>Notes</b>\n{assessment}"
        ),
        "pnl_loading": "📊 Calculating <code>$QUANT</code> live info, progress &amp; PnL...",
        "pnl_report": (
            "📊 <b>ALFAQUANT LIVE &amp; PnL</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "▸ <b>Live Price:</b> <code>${price:.8f}</code>\n"
            "▸ <b>MCap / Liq:</b> <code>${mcap:,.0f}</code> / <code>${liq:,.0f}</code>\n"
            "▸ <b>Vault Progress:</b> <code>{holders}/{wallets}</code> holding\n"
            "▸ <b>Vault $QUANT:</b> <code>{vault_quant:,.2f}</code> (<code>${vault_usd:,.2f}</code>)\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "▸ <b>Total Buy Cost:</b> <code>${buy_usd:,.2f}</code>\n"
            "▸ <b>Realized Sells:</b> <code>${sell_usd:,.2f}</code>\n"
            "▸ <b>Unrealized Value:</b> <code>${vault_usd:,.2f}</code>\n"
            "▸ <b>Net PnL:</b> <code>{pnl_sign}${pnl_usd:,.2f}</code> (<code>{pnl_pct:+.2f}%</code>)\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "<b>Price Trend (Recent Snapshots)</b>\n<pre>{chart}</pre>\n"
            "▸ <b>Feed:</b> <code>{source}</code>"
        ),
        "btn_refresh_pnl": "🔄 Refresh PnL",
        "security_menu": (
            "🔐 <b>SECURITY</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "▸ <b>Vault Cipher:</b> AES-256 (Fernet)\n"
            "▸ <b>Slippage:</b> <code>{slippage:.2f}%</code>\n"
            "▸ <b>Batch Size:</b> <code>{batch}</code>\n"
            "▸ <b>Owner ID:</b> <code>{owner}</code>\n"
            "▸ <b>Engine:</b> <code>{status}</code>\n"
            "━━━━━━━━━━━━━━━━━━━━"
        ),
        "btn_pause": "🛑 Toggle Pause",
        "btn_export": "📥 Export Keys (JSON)",
        "export_warn": "🔐 <b>Key Backup</b> — Save offline and delete this message.",
        "alert_tx": (
            "📡 <b>$QUANT ALERT</b>\n"
            "▸ <b>Type:</b> {kind}\n"
            "▸ <b>Amount:</b> <code>{amount:,.2f} $QUANT</code>\n"
            "▸ <b>Wallet:</b> <code>{wallet}</code>\n"
            "▸ <b>Tx:</b> <a href=\"https://bscscan.com/tx/{tx}\">BscScan</a>"
        ),
    },
    "tr": {
        "unauthorized": "⛔ <b>Erişim Reddedildi</b>\n<i>Yalnızca doğrulanmış AlfaQuant AI kurucusuna özeldir.</i>",
        "paused_warn": "🛑 <b>Acil Durdurma Aktif</b>\nÖnce <b>Güvenlik</b> menüsünden açın.",
        "welcome": (
            "⚡ <b>ALFAQUANT AI</b> · <code>BNB MAINNET</code>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "▸ <b>Token:</b> <code>$QUANT</code> (<code>{ca}</code>)\n"
            "▸ <b>Kasa:</b> <code>{count}/1000</code> · <b>Kayma:</b> <code>{slippage:.2f}%</code>\n"
            "▸ <b>Motor:</b> <code>{status}</code> · <b>Uyarı:</b> <code>{monitor}</code>\n"
            "▸ <b>Dil:</b> Türkçe 🇹🇷\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "<i>➜ Bir modül seçin:</i>"
        ),
        "btn_master": "🏦 Ana Cüzdan",
        "btn_wallets": "👛 Cüzdanlar ({count}/1000)",
        "btn_trade": "⚡ Al / Sat",
        "btn_intel": "🧠 Piyasa",
        "btn_pnl": "📊 Canlı & PnL",
        "btn_monitor": "📡 Uyarı: {status}",
        "btn_security": "🔐 Güvenlik",
        "btn_lang": "🌐 EN / TR",
        "btn_back": "⬅️ Ana Panel",
        "master_setup": (
            "🏦 <b>ANA CÜZDAN KURULUMU</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "▸ <b>Durum:</b> Henüz kurulmadı\n"
            "▸ <b>Ağ:</b> BNB Smart Chain\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "<i>➜ Yeni BNB cüzdanı oluşturun veya içe aktarın:</i>"
        ),
        "btn_create_master": "✨ Yeni BNB Cüzdan Oluştur",
        "btn_import_master": "📥 BNB Cüzdan İçe Aktar",
        "ask_import_key": (
            "📥 <b>BNB CÜZDAN İÇE AKTAR</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "▸ <b>Girdi:</b> Özel anahtar (<code>0x...</code> veya 64 hex)\n"
            "▸ <b>Güvenlik:</b> AES-256 şifreli\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "<i>➜ Gönderdikten sonra mesajınızı silin.</i>"
        ),
        "master_ready_created": (
            "✅ <b>BNB ANA CÜZDAN HAZIR</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "▸ <b>Adres:</b> <code>{master}</code>\n"
            "▸ <b>Ağ:</b> BNB Smart Chain\n"
            "━━━━━━━━━━━━━━━━━━━━"
        ),
        "master_ready_imported": (
            "✅ <b>BNB CÜZDAN İÇE AKTARILDI</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "▸ <b>Adres:</b> <code>{master}</code>\n"
            "▸ <b>Ağ:</b> BNB Smart Chain\n"
            "━━━━━━━━━━━━━━━━━━━━"
        ),
        "master_menu": (
            "🏦 <b>ANA CÜZDAN (#1)</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "▸ <b>Adres:</b> <code>{master}</code>\n"
            "▸ <b>BNB:</b> <code>{bnb:.5f} BNB</code>\n"
            "▸ <b>$QUANT:</b> <code>{qbal:,.2f}</code>\n"
            "━━━━━━━━━━━━━━━━━━━━"
        ),
        "btn_withdraw_main": "📤 Tümünü Ana Hesaba Çek",
        "ask_withdraw_addr": (
            "📤 <b>ANA HESABA ÇEKİM</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "▸ <b>Gönderin:</b> Hedef <code>0x...</code> adresi\n"
            "▸ <b>Aktarılır:</b> Tüm <code>$QUANT</code> + kalan BNB\n"
            "━━━━━━━━━━━━━━━━━━━━"
        ),
        "confirm_withdraw": (
            "🛡️ <b>ÇEKİM ONAYI</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "▸ <b>Kaynak:</b> <code>{master}</code>\n"
            "▸ <b>Hedef:</b> <code>{dest}</code>\n"
            "▸ <b>$QUANT:</b> <code>{qbal:,.2f}</code>\n"
            "▸ <b>Tahmini BNB:</b> <code>{est_bnb:.5f} BNB</code>\n"
            "━━━━━━━━━━━━━━━━━━━━"
        ),
        "btn_confirm_withdraw": "✅ Tümünü Çekmeyi Onayla",
        "withdraw_done": (
            "✅ <b>ÇEKİM TAMAMLANDI</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "▸ <b>Hedef:</b> <code>{dest}</code>\n"
            "▸ <b>$QUANT:</b> <code>{qbal:,.2f}</code>\n"
            "▸ <b>BNB:</b> <code>{bnb:.5f} BNB</code>\n"
            "▸ <b>İşlem:</b> {tx_link}\n"
            "━━━━━━━━━━━━━━━━━━━━"
        ),
        "wallet_menu": (
            "👛 <b>CÜZDAN KASASI</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "▸ <b>Cüzdan:</b> <code>{count}/1000</code>\n"
            "▸ <b>Ana (#1):</b> <code>{master}</code>\n"
            "▸ <b>Ana BNB:</b> <code>{bnb:.4f} BNB</code>\n"
            "▸ <b>Ana $QUANT:</b> <code>{qbal:,.2f}</code>\n"
            "━━━━━━━━━━━━━━━━━━━━"
        ),
        "btn_gen_10": "➕ +10",
        "btn_gen_50": "➕ +50",
        "btn_gen_200": "➕ +200",
        "btn_disperse": "💸 BNB Dağıt",
        "btn_sweep": "🧹 Ana Cüzdana Topla",
        "gen_done": "✅ <b>{added}</b> cüzdan eklendi (<code>{total}/1000</code>).",
        "gen_limit": "⚠️ Kasa <b>1.000</b> cüzdan sınırında.",
        "ask_disperse": (
            "💸 <b>MANUEL BNB DAĞITIM</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "▸ <b>Format:</b> <code>cuzdan_basi_bnb  adet</code>\n"
            "▸ <b>Örnek:</b> <code>0.005 20</code>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "<i>➜ #1'den 20 alt cüzdana 0.005 BNB gönderir.</i>"
        ),
        "trade_menu": (
            "⚡ <b>SEÇİMLİ İŞLEM ($QUANT)</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "▸ <b>1.</b> Cüzdan adedi\n"
            "▸ <b>2.</b> Seçim yöntemi\n"
            "▸ <b>3.</b> USD tutarı (Al) veya % (Sat)\n"
            "▸ <b>Grup Boyutu:</b> <code>{batch}</code> cüzdan/grup\n"
            "▸ <b>Kayma:</b> <code>{slippage:.2f}%</code>\n"
            "━━━━━━━━━━━━━━━━━━━━"
        ),
        "btn_batch_buy": "🟢 $QUANT Al",
        "btn_batch_sell": "🔴 $QUANT Sat",
        "ask_wallet_count": (
            "{icon} <b>ADIM 1/3 · CÜZDAN ADEDİ</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "▸ <b>Aralık:</b> <code>1</code> - <code>1000</code>\n"
            "▸ <b>Örnek:</b> <code>5</code>\n"
            "━━━━━━━━━━━━━━━━━━━━"
        ),
        "pick_wallet_mode": (
            "{icon} <b>ADIM 2/3 · CÜZDAN SEÇİMİ</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "▸ <b>Adet:</b> <code>{count}</code> cüzdan\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "<i>➜ Seçim yöntemini belirleyin:</i>"
        ),
        "btn_pick_first": "🔢 İlk {count}",
        "btn_pick_random": "🎲 Rastgele {count}",
        "btn_pick_custom": "🎯 Özel ID'ler",
        "ask_custom_ids": (
            "🎯 <b>ÖZEL CÜZDAN ID'LERİ</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "▸ <b>Maks. Adet:</b> <code>{count}</code>\n"
            "▸ <b>Örnek:</b> <code>1,2,4,7</code>\n"
            "━━━━━━━━━━━━━━━━━━━━"
        ),
        "ask_buy_usd": (
            "🟢 <b>ADIM 3/3 · ALIM TUTARI (USD)</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "▸ <b>Cüzdan:</b> <code>{count}</code> ({mode_label})\n"
            "▸ <b>Örnek:</b> <code>25</code> veya <code>$25</code>\n"
            "━━━━━━━━━━━━━━━━━━━━"
        ),
        "ask_sell_pct": (
            "🔴 <b>ADIM 3/3 · SATIŞ ORANI (%)</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "▸ <b>Cüzdan:</b> <code>{count}</code> ({mode_label})\n"
            "▸ <b>Aralık &amp; Örn.:</b> <code>1</code>-<code>100</code> · <code>100</code>\n"
            "━━━━━━━━━━━━━━━━━━━━"
        ),
        "confirm_buy": (
            "🛡️ <b>ALIM ONAYI</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "▸ <b>Cüzdan:</b> <code>{count}</code> ({mode_label})\n"
            "▸ <b>Tutar:</b> <code>${usd:.2f} USD</code>\n"
            "▸ <b>Tahmini BNB:</b> <code>{total_bnb:.5f} BNB</code>\n"
            "▸ <b>Cüzdan Başı:</b> <code>{each_bnb:.5f} BNB</code> (~<code>${each_usd:.2f}</code>)\n"
            "▸ <b>Gruplar:</b> <code>{groups}</code> (en fazla <code>{batch}</code>/grup)\n"
            "▸ <b>Maks. Kayma:</b> <code>{slippage:.2f}%</code>\n"
            "━━━━━━━━━━━━━━━━━━━━"
        ),
        "confirm_sell": (
            "🛡️ <b>SATIŞ ONAYI</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "▸ <b>Cüzdan:</b> <code>{count}</code> ({mode_label})\n"
            "▸ <b>Satış:</b> Cüzdan başı <code>%{pct}</code> $QUANT\n"
            "▸ <b>Gruplar:</b> <code>{groups}</code> (en fazla <code>{batch}</code>/grup)\n"
            "▸ <b>Maks. Kayma:</b> <code>{slippage:.2f}%</code>\n"
            "━━━━━━━━━━━━━━━━━━━━"
        ),
        "btn_approve": "✅ Onayla",
        "btn_cancel": "❌ İptal",
        "exec_start": "⏳ <b>{count}</b> cüzdanda grup grup (<code>{groups}</code> grup) çalıştırılıyor...",
        "insufficient_fund_up": (
            "💸 <b>YETERSİZ BNB — BAKİYE YÜKLEYİN</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "▸ <b>Hazır Cüzdan:</b> <code>0/{total}</code>\n"
            "▸ <b>Cüzdan Başı Gerekli:</b> <code>{need_bnb:.5f} BNB</code> (~<code>${need_usd:.2f}</code>)\n"
            "▸ <b>Ana Cüzdan BNB:</b> <code>{master_bnb:.5f} BNB</code>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "<i>➜ Cüzdanlara BNB yükleyin veya tutarı/cüzdan sayısını azaltıp tekrar deneyin.</i>"
        ),
        "exec_done": (
            "✅ <b>İŞLEM TAMAMLANDI</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "▸ <b>Grup:</b> <code>{groups_done}/{groups_total}</code>\n"
            "▸ <b>Başarılı:</b> <code>{ok}/{total}</code>\n"
            "▸ <b>Düşük BNB Atlanan:</b> <code>{low_bnb}</code>\n"
            "▸ <b>Diğer Hata:</b> <code>{fail}</code>\n"
            "▸ <b>İşlem:</b> {tx_link}\n"
            "{fund_note}"
            "━━━━━━━━━━━━━━━━━━━━"
        ),
        "intel_loading": "🧠 <code>$QUANT</code> piyasa verileri çekiliyor...",
        "intel_report": (
            "🧠 <b>$QUANT PİYASA ANALİZİ</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "▸ <b>Fiyat:</b> <code>${price}</code>\n"
            "▸ <b>MCap / FDV:</b> <code>${mcap:,.0f}</code>\n"
            "▸ <b>Likidite:</b> <code>${liq:,.2f}</code>\n"
            "▸ <b>Hacim (24s/1s):</b> <code>${vol24:,.2f}</code> / <code>${vol1:,.2f}</code>\n"
            "▸ <b>İşlem (24s):</b> <code>{buys}A</code> · <code>{sells}S</code>\n"
            "▸ <b>Değ. (1s/24s):</b> <code>{chg1}%</code> / <code>{chg24}%</code>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "<b>Notlar</b>\n{assessment}"
        ),
        "pnl_loading": "📊 <code>$QUANT</code> canlı veri, ilerleme ve PnL hesaplanıyor...",
        "pnl_report": (
            "📊 <b>ALFAQUANT CANLI &amp; PnL</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "▸ <b>Canlı Fiyat:</b> <code>${price:.8f}</code>\n"
            "▸ <b>MCap / Likidite:</b> <code>${mcap:,.0f}</code> / <code>${liq:,.0f}</code>\n"
            "▸ <b>Kasa İlerlemesi:</b> <code>{holders}/{wallets}</code> bakiye tutuyor\n"
            "▸ <b>Kasa $QUANT:</b> <code>{vault_quant:,.2f}</code> (<code>${vault_usd:,.2f}</code>)\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "▸ <b>Toplam Alım Maliyeti:</b> <code>${buy_usd:,.2f}</code>\n"
            "▸ <b>Gerçekleşen Satış:</b> <code>${sell_usd:,.2f}</code>\n"
            "▸ <b>Açık Pozisyon Değeri:</b> <code>${vault_usd:,.2f}</code>\n"
            "▸ <b>Net PnL:</b> <code>{pnl_sign}${pnl_usd:,.2f}</code> (<code>{pnl_pct:+.2f}%</code>)\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "<b>Fiyat Grafiği (Son Kayıtlar)</b>\n<pre>{chart}</pre>\n"
            "▸ <b>Kaynak:</b> <code>{source}</code>"
        ),
        "btn_refresh_pnl": "🔄 PnL Yenile",
        "security_menu": (
            "🔐 <b>GÜVENLİK</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "▸ <b>Şifreleme:</b> AES-256 (Fernet)\n"
            "▸ <b>Kayma:</b> <code>{slippage:.2f}%</code>\n"
            "▸ <b>Grup Boyutu:</b> <code>{batch}</code>\n"
            "▸ <b>Kurucu ID:</b> <code>{owner}</code>\n"
            "▸ <b>Motor:</b> <code>{status}</code>\n"
            "━━━━━━━━━━━━━━━━━━━━"
        ),
        "btn_pause": "🛑 Durdur / Aç",
        "btn_export": "📥 Anahtarlar (JSON)",
        "export_warn": "🔐 <b>Anahtar Yedeği</b> — Çevrimdışı saklayın ve silin.",
        "alert_tx": (
            "📡 <b>$QUANT UYARI</b>\n"
            "▸ <b>Tür:</b> {kind}\n"
            "▸ <b>Miktar:</b> <code>{amount:,.2f} $QUANT</code>\n"
            "▸ <b>Cüzdan:</b> <code>{wallet}</code>\n"
            "▸ <b>İşlem:</b> <a href=\"https://bscscan.com/tx/{tx}\">BscScan</a>"
        ),
    },
}


# ================= DATABASE & VAULT =================
def init_db():
    db_dir = os.path.dirname(DB_PATH)
    if db_dir:
        os.makedirs(db_dir, exist_ok=True)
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
    c.execute(
        """CREATE TABLE IF NOT EXISTS trade_ledger (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            side TEXT NOT NULL,
            usd_val REAL NOT NULL,
            bnb_val REAL NOT NULL,
            wallets_ok INTEGER NOT NULL,
            tx_hash TEXT NOT NULL,
            created_at INTEGER NOT NULL
        )"""
    )
    c.execute(
        """CREATE TABLE IF NOT EXISTS price_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            price_usd REAL NOT NULL,
            recorded_at INTEGER NOT NULL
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


def record_trade_event(side: str, usd_val: float, bnb_val: float, wallets_ok: int, tx_hash: str):
    if wallets_ok <= 0:
        return
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute(
        "INSERT INTO trade_ledger (side, usd_val, bnb_val, wallets_ok, tx_hash, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (side, float(usd_val), float(bnb_val), int(wallets_ok), tx_hash or "", int(time.time())),
    )
    conn.commit()
    conn.close()


def get_ledger_totals() -> tuple[float, float]:
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT COALESCE(SUM(usd_val), 0) FROM trade_ledger WHERE side = 'BUY'")
    buy_usd = float(c.fetchone()[0] or 0.0)
    c.execute("SELECT COALESCE(SUM(usd_val), 0) FROM trade_ledger WHERE side = 'SELL'")
    sell_usd = float(c.fetchone()[0] or 0.0)
    conn.close()
    return buy_usd, sell_usd


def record_price_point(price_usd: float):
    if price_usd <= 0:
        return
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT price_usd, recorded_at FROM price_history ORDER BY id DESC LIMIT 1")
    last = c.fetchone()
    now = int(time.time())
    if not last or (now - int(last[1])) >= 20 or abs(float(last[0]) - price_usd) / max(float(last[0]), 1e-12) > 0.002:
        c.execute("INSERT INTO price_history (price_usd, recorded_at) VALUES (?, ?)", (float(price_usd), now))
        c.execute("DELETE FROM price_history WHERE id NOT IN (SELECT id FROM price_history ORDER BY id DESC LIMIT 20)")
        conn.commit()
    conn.close()


def get_price_history(limit: int = 12) -> list[float]:
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT price_usd FROM price_history ORDER BY id DESC LIMIT ?", (limit,))
    rows = c.fetchall()
    conn.close()
    return [float(r[0]) for r in reversed(rows) if float(r[0]) > 0]


def render_ascii_chart(values: list[float], height: int = 6) -> str:
    if len(values) < 2:
        return "Collecting snapshots... tap Refresh PnL again shortly."
    lo = min(values)
    hi = max(values)
    span = hi - lo if hi > lo else max(hi * 0.01, 1e-9)
    bars = " .:-=+*#%@"
    lines = []
    for row in range(height - 1, -1, -1):
        thresh = lo + (row / max(1, height - 1)) * span
        chars = []
        for v in values:
            if v >= thresh:
                idx = min(len(bars) - 1, int(((v - lo) / span) * (len(bars) - 1)))
                chars.append(bars[max(1, idx)])
            else:
                chars.append(" ")
        lines.append("".join(chars))
    lines.append(f"L:${lo:.6f}  H:${hi:.6f}")
    return "\n".join(lines)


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


def create_or_set_master_wallet(priv_key_hex: str | None = None) -> tuple[int, str]:
    if priv_key_hex:
        clean = priv_key_hex.strip()
        if not clean.startswith("0x"):
            clean = f"0x{clean}"
        acct = Account.from_key(clean)
        raw_pk = acct.key.hex()
    else:
        acct = Account.create()
        raw_pk = acct.key.hex()

    enc = cipher.encrypt(raw_pk.encode()).decode()
    now = int(time.time())
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT id, address FROM wallets ORDER BY id ASC LIMIT 1")
    first = c.fetchone()
    if first:
        wid = first[0]
        c.execute(
            "UPDATE wallets SET address = ?, enc_key = ?, created_at = ? WHERE id = ?",
            (acct.address, enc, now, wid),
        )
    else:
        c.execute(
            "INSERT INTO wallets (address, enc_key, created_at) VALUES (?, ?, ?)",
            (acct.address, enc, now),
        )
        wid = c.lastrowid
    conn.commit()
    conn.close()
    return wid, acct.address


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


def slippage_pct() -> float:
    return SLIPPAGE_BPS / 100.0


def group_count(total_items: int) -> int:
    if total_items <= 0:
        return 0
    return (total_items + BATCH_SIZE - 1) // BATCH_SIZE


def iter_groups(items: list, size: int = BATCH_SIZE):
    for i in range(0, len(items), size):
        yield items[i : i + size]


def quote_min_out(amount_in_wei: int, path: list[str]) -> int:
    if amount_in_wei <= 0:
        raise ValueError("Amount in must be positive")
    amounts = router_contract.functions.getAmountsOut(amount_in_wei, path).call()
    if not amounts or len(amounts) < 2 or amounts[-1] <= 0:
        raise RuntimeError("PancakeSwap V2 quote returned zero output; pool may not exist or lack liquidity")
    return (amounts[-1] * (10000 - SLIPPAGE_BPS)) // 10000


def is_founder(update: Update) -> bool:
    user = update.effective_user
    return bool(user and OWNER_ID != 0 and user.id == OWNER_ID)


def format_tx_link(tx_hash: str) -> str:
    if not tx_hash:
        return "<code>N/A</code>"
    norm = tx_hash if tx_hash.startswith("0x") else f"0x{tx_hash}"
    label = "BscScan'de Gör" if get_setting("lang", "en") == "tr" else "View on BscScan"
    return f'<a href="https://bscscan.com/tx/{norm}">{label}</a>'


def resolve_selected_wallets(draft: dict, holding_only: bool = False):
    all_wallets = get_wallets(limit=1000)
    count = draft.get("count", 1)
    mode = draft.get("mode", "first")
    custom_ids = draft.get("custom_ids", [])

    if holding_only:
        pool = []
        for idx, (wid, addr, pk) in enumerate(all_wallets, start=1):
            try:
                if token_contract.functions.balanceOf(addr).call() > 0:
                    pool.append((idx, wid, addr, pk))
            except Exception as err:
                log_dedup_error("Holding check", err)
    else:
        if len(all_wallets) < count:
            generate_wallets(count - len(all_wallets))
            all_wallets = get_wallets(limit=1000)
        pool = [(idx, wid, addr, pk) for idx, (wid, addr, pk) in enumerate(all_wallets, start=1)]

    if mode == "custom" and custom_ids:
        id_set = set(custom_ids)
        picked = [
            (wid, addr, pk)
            for slot_idx, wid, addr, pk in pool
            if (wid in id_set or slot_idx in id_set)
        ][:count]
        return picked if picked else [(wid, addr, pk) for _, wid, addr, pk in pool[:count]]

    if mode == "random":
        chosen = random.sample(pool, min(count, len(pool)))
        return [(wid, addr, pk) for _, wid, addr, pk in chosen]

    return [(wid, addr, pk) for _, wid, addr, pk in pool[:count]]


# ================= KEYBOARDS =================
def main_menu_kb() -> InlineKeyboardMarkup:
    count = get_wallet_count()
    mon = get_setting("monitor", "ON")
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(t("btn_master"), callback_data="menu_master"),
            InlineKeyboardButton(t("btn_wallets").format(count=count), callback_data="menu_wallets"),
        ],
        [
            InlineKeyboardButton(t("btn_trade"), callback_data="menu_trade"),
            InlineKeyboardButton(t("btn_pnl"), callback_data="menu_pnl"),
        ],
        [
            InlineKeyboardButton(t("btn_intel"), callback_data="menu_intel"),
            InlineKeyboardButton(t("btn_monitor").format(status=mon), callback_data="toggle_monitor"),
        ],
        [
            InlineKeyboardButton(t("btn_lang"), callback_data="toggle_lang"),
            InlineKeyboardButton(t("btn_security"), callback_data="menu_security"),
        ],
    ])


def pnl_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(t("btn_refresh_pnl"), callback_data="menu_pnl"),
            InlineKeyboardButton(t("btn_back"), callback_data="main_menu"),
        ]
    ])


def master_setup_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(t("btn_create_master"), callback_data="create_master_wallet"),
            InlineKeyboardButton(t("btn_import_master"), callback_data="ask_import_master"),
        ],
        [InlineKeyboardButton(t("btn_back"), callback_data="main_menu")],
    ])


def master_menu_kb(has_wallet: bool = True) -> InlineKeyboardMarkup:
    rows = []
    if has_wallet:
        rows.append([InlineKeyboardButton(t("btn_withdraw_main"), callback_data="ask_withdraw_main")])
    rows.append([InlineKeyboardButton(t("btn_back"), callback_data="main_menu")])
    return InlineKeyboardMarkup(rows)


def confirm_withdraw_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(t("btn_confirm_withdraw"), callback_data="confirm_withdraw_main"),
            InlineKeyboardButton(t("btn_cancel"), callback_data="menu_master"),
        ]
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
            InlineKeyboardButton(t("btn_batch_buy"), callback_data="start_buy_flow"),
            InlineKeyboardButton(t("btn_batch_sell"), callback_data="start_sell_flow"),
        ],
        [InlineKeyboardButton(t("btn_back"), callback_data="main_menu")],
    ])


def wallet_mode_kb(count: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(t("btn_pick_first").format(count=count), callback_data="pick_mode_first"),
            InlineKeyboardButton(t("btn_pick_random").format(count=count), callback_data="pick_mode_random"),
        ],
        [InlineKeyboardButton(t("btn_pick_custom"), callback_data="pick_mode_custom")],
        [InlineKeyboardButton(t("btn_cancel"), callback_data="menu_trade")],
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
                    price = float(data[0].get("priceUsd") or 0)
                    if price > 0:
                        return price
    except Exception as err:
        log_dedup_error("BNB price fetch", err)
    return 600.0


async def fetch_quant_market_snapshot() -> dict | None:
    urls = [
        f"https://api.dexscreener.com/token-pairs/v1/bsc/{QUANT_CA}",
        f"https://api.dexscreener.com/latest/dex/tokens/{QUANT_CA}",
    ]
    pairs = []

    try:
        async with aiohttp.ClientSession() as session:
            for url in urls:
                try:
                    async with session.get(url, timeout=10) as resp:
                        if resp.status != 200:
                            continue
                        data = await resp.json()
                    if isinstance(data, list) and data:
                        pairs = data
                        break
                    if isinstance(data, dict) and isinstance(data.get("pairs"), list) and data["pairs"]:
                        pairs = data["pairs"]
                        break
                except Exception as err:
                    log_dedup_error("DexScreener endpoint", err)
    except Exception as err:
        log_dedup_error("QUANT market fetch", err)

    if pairs:
        pair = max(pairs, key=lambda p: float(((p.get("liquidity") or {}).get("usd")) or 0))
        price = float(pair.get("priceUsd") or 0)
        if price > 0:
            record_price_point(price)
        return {
            "price": price,
            "price_raw": str(pair.get("priceUsd") or f"{price:.8f}"),
            "mcap": float(pair.get("marketCap") or pair.get("fdv") or 0),
            "liq": float(((pair.get("liquidity") or {}).get("usd")) or 0),
            "vol24": float(((pair.get("volume") or {}).get("h24")) or 0),
            "vol1": float(((pair.get("volume") or {}).get("h1")) or 0),
            "buys": int((((pair.get("txns") or {}).get("h24") or {}).get("buys")) or 0),
            "sells": int((((pair.get("txns") or {}).get("h24") or {}).get("sells")) or 0),
            "chg1": float(((pair.get("priceChange") or {}).get("h1")) or 0),
            "chg24": float(((pair.get("priceChange") or {}).get("h24")) or 0),
            "source": "DexScreener",
        }

    # On-chain fallback: quote 1 $QUANT -> WBNB on PancakeSwap V2 * BNB/USD
    try:
        def chain_quote():
            decimals = token_contract.functions.decimals().call()
            one_token = 10 ** decimals
            amounts = router_contract.functions.getAmountsOut(
                one_token, [QUANT_CA, WBNB_ADDRESS]
            ).call()
            if not amounts or len(amounts) < 2 or amounts[-1] <= 0:
                return 0.0
            return float(w3.from_wei(amounts[-1], "ether"))

        bnb_per_quant = await asyncio.to_thread(chain_quote)
        if bnb_per_quant > 0:
            bnb_usd = await get_bnb_usd_price()
            price = bnb_per_quant * bnb_usd
            if price > 0:
                record_price_point(price)
                return {
                    "price": price,
                    "price_raw": f"{price:.8f}",
                    "mcap": 0.0,
                    "liq": 0.0,
                    "vol24": 0.0,
                    "vol1": 0.0,
                    "buys": 0,
                    "sells": 0,
                    "chg1": 0.0,
                    "chg24": 0.0,
                    "source": "PancakeSwap On-Chain",
                }
    except Exception as err:
        log_dedup_error("On-chain price fallback", err)

    return None


def get_master_balances():
    wallets = get_wallets(limit=1)
    if not wallets:
        return None, 0.0, 0, 0.0, 18
    master_id, master_addr, master_pk = wallets[0]
    bnb_wei = w3.eth.get_balance(master_addr)
    bnb_float = float(w3.from_wei(bnb_wei, "ether"))
    decimals = token_contract.functions.decimals().call()
    q_raw = token_contract.functions.balanceOf(master_addr).call()
    q_float = q_raw / (10 ** decimals)
    return (master_id, master_addr, master_pk), bnb_float, q_raw, q_float, decimals


def sign_and_send(priv_key: str, tx: dict) -> str:
    signed = w3.eth.account.sign_transaction(tx, priv_key)
    tx_hash = w3.eth.send_raw_transaction(signed.raw_transaction).hex()
    norm_hash = tx_hash if tx_hash.startswith("0x") else f"0x{tx_hash}"
    receipt = w3.eth.wait_for_transaction_receipt(norm_hash, timeout=90)
    if receipt is None or receipt.get("status") != 1:
        raise RuntimeError(f"Transaction reverted on-chain: {norm_hash}")
    return norm_hash


def send_bnb_tx(priv_key: str, to_addr: str, amount_wei: int, nonce: int = None) -> str:
    acct = Account.from_key(priv_key)
    if nonce is None:
        nonce = w3.eth.get_transaction_count(acct.address, "pending")
    gas_price = w3.eth.gas_price
    tx = {
        "chainId": CHAIN_ID,
        "nonce": nonce,
        "to": Web3.to_checksum_address(to_addr),
        "value": amount_wei,
        "gas": 21000,
        "gasPrice": gas_price,
    }
    return sign_and_send(priv_key, tx)


def transfer_quant_tx(priv_key: str, to_addr: str, amount_raw: int, nonce: int = None) -> str:
    acct = Account.from_key(priv_key)
    if nonce is None:
        nonce = w3.eth.get_transaction_count(acct.address, "pending")
    gas_price = w3.eth.gas_price
    tx = token_contract.functions.transfer(
        Web3.to_checksum_address(to_addr), amount_raw
    ).build_transaction({
        "chainId": CHAIN_ID,
        "from": acct.address,
        "gas": 100000,
        "gasPrice": gas_price,
        "nonce": nonce,
    })
    return sign_and_send(priv_key, tx)


def swap_bnb_for_quant(priv_key: str, bnb_amount: float) -> str:
    acct = Account.from_key(priv_key)
    amount_in = w3.to_wei(Decimal(str(round(bnb_amount, 8))), "ether")
    if amount_in <= 0:
        raise ValueError("Buy amount too small")
    bnb_bal = w3.eth.get_balance(acct.address)
    gas_price = w3.eth.gas_price
    est_gas_cost = 320000 * gas_price
    if bnb_bal < amount_in + est_gas_cost:
        raise RuntimeError("Insufficient BNB for swap + gas")

    path = [WBNB_ADDRESS, QUANT_CA]
    min_out = quote_min_out(amount_in, path)
    nonce = w3.eth.get_transaction_count(acct.address, "pending")
    deadline = int(time.time()) + 300
    tx = router_contract.functions.swapExactETHForTokensSupportingFeeOnTransferTokens(
        min_out, path, acct.address, deadline
    ).build_transaction({
        "chainId": CHAIN_ID,
        "from": acct.address,
        "value": amount_in,
        "gas": 320000,
        "gasPrice": gas_price,
        "nonce": nonce,
    })
    return sign_and_send(priv_key, tx)


def swap_quant_for_bnb(priv_key: str, percent: int) -> str:
    acct = Account.from_key(priv_key)
    bal = token_contract.functions.balanceOf(acct.address).call()
    if bal <= 0:
        raise ValueError("Zero token balance")
    sell_amount = (bal * percent) // 100
    if sell_amount <= 0:
        raise ValueError("Sell amount zero")

    gas_price = w3.eth.gas_price
    bnb_bal = w3.eth.get_balance(acct.address)
    if bnb_bal < 80000 * gas_price:
        raise RuntimeError("Insufficient BNB for gas on sell")

    path = [QUANT_CA, WBNB_ADDRESS]
    min_bnb_out = quote_min_out(sell_amount, path)
    nonce = w3.eth.get_transaction_count(acct.address, "pending")
    allowance = token_contract.functions.allowance(acct.address, PANCAKE_V2_ROUTER).call()
    if allowance < sell_amount:
        app_tx = token_contract.functions.approve(
            PANCAKE_V2_ROUTER, 2**256 - 1
        ).build_transaction({
            "chainId": CHAIN_ID,
            "from": acct.address,
            "gas": 80000,
            "gasPrice": gas_price,
            "nonce": nonce,
        })
        sign_and_send(priv_key, app_tx)
        nonce += 1

    deadline = int(time.time()) + 300
    tx = router_contract.functions.swapExactTokensForETHSupportingFeeOnTransferTokens(
        sell_amount, min_bnb_out, path, acct.address, deadline
    ).build_transaction({
        "chainId": CHAIN_ID,
        "from": acct.address,
        "gas": 340000,
        "gasPrice": gas_price,
        "nonce": nonce,
    })
    return sign_and_send(priv_key, tx)


# ================= AI MARKET INTELLIGENCE & PnL =================
async def build_intel_report() -> str:
    lang = get_setting("lang", "en")
    snap = await fetch_quant_market_snapshot()
    if not snap:
        return (
            "⚠️ No active DEX pair data found yet for <code>$QUANT</code>."
            if lang == "en"
            else "⚠️ <code>$QUANT</code> için henüz aktif DEX havuz verisi bulunamadı."
        )

    notes = []
    if snap["liq"] < 5000:
        notes.append(
            "▸ <b>Thin Liquidity:</b> Pool under $5k; size orders carefully."
            if lang == "en"
            else "▸ <b>Düşük Likidite:</b> Havuz 5.000$ altında; işlem boyutuna dikkat edin."
        )
    else:
        notes.append(
            "▸ <b>Liquidity:</b> Healthy depth for steady scaling."
            if lang == "en"
            else "▸ <b>Likidite:</b> Düzenli büyüme için yeterli derinlik."
        )

    if snap["sells"] > snap["buys"] * 1.4 and snap["sells"] > 5:
        notes.append(
            "▸ <b>Sell Pressure:</b> Sells outpace buys over 24h."
            if lang == "en"
            else "▸ <b>Satış Baskısı:</b> Son 24 saatte satışlar alımlardan fazla."
        )
    else:
        notes.append(
            "▸ <b>Order Flow:</b> Balanced to buyer-favored activity."
            if lang == "en"
            else "▸ <b>Emir Akışı:</b> Dengeli veya alıcı ağırlıklı görünüm."
        )

    return t("intel_report").format(
        price=html.escape(snap["price_raw"]),
        mcap=snap["mcap"],
        liq=snap["liq"],
        vol24=snap["vol24"],
        vol1=snap["vol1"],
        buys=snap["buys"],
        sells=snap["sells"],
        chg1=snap["chg1"],
        chg24=snap["chg24"],
        assessment="\n".join(notes),
    )


async def build_pnl_report() -> str:
    snap = await fetch_quant_market_snapshot()
    price = snap["price"] if snap else 0.0
    mcap = snap["mcap"] if snap else 0.0
    liq = snap["liq"] if snap else 0.0
    src = snap.get("source", "No Pool / RPC") if snap else "No Pool / RPC"

    def scan_vault_holdings():
        wallets = get_wallets(limit=1000)
        if not wallets:
            return 0, 0, 0.0
        try:
            decimals = token_contract.functions.decimals().call()
        except Exception:
            decimals = 18
        holders = 0
        total_raw = 0
        for grp in iter_groups(wallets, 50):
            for _, addr, _ in grp:
                try:
                    bal = token_contract.functions.balanceOf(addr).call()
                    if bal > 0:
                        holders += 1
                        total_raw += bal
                except Exception as err:
                    log_dedup_error("PnL balance scan", err)
            time.sleep(0.15)
        return holders, len(wallets), total_raw / (10 ** decimals)

    holders, total_wallets, vault_quant = await asyncio.to_thread(scan_vault_holdings)
    vault_usd = vault_quant * price
    buy_usd, sell_usd = get_ledger_totals()
    net_pnl = (sell_usd + vault_usd) - buy_usd
    pnl_pct = (net_pnl / buy_usd * 100.0) if buy_usd > 0 else 0.0
    pnl_sign = "+" if net_pnl >= 0 else "-"
    chart_text = render_ascii_chart(get_price_history(12))

    return t("pnl_report").format(
        price=price,
        mcap=mcap,
        liq=liq,
        holders=holders,
        wallets=total_wallets,
        vault_quant=vault_quant,
        vault_usd=vault_usd,
        buy_usd=buy_usd,
        sell_usd=sell_usd,
        pnl_sign=pnl_sign,
        pnl_usd=abs(net_pnl),
        pnl_pct=pnl_pct,
        chart=html.escape(chart_text),
        source=html.escape(src),
    )


# ================= BACKGROUND ON-CHAIN SURVEILLANCE =================
async def surveillance_job(context: ContextTypes.DEFAULT_TYPE):
    if OWNER_ID == 0 or get_setting("monitor", "ON") != "ON" or get_setting("paused", "ACTIVE") != "ACTIVE":
        return
    last_block = int(get_setting("last_block", "0"))
    try:
        latest = await asyncio.to_thread(lambda: w3.eth.block_number)
        if last_block == 0:
            set_setting("last_block", str(latest))
            return
        if latest <= last_block:
            return
        from_blk = max(last_block + 1, latest - 2)
        if from_blk > latest:
            return
        logs = await asyncio.to_thread(
            lambda: token_contract.events.Transfer().get_logs(from_block=from_blk, to_block=latest)
        )
        decimals = await asyncio.to_thread(lambda: token_contract.functions.decimals().call())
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
        log_dedup_error("Surveillance poll", e)


# ================= DASHBOARD RENDERERS =================
def render_welcome() -> str:
    return t("welcome").format(
        ca=f"{QUANT_CA[:6]}...{QUANT_CA[-4:]}",
        count=get_wallet_count(),
        slippage=slippage_pct(),
        status=get_setting("paused", "ACTIVE"),
        monitor=get_setting("monitor", "ON"),
    )


async def send_welcome_message(target_message, context: ContextTypes.DEFAULT_TYPE):
    caption = render_welcome()
    kb = main_menu_kb()
    if LOGO_PATH and os.path.isfile(LOGO_PATH):
        try:
            with open(LOGO_PATH, "rb") as logo_file:
                await target_message.reply_photo(
                    photo=logo_file,
                    caption=caption,
                    reply_markup=kb,
                    parse_mode="HTML",
                )
            return
        except Exception as e:
            log_dedup_error("Local logo send", e)

    if LOGO_URL:
        try:
            await target_message.reply_photo(
                photo=LOGO_URL,
                caption=caption,
                reply_markup=kb,
                parse_mode="HTML",
            )
            return
        except Exception as e:
            log_dedup_error("Remote LOGO_URL send", e)

    await target_message.reply_text(caption, reply_markup=kb, parse_mode="HTML")


async def edit_or_reply_text(query, text: str, reply_markup=None, parse_mode: str = "HTML"):
    if getattr(query.message, "photo", None):
        try:
            await query.message.delete()
        except Exception:
            pass
        return await query.message.reply_text(
            text,
            reply_markup=reply_markup,
            parse_mode=parse_mode,
        )
    return await query.edit_message_text(
        text,
        reply_markup=reply_markup,
        parse_mode=parse_mode,
    )


async def show_main_menu(query, context: ContextTypes.DEFAULT_TYPE):
    if getattr(query.message, "photo", None):
        try:
            await query.message.delete()
        except Exception:
            pass
        await send_welcome_message(query.message, context)
    else:
        await query.edit_message_text(render_welcome(), reply_markup=main_menu_kb(), parse_mode="HTML")


def render_master_view() -> tuple[str, InlineKeyboardMarkup]:
    master, bnb_bal, _, q_bal, _ = get_master_balances()
    if not master:
        return t("master_setup"), master_setup_kb()
    text = t("master_menu").format(
        master=master[1],
        bnb=bnb_bal,
        qbal=q_bal,
    )
    return text, master_menu_kb(True)


def render_wallets_text() -> str:
    master, bnb_bal, _, q_bal, _ = get_master_balances()
    master_addr = master[1] if master else "None"
    return t("wallet_menu").format(
        count=get_wallet_count(), master=master_addr, bnb=bnb_bal, qbal=q_bal
    )


def describe_selection_mode(draft: dict) -> str:
    mode = draft.get("mode", "first")
    count = draft.get("count", 1)
    tr = get_setting("lang", "en") == "tr"
    if mode == "random":
        return f"Rastgele {count}" if tr else f"Random {count}"
    if mode == "custom":
        ids = ",".join(str(x) for x in draft.get("custom_ids", []))
        return f"ID: {ids}" if ids else ("Özel ID'ler" if tr else "Custom IDs")
    return f"İlk {count}" if tr else f"First {count}"


async def prompt_step3_amount(query_or_msg, context: ContextTypes.DEFAULT_TYPE, is_callback: bool = False):
    draft = context.user_data.get("trade_draft") or {}
    side = draft.get("side", "BUY")
    count = draft.get("count", 1)
    mode_label = describe_selection_mode(draft)
    if side == "BUY":
        context.user_data["state"] = "BUY_STEP3_USD"
        text = t("ask_buy_usd").format(count=count, mode_label=mode_label)
    else:
        context.user_data["state"] = "SELL_STEP3_PCT"
        text = t("ask_sell_pct").format(count=count, mode_label=mode_label)
    if is_callback:
        await edit_or_reply_text(query_or_msg, text, parse_mode="HTML")
    else:
        await query_or_msg.reply_text(text, parse_mode="HTML")


# ================= COMMAND & CALLBACK HANDLERS =================
async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_founder(update):
        await update.message.reply_text(t("unauthorized"), parse_mode="HTML")
        return
    context.user_data.clear()
    await send_welcome_message(update.message, context)


async def wallets_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_founder(update):
        return
    txt = await asyncio.to_thread(render_wallets_text)
    await update.message.reply_text(txt, reply_markup=wallet_menu_kb(), parse_mode="HTML")


async def trade_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_founder(update):
        return
    await update.message.reply_text(
        t("trade_menu").format(slippage=slippage_pct(), batch=BATCH_SIZE),
        reply_markup=trade_menu_kb(),
        parse_mode="HTML",
    )


async def market_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_founder(update):
        return
    msg = await update.message.reply_text(t("intel_loading"), parse_mode="HTML")
    report = await build_intel_report()
    await msg.edit_text(report, reply_markup=main_menu_kb(), parse_mode="HTML")


async def pnl_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_founder(update):
        return
    msg = await update.message.reply_text(t("pnl_loading"), parse_mode="HTML")
    report = await build_pnl_report()
    await msg.edit_text(report, reply_markup=pnl_kb(), parse_mode="HTML")


async def alerts_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_founder(update):
        return
    cur = get_setting("monitor", "ON")
    set_setting("monitor", "OFF" if cur == "ON" else "ON")
    await send_welcome_message(update.message, context)


async def security_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_founder(update):
        return
    text = t("security_menu").format(
        owner=OWNER_ID,
        slippage=slippage_pct(),
        batch=BATCH_SIZE,
        status=get_setting("paused", "ACTIVE"),
    )
    await update.message.reply_text(text, reply_markup=security_menu_kb(), parse_mode="HTML")


async def language_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_founder(update):
        return
    cur = get_setting("lang", "en")
    set_setting("lang", "tr" if cur == "en" else "en")
    await send_welcome_message(update.message, context)


async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not is_founder(update):
        await query.answer("Unauthorized", show_alert=True)
        return
    await query.answer()
    data = query.data

    if data == "main_menu":
        context.user_data.clear()
        await show_main_menu(query, context)

    elif data == "menu_master":
        context.user_data.clear()
        text, kb = await asyncio.to_thread(render_master_view)
        await edit_or_reply_text(query, text, reply_markup=kb, parse_mode="HTML")

    elif data == "create_master_wallet":
        _, master_addr = create_or_set_master_wallet()
        msg = t("master_ready_created").format(master=master_addr)
        await edit_or_reply_text(query, msg, reply_markup=master_menu_kb(True), parse_mode="HTML")

    elif data == "ask_import_master":
        context.user_data["state"] = "IMPORT_MASTER_KEY"
        await edit_or_reply_text(query, t("ask_import_key"), parse_mode="HTML")

    elif data == "ask_withdraw_main":
        if get_setting("paused", "ACTIVE") != "ACTIVE":
            await edit_or_reply_text(query, t("paused_warn"), reply_markup=main_menu_kb(), parse_mode="HTML")
            return
        master, _, _, _, _ = await asyncio.to_thread(get_master_balances)
        if not master:
            await edit_or_reply_text(query, t("master_setup"), reply_markup=master_setup_kb(), parse_mode="HTML")
            return
        context.user_data["state"] = "WITHDRAW_MAIN_ADDR"
        await edit_or_reply_text(query, t("ask_withdraw_addr"), parse_mode="HTML")

    elif data == "confirm_withdraw_main":
        if get_setting("paused", "ACTIVE") != "ACTIVE":
            await edit_or_reply_text(query, t("paused_warn"), reply_markup=main_menu_kb(), parse_mode="HTML")
            return
        pending = context.user_data.pop("pending_withdraw", None)
        master, _, q_raw, _, decimals = await asyncio.to_thread(get_master_balances)
        if not pending or not master:
            text, kb = await asyncio.to_thread(render_master_view)
            await edit_or_reply_text(query, text, reply_markup=kb, parse_mode="HTML")
            return

        dest = pending["dest"]
        master_addr, master_pk = master[1], master[2]
        await edit_or_reply_text(query, "⏳ Withdrawing Master Wallet funds to main wallet...", parse_mode="HTML")

        def run_withdraw():
            sent_q = 0.0
            sent_bnb = 0.0
            last_tx = ""
            nonce = w3.eth.get_transaction_count(master_addr, "pending")
            if q_raw > 0:
                tx_q = transfer_quant_tx(master_pk, dest, q_raw, nonce=nonce)
                last_tx = tx_q
                sent_q = q_raw / (10 ** decimals)
                nonce += 1
            gas_price = w3.eth.gas_price
            gas_reserve = 21000 * gas_price * 2
            cur_bnb_wei = w3.eth.get_balance(master_addr)
            sendable_wei = cur_bnb_wei - gas_reserve
            if sendable_wei > 0:
                tx_b = send_bnb_tx(master_pk, dest, sendable_wei, nonce=nonce)
                last_tx = tx_b
                sent_bnb = float(w3.from_wei(sendable_wei, "ether"))
            return sent_q, sent_bnb, last_tx

        try:
            sent_q_float, sent_bnb_float, last_tx = await asyncio.to_thread(run_withdraw)
            done_msg = t("withdraw_done").format(
                dest=dest,
                qbal=sent_q_float,
                bnb=sent_bnb_float,
                tx_link=format_tx_link(last_tx),
            )
            await query.message.reply_text(
                done_msg,
                reply_markup=master_menu_kb(True),
                parse_mode="HTML",
                disable_web_page_preview=True,
            )
        except Exception as e:
            log_dedup_error("Master withdraw", e)
            await query.message.reply_text(
                f"⚠️ Withdrawal failed: <code>{html.escape(str(e))}</code>",
                reply_markup=master_menu_kb(True),
                parse_mode="HTML",
            )

    elif data == "toggle_lang":
        cur = get_setting("lang", "en")
        set_setting("lang", "tr" if cur == "en" else "en")
        await show_main_menu(query, context)

    elif data == "toggle_monitor":
        cur = get_setting("monitor", "ON")
        set_setting("monitor", "OFF" if cur == "ON" else "ON")
        await show_main_menu(query, context)

    elif data == "menu_wallets":
        txt = await asyncio.to_thread(render_wallets_text)
        await edit_or_reply_text(query, txt, reply_markup=wallet_menu_kb(), parse_mode="HTML")

    elif data.startswith("gen_"):
        n = int(data.split("_")[1])
        added = generate_wallets(n)
        msg = (
            t("gen_done").format(added=added, total=get_wallet_count())
            if added > 0
            else t("gen_limit")
        )
        await edit_or_reply_text(query, msg, reply_markup=wallet_menu_kb(), parse_mode="HTML")

    elif data == "ask_disperse":
        context.user_data["state"] = "DISPERSE"
        await edit_or_reply_text(query, t("ask_disperse"), parse_mode="HTML")

    elif data == "sweep_all":
        wallets = get_wallets(limit=1000)
        if len(wallets) < 2:
            await edit_or_reply_text(query, "⚠️ Need at least 2 wallets.", reply_markup=wallet_menu_kb())
            return

        def run_sweep():
            master_addr = wallets[0][1]
            ok_cnt = 0
            gas_cost = 21000 * w3.eth.gas_price
            for grp in iter_groups(wallets[1:], BATCH_SIZE):
                for _, addr, pk in grp:
                    try:
                        bal = w3.eth.get_balance(addr)
                        if bal > gas_cost * 2:
                            send_bnb_tx(pk, master_addr, bal - gas_cost)
                            ok_cnt += 1
                    except Exception as err:
                        log_dedup_error("Sweep", err)
                time.sleep(min(BATCH_PAUSE_SEC, 0.8))
            return ok_cnt, master_addr

        ok, master_addr = await asyncio.to_thread(run_sweep)
        await edit_or_reply_text(
            query,
            f"🧹 Swept BNB from <b>{ok}</b> wallets to Master (<code>{master_addr[:8]}...</code>).",
            reply_markup=wallet_menu_kb(),
            parse_mode="HTML",
        )

    elif data == "menu_trade":
        context.user_data.clear()
        if get_setting("paused", "ACTIVE") != "ACTIVE":
            await edit_or_reply_text(query, t("paused_warn"), reply_markup=main_menu_kb(), parse_mode="HTML")
            return
        await edit_or_reply_text(
            query,
            t("trade_menu").format(slippage=slippage_pct(), batch=BATCH_SIZE),
            reply_markup=trade_menu_kb(),
            parse_mode="HTML",
        )

    elif data in ("start_buy_flow", "start_sell_flow"):
        if get_setting("paused", "ACTIVE") != "ACTIVE":
            await edit_or_reply_text(query, t("paused_warn"), reply_markup=main_menu_kb(), parse_mode="HTML")
            return
        side = "BUY" if data == "start_buy_flow" else "SELL"
        context.user_data["trade_draft"] = {"side": side}
        context.user_data["state"] = "TRADE_STEP1_COUNT"
        icon = "🟢" if side == "BUY" else "🔴"
        await edit_or_reply_text(query, t("ask_wallet_count").format(icon=icon), parse_mode="HTML")

    elif data in ("pick_mode_first", "pick_mode_random", "pick_mode_custom"):
        draft = context.user_data.get("trade_draft") or {}
        side = draft.get("side", "BUY")
        count = draft.get("count", 1)
        if data == "pick_mode_first":
            draft["mode"] = "first"
            context.user_data["trade_draft"] = draft
            await prompt_step3_amount(query, context, is_callback=True)
        elif data == "pick_mode_random":
            draft["mode"] = "random"
            context.user_data["trade_draft"] = draft
            await prompt_step3_amount(query, context, is_callback=True)
        else:
            draft["mode"] = "custom"
            context.user_data["trade_draft"] = draft
            context.user_data["state"] = "TRADE_STEP2_CUSTOM_IDS"
            await edit_or_reply_text(query, t("ask_custom_ids").format(count=count, side=side), parse_mode="HTML")

    elif data == "confirm_exec":
        if get_setting("paused", "ACTIVE") != "ACTIVE":
            await edit_or_reply_text(query, t("paused_warn"), reply_markup=main_menu_kb(), parse_mode="HTML")
            return
        pending = context.user_data.pop("pending_trade", None)
        if not pending:
            await edit_or_reply_text(
                query,
                t("trade_menu").format(slippage=slippage_pct(), batch=BATCH_SIZE),
                reply_markup=trade_menu_kb(),
                parse_mode="HTML",
            )
            return

        if pending["type"] == "BUY":
            each_bnb = pending["each_bnb"]
            each_usd = pending.get("each_usd", 0.0)
            targets = await asyncio.to_thread(resolve_selected_wallets, pending, False)
            if not targets:
                await edit_or_reply_text(query, "⚠️ No wallets available.", reply_markup=trade_menu_kb())
                return
            all_wallets = get_wallets(limit=1)
            if not all_wallets:
                await edit_or_reply_text(query, t("master_setup"), reply_markup=master_setup_kb(), parse_mode="HTML")
                return

            master_addr, master_pk = all_wallets[0][1], all_wallets[0][2]
            groups = list(iter_groups(targets, BATCH_SIZE))
            await edit_or_reply_text(
                query,
                t("exec_start").format(count=len(targets), groups=len(groups)),
                parse_mode="HTML",
            )

            def precheck_and_fund_group(grp):
                gas_buffer = w3.to_wei(Decimal("0.0015"), "ether")
                each_wei = w3.to_wei(Decimal(str(round(each_bnb, 8))), "ether")
                min_needed = each_wei + gas_buffer
                nonce = w3.eth.get_transaction_count(master_addr, "pending")
                master_bal_wei = w3.eth.get_balance(master_addr)
                reserved_wei = 0
                funded_any = False
                ready = []
                low_bnb = 0

                for wid, addr, pk in grp:
                    try:
                        cur_bal = w3.eth.get_balance(addr)
                        if cur_bal < min_needed and addr.lower() != master_addr.lower():
                            deficit = min_needed - cur_bal
                            avail_master = master_bal_wei - reserved_wei - (25000 * w3.eth.gas_price)
                            if avail_master >= deficit:
                                send_bnb_tx(master_pk, addr, deficit, nonce=nonce)
                                nonce += 1
                                reserved_wei += deficit + (21000 * w3.eth.gas_price)
                                funded_any = True
                                cur_bal = w3.eth.get_balance(addr)
                        if cur_bal >= min_needed:
                            ready.append((wid, addr, pk))
                        else:
                            low_bnb += 1
                    except Exception as err:
                        low_bnb += 1
                        log_dedup_error("Batch balance check", err)

                master_bnb_left = float(w3.from_wei(max(0, w3.eth.get_balance(master_addr)), "ether"))
                return ready, low_bnb, funded_any, master_bnb_left

            def run_group_swaps(ready_wallets):
                ok_c, fail_c, tx_h = 0, 0, ""
                for _, _, pk in ready_wallets:
                    try:
                        tx_h = swap_bnb_for_quant(pk, each_bnb)
                        ok_c += 1
                        time.sleep(random.uniform(0.4, 1.0))
                    except Exception as err:
                        fail_c += 1
                        log_dedup_error("Selective buy", err)
                return ok_c, fail_c, tx_h

            total_ok, total_low_bnb, total_fail, last_tx = 0, 0, 0, ""
            first_ready, first_low, _, master_bnb_rem = await asyncio.to_thread(precheck_and_fund_group, groups[0])

            if len(groups) == 1 and len(first_ready) == 0:
                need_bnb = each_bnb + 0.0015
                await query.message.reply_text(
                    t("insufficient_fund_up").format(
                        total=len(targets),
                        need_bnb=need_bnb,
                        need_usd=each_usd,
                        master_bnb=master_bnb_rem,
                    ),
                    reply_markup=main_menu_kb(),
                    parse_mode="HTML",
                )
                return

            groups_done = 0
            for idx, grp in enumerate(groups):
                if idx == 0:
                    ready, low_c, funded_any, _ = first_ready, first_low, False, master_bnb_rem
                else:
                    ready, low_c, funded_any, _ = await asyncio.to_thread(precheck_and_fund_group, grp)
                if funded_any:
                    await asyncio.sleep(2.5)

                total_low_bnb += low_c
                ok_g, fail_g, tx_g = await asyncio.to_thread(run_group_swaps, ready)
                total_ok += ok_g
                total_fail += fail_g
                if tx_g:
                    last_tx = tx_g
                groups_done += 1

                if len(groups) > 1 and (groups_done % 2 == 0 or groups_done == len(groups)):
                    try:
                        await query.message.edit_text(
                            f"⏳ Group <code>{groups_done}/{len(groups)}</code> · OK: <code>{total_ok}</code> · Low BNB: <code>{total_low_bnb}</code>",
                            parse_mode="HTML",
                        )
                    except Exception:
                        pass

                if groups_done < len(groups):
                    await asyncio.sleep(BATCH_PAUSE_SEC)

            if total_ok == 0 and total_low_bnb > 0:
                need_bnb = each_bnb + 0.0015
                _, m_bnb, _, _, _ = await asyncio.to_thread(get_master_balances)
                await query.message.reply_text(
                    t("insufficient_fund_up").format(
                        total=len(targets),
                        need_bnb=need_bnb,
                        need_usd=each_usd,
                        master_bnb=m_bnb,
                    ),
                    reply_markup=main_menu_kb(),
                    parse_mode="HTML",
                )
                return

            if total_ok > 0:
                record_trade_event("BUY", total_ok * each_usd, total_ok * each_bnb, total_ok, last_tx)

            fund_note = ""
            if total_low_bnb > 0:
                fund_note = f"\n<i>➜ {total_low_bnb} wallet(s) skipped due to low BNB — fund up to include them.</i>"

            await query.message.reply_text(
                t("exec_done").format(
                    groups_done=groups_done,
                    groups_total=len(groups),
                    ok=total_ok,
                    total=len(targets),
                    low_bnb=total_low_bnb,
                    fail=total_fail,
                    tx_link=format_tx_link(last_tx),
                    fund_note=fund_note,
                ),
                reply_markup=main_menu_kb(),
                parse_mode="HTML",
                disable_web_page_preview=True,
            )

        elif pending["type"] == "SELL":
            pct = pending["pct"]
            holding = await asyncio.to_thread(resolve_selected_wallets, pending, True)
            if not holding:
                await edit_or_reply_text(
                    query,
                    "⚠️ No selected wallets hold <code>$QUANT</code>.",
                    reply_markup=trade_menu_kb(),
                    parse_mode="HTML",
                )
                return

            groups = list(iter_groups(holding, BATCH_SIZE))
            await edit_or_reply_text(
                query,
                t("exec_start").format(count=len(holding), groups=len(groups)),
                parse_mode="HTML",
            )

            snap = await fetch_quant_market_snapshot()
            cur_price = snap["price"] if snap else 0.0

            def run_sell_group(grp):
                ok_c, low_c, fail_c, tx_h = 0, 0, 0, ""
                gas_price = w3.eth.gas_price
                for _, addr, pk in grp:
                    try:
                        if w3.eth.get_balance(addr) < 80000 * gas_price:
                            low_c += 1
                            continue
                        tx_h = swap_quant_for_bnb(pk, pct)
                        ok_c += 1
                        time.sleep(random.uniform(0.4, 1.0))
                    except Exception as err:
                        if "insufficient" in str(err).lower():
                            low_c += 1
                        else:
                            fail_c += 1
                        log_dedup_error("Selective sell", err)
                return ok_c, low_c, fail_c, tx_h

            total_ok, total_low_bnb, total_fail, last_tx = 0, 0, 0, ""
            groups_done = 0
            for grp in groups:
                ok_g, low_g, fail_g, tx_g = await asyncio.to_thread(run_sell_group, grp)
                total_ok += ok_g
                total_low_bnb += low_g
                total_fail += fail_g
                if tx_g:
                    last_tx = tx_g
                groups_done += 1
                if len(groups) > 1 and (groups_done % 2 == 0 or groups_done == len(groups)):
                    try:
                        await query.message.edit_text(
                            f"⏳ Group <code>{groups_done}/{len(groups)}</code> · OK: <code>{total_ok}</code> · Low BNB: <code>{total_low_bnb}</code>",
                            parse_mode="HTML",
                        )
                    except Exception:
                        pass
                if groups_done < len(groups):
                    await asyncio.sleep(BATCH_PAUSE_SEC)

            if total_ok > 0 and cur_price > 0:
                approx_usd = total_ok * (pct / 100.0) * cur_price
                record_trade_event("SELL", approx_usd, 0.0, total_ok, last_tx)

            fund_note = ""
            if total_low_bnb > 0:
                fund_note = f"\n<i>➜ {total_low_bnb} wallet(s) need BNB for gas — fund up to sell.</i>"

            await query.message.reply_text(
                t("exec_done").format(
                    groups_done=groups_done,
                    groups_total=len(groups),
                    ok=total_ok,
                    total=len(holding),
                    low_bnb=total_low_bnb,
                    fail=total_fail,
                    tx_link=format_tx_link(last_tx),
                    fund_note=fund_note,
                ),
                reply_markup=main_menu_kb(),
                parse_mode="HTML",
                disable_web_page_preview=True,
            )

    elif data == "menu_pnl":
        await edit_or_reply_text(query, t("pnl_loading"), parse_mode="HTML")
        report = await build_pnl_report()
        await query.message.reply_text(report, reply_markup=pnl_kb(), parse_mode="HTML")

    elif data == "menu_intel":
        await edit_or_reply_text(query, t("intel_loading"), parse_mode="HTML")
        report = await build_intel_report()
        await query.message.reply_text(report, reply_markup=main_menu_kb(), parse_mode="HTML")

    elif data == "menu_security":
        text = t("security_menu").format(
            owner=OWNER_ID,
            slippage=slippage_pct(),
            batch=BATCH_SIZE,
            status=get_setting("paused", "ACTIVE"),
        )
        await edit_or_reply_text(query, text, reply_markup=security_menu_kb(), parse_mode="HTML")

    elif data == "toggle_pause":
        cur = get_setting("paused", "ACTIVE")
        set_setting("paused", "PAUSED" if cur == "ACTIVE" else "ACTIVE")
        text = t("security_menu").format(
            owner=OWNER_ID,
            slippage=slippage_pct(),
            batch=BATCH_SIZE,
            status=get_setting("paused", "ACTIVE"),
        )
        await edit_or_reply_text(query, text, reply_markup=security_menu_kb(), parse_mode="HTML")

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
    raw_text = update.message.text.strip()
    parts = raw_text.split()
    context.user_data.pop("state", None)

    try:
        if state == "IMPORT_MASTER_KEY":
            _, master_addr = create_or_set_master_wallet(raw_text)
            msg = t("master_ready_imported").format(master=master_addr)
            await update.message.reply_text(msg, reply_markup=master_menu_kb(True), parse_mode="HTML")

        elif state == "WITHDRAW_MAIN_ADDR":
            if not Web3.is_address(raw_text):
                await update.message.reply_text(
                    "⚠️ Invalid BSC address. Tap <b>Master Wallet</b> and try again.",
                    reply_markup=master_menu_kb(True),
                    parse_mode="HTML",
                )
                return
            dest = Web3.to_checksum_address(raw_text)
            master, bnb_bal, _, q_bal, _ = await asyncio.to_thread(get_master_balances)
            if not master:
                await update.message.reply_text(t("master_setup"), reply_markup=master_setup_kb(), parse_mode="HTML")
                return
            gas_cost_bnb = await asyncio.to_thread(
                lambda: float(w3.from_wei(21000 * w3.eth.gas_price * 2, "ether"))
            )
            est_bnb = max(0.0, bnb_bal - gas_cost_bnb)
            context.user_data["pending_withdraw"] = {"dest": dest}
            msg = t("confirm_withdraw").format(
                master=master[1],
                dest=dest,
                qbal=q_bal,
                est_bnb=est_bnb,
            )
            await update.message.reply_text(msg, reply_markup=confirm_withdraw_kb(), parse_mode="HTML")

        elif state == "TRADE_STEP1_COUNT":
            count = max(1, min(MAX_WALLETS, int(raw_text)))
            draft = context.user_data.get("trade_draft") or {"side": "BUY"}
            draft["count"] = count
            context.user_data["trade_draft"] = draft
            icon = "🟢" if draft.get("side") == "BUY" else "🔴"
            await update.message.reply_text(
                t("pick_wallet_mode").format(icon=icon, count=count),
                reply_markup=wallet_mode_kb(count),
                parse_mode="HTML",
            )

        elif state == "TRADE_STEP2_CUSTOM_IDS":
            draft = context.user_data.get("trade_draft") or {}
            max_cnt = draft.get("count", 1)
            ids = []
            for token in raw_text.replace(";", ",").split(","):
                tok = token.strip()
                if tok.isdigit():
                    val = int(tok)
                    if val >= 1 and val not in ids:
                        ids.append(val)
            if not ids:
                context.user_data["state"] = "TRADE_STEP2_CUSTOM_IDS"
                await update.message.reply_text(
                    "⚠️ Enter valid wallet numbers like <code>1,2,3</code>.",
                    parse_mode="HTML",
                )
                return
            ids = ids[:max_cnt]
            draft["custom_ids"] = ids
            draft["count"] = len(ids)
            context.user_data["trade_draft"] = draft
            await prompt_step3_amount(update.message, context, is_callback=False)

        elif state == "BUY_STEP3_USD":
            draft = context.user_data.pop("trade_draft", None) or {}
            count = draft.get("count", 1)
            usd_clean = raw_text.replace("$", "").replace(",", "").strip()
            usd_total = float(usd_clean)
            if usd_total <= 0:
                raise ValueError("Non-positive USD")
            bnb_usd = await get_bnb_usd_price()
            total_bnb = usd_total / bnb_usd
            each_bnb = total_bnb / count
            each_usd = usd_total / count
            mode_label = describe_selection_mode(draft)
            context.user_data["pending_trade"] = {
                "type": "BUY",
                "count": count,
                "mode": draft.get("mode", "first"),
                "custom_ids": draft.get("custom_ids", []),
                "total_bnb": total_bnb,
                "each_bnb": each_bnb,
                "each_usd": each_usd,
            }
            msg = t("confirm_buy").format(
                count=count,
                mode_label=mode_label,
                usd=usd_total,
                total_bnb=total_bnb,
                each_bnb=each_bnb,
                each_usd=each_usd,
                groups=group_count(count),
                batch=BATCH_SIZE,
                slippage=slippage_pct(),
            )
            await update.message.reply_text(msg, reply_markup=confirm_kb(), parse_mode="HTML")

        elif state == "SELL_STEP3_PCT":
            draft = context.user_data.pop("trade_draft", None) or {}
            count = draft.get("count", 1)
            pct_clean = raw_text.replace("%", "").strip()
            pct = max(1, min(100, int(float(pct_clean))))
            mode_label = describe_selection_mode(draft)
            context.user_data["pending_trade"] = {
                "type": "SELL",
                "count": count,
                "mode": draft.get("mode", "first"),
                "custom_ids": draft.get("custom_ids", []),
                "pct": pct,
            }
            msg = t("confirm_sell").format(
                count=count,
                mode_label=mode_label,
                pct=pct,
                groups=group_count(count),
                batch=BATCH_SIZE,
                slippage=slippage_pct(),
            )
            await update.message.reply_text(msg, reply_markup=confirm_kb(), parse_mode="HTML")

        elif state == "DISPERSE" and len(parts) == 2:
            bnb_each = float(parts[0])
            count = int(parts[1])
            wallets = get_wallets(limit=count + 1)
            if len(wallets) < 2:
                await update.message.reply_text("⚠️ Generate wallets first.", reply_markup=wallet_menu_kb())
                return
            master_addr, master_pk = wallets[0][1], wallets[0][2]

            def run_disperse():
                wei_each = w3.to_wei(Decimal(str(bnb_each)), "ether")
                nonce = w3.eth.get_transaction_count(master_addr, "pending")
                ok_cnt = 0
                for grp in iter_groups(wallets[1:], BATCH_SIZE):
                    for _, addr, _ in grp:
                        try:
                            send_bnb_tx(master_pk, addr, wei_each, nonce=nonce)
                            nonce += 1
                            ok_cnt += 1
                        except Exception as err:
                            log_dedup_error("Disperse", err)
                    time.sleep(min(BATCH_PAUSE_SEC, 0.8))
                return ok_cnt

            ok = await asyncio.to_thread(run_disperse)
            await update.message.reply_text(
                f"✅ Dispersed <code>{bnb_each} BNB</code> to <b>{ok}</b> wallets.",
                reply_markup=wallet_menu_kb(),
                parse_mode="HTML",
            )

        else:
            await update.message.reply_text("⚠️ Invalid format. Tap a button in the menu to try again.")
    except ValueError:
        await update.message.reply_text("⚠️ Invalid input. Check your entry and try again.", parse_mode="HTML")


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE):
    if isinstance(context.error, Conflict):
        log_dedup_error("Telegram getUpdates Conflict", context.error)
        return
    log_dedup_error("Telegram update error", context.error)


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
    app.add_handler(CommandHandler("pnl", pnl_cmd))
    app.add_handler(CommandHandler("alerts", alerts_cmd))
    app.add_handler(CommandHandler("security", security_cmd))
    app.add_handler(CommandHandler("language", language_cmd))
    app.add_handler(CallbackQueryHandler(button_handler))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_handler))
    app.add_error_handler(error_handler)
    if app.job_queue is not None:
        app.job_queue.run_repeating(surveillance_job, interval=25, first=10)
    else:
        logger.warning("JobQueue unavailable; install python-telegram-bot[job-queue] for alerts.")
    logger.info("AlfaQuant AI Private System running...")
    app.run_polling(allowed_updates=Update.ALL_TYPES, drop_pending_updates=True)


if __name__ == "__main__":
    main()
