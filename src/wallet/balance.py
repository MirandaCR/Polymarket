"""
Polygon wallet balance reader.
Queries USDC.e (bridged USDC used by Polymarket) and MATIC for gas.
"""
import asyncio
import httpx
from decimal import Decimal
from loguru import logger
from web3 import Web3
from ..config import settings


# USDC.e (PoS, bridged) — the token Polymarket actually uses
USDCE_ADDRESS = Web3.to_checksum_address("0x2791Bca1f2de4661eD88A30C99A7a9449Aa84174")
# Native USDC (Circle) — newer, in case the wallet uses this
USDC_NATIVE_ADDRESS = Web3.to_checksum_address("0x3c499c542cEF5E3811e1192ce70d8cC03d5c3359")

# Free public RPCs (no key needed) — tried in order until one connects
POLYGON_RPCS = [
    "https://polygon-bor-rpc.publicnode.com",
    "https://polygon.llamarpc.com",
    "https://polygon.drpc.org",
    "https://rpc.ankr.com/polygon",
    "https://polygon-rpc.com",
]

ERC20_ABI = [
    {
        "constant": True,
        "inputs": [{"name": "_owner", "type": "address"}],
        "name": "balanceOf",
        "outputs": [{"name": "balance", "type": "uint256"}],
        "type": "function",
    },
    {
        "constant": True,
        "inputs": [],
        "name": "decimals",
        "outputs": [{"name": "", "type": "uint8"}],
        "type": "function",
    },
]


class WalletBalance:
    def __init__(self) -> None:
        self._w3: Web3 | None = None
        self._address: str | None = None
        self._usdc_balance: Decimal = Decimal("0")
        self._usdce_balance: Decimal = Decimal("0")
        self._matic_balance: Decimal = Decimal("0")
        self._polymarket_balance: Decimal = Decimal("0")  # tradeable Cash in Polymarket
        self._connected: bool = False
        self._http = httpx.AsyncClient(timeout=8.0)
        self._clob_client = None
        self._init_web3()
        self._init_clob()

    def _init_clob(self) -> None:
        """Authenticated CLOB client to read the real tradeable 'Cash' balance —
        the same number shown in Polymarket's own UI. The /value data-api endpoint
        returns the VALUE OF OPEN POSITIONS, not available cash — using it as
        bankroll double-counts money already committed to a position."""
        if not (settings.wallet_private_key and settings.polymarket_api_key
                and settings.polymarket_api_secret and settings.polymarket_api_passphrase):
            return
        try:
            from py_clob_client_v2.client import ClobClient
            from py_clob_client_v2.clob_types import ApiCreds
            creds = ApiCreds(
                api_key=settings.polymarket_api_key,
                api_secret=settings.polymarket_api_secret,
                api_passphrase=settings.polymarket_api_passphrase,
            )
            self._clob_client = ClobClient(
                host="https://clob.polymarket.com",
                chain_id=137,
                key=settings.wallet_private_key,
                creds=creds,
                # Funds live in the proxy wallet (WALLET_ADDRESS), not the raw EOA —
                # must match the OrderRouter's client config or balances won't line up.
                signature_type=settings.polymarket_signature_type,
                funder=settings.wallet_address,
            )
            logger.success("WalletBalance: CLOB client ready for Cash balance reads")
        except Exception as e:
            logger.debug(f"WalletBalance: CLOB client init failed: {e} — will use data-api fallback")
            self._clob_client = None

    def _init_web3(self) -> None:
        if not settings.wallet_address:
            logger.warning("No WALLET_ADDRESS configured — wallet balance disabled")
            return

        # Try user-configured RPC first, then public fallbacks
        rpcs = [settings.polygon_rpc_url] + [r for r in POLYGON_RPCS if r != settings.polygon_rpc_url]
        for rpc in rpcs:
            try:
                w3 = Web3(Web3.HTTPProvider(rpc, request_kwargs={"timeout": 8}))
                if w3.is_connected():
                    self._w3 = w3
                    self._address = Web3.to_checksum_address(settings.wallet_address)
                    self._connected = True
                    logger.success(
                        f"Wallet connected: {self._address[:6]}…{self._address[-4:]} via {rpc}"
                    )
                    return
                logger.debug(f"RPC not responsive: {rpc}")
            except Exception as e:
                logger.debug(f"RPC failed ({rpc}): {e}")

        logger.error(f"All Polygon RPCs unreachable — wallet balance disabled")

    async def refresh(self) -> dict:
        """Refresh all balances. Returns dict for the API state."""
        if not self._connected or self._w3 is None or self._address is None:
            return self._empty_state()

        try:
            loop = asyncio.get_running_loop()
            usdce, usdc_native, matic, poly = await asyncio.gather(
                loop.run_in_executor(None, self._read_erc20, USDCE_ADDRESS),
                loop.run_in_executor(None, self._read_erc20, USDC_NATIVE_ADDRESS),
                loop.run_in_executor(None, self._read_matic),
                self._fetch_polymarket_balance(),
            )
            self._usdce_balance = usdce
            self._usdc_balance = usdc_native
            self._matic_balance = matic
            self._polymarket_balance = poly

            logger.debug(
                f"Wallet: USDC.e={self._usdce_balance:.2f} | "
                f"USDC={self._usdc_balance:.2f} | MATIC={self._matic_balance:.4f} | "
                f"Polymarket={self._polymarket_balance:.2f}"
            )
            return self.to_dict()
        except Exception as e:
            logger.warning(f"Wallet balance refresh failed: {e}")
            return self.to_dict()

    async def _fetch_polymarket_balance(self) -> Decimal:
        """Tradeable Cash balance in Polymarket (matches the 'Cash' figure in their UI).
        Prefers the authenticated CLOB balance-allowance endpoint (exact figure used
        for order sizing); falls back to the data-api /value endpoint (which actually
        reports the VALUE OF OPEN POSITIONS, not cash — an approximation only)."""
        if self._clob_client is not None:
            try:
                loop = asyncio.get_running_loop()
                cash = await loop.run_in_executor(None, self._read_clob_cash)
                if cash is not None:
                    return cash
            except Exception as e:
                logger.debug(f"CLOB balance read failed: {e} — falling back to data-api")

        if not self._address:
            return Decimal("0")
        try:
            resp = await self._http.get(
                "https://data-api.polymarket.com/value",
                params={"user": self._address.lower()},
            )
            resp.raise_for_status()
            data = resp.json()
            if isinstance(data, list) and data:
                return Decimal(str(data[0].get("value", 0)))
            if isinstance(data, dict):
                return Decimal(str(data.get("value", 0)))
            return Decimal("0")
        except Exception as e:
            logger.debug(f"Polymarket balance fetch failed: {e}")
            return Decimal("0")

    def _read_clob_cash(self) -> Decimal | None:
        try:
            from py_clob_client_v2.clob_types import BalanceAllowanceParams, AssetType
            resp = self._clob_client.get_balance_allowance(
                BalanceAllowanceParams(asset_type=AssetType.COLLATERAL)
            )
            raw = resp.get("balance") if isinstance(resp, dict) else None
            if raw is None:
                return None
            return Decimal(str(raw)) / Decimal(10**6)  # USDC has 6 decimals
        except Exception as e:
            logger.debug(f"CLOB get_balance_allowance error: {e}")
            return None

    def _read_erc20(self, token_address: str) -> Decimal:
        try:
            contract = self._w3.eth.contract(address=token_address, abi=ERC20_ABI)
            raw = contract.functions.balanceOf(self._address).call()
            decimals = contract.functions.decimals().call()
            return Decimal(raw) / Decimal(10**decimals)
        except Exception as e:
            logger.debug(f"ERC20 read failed for {token_address}: {e}")
            return Decimal("0")

    def _read_matic(self) -> Decimal:
        try:
            wei = self._w3.eth.get_balance(self._address)
            return Decimal(wei) / Decimal(10**18)
        except Exception as e:
            logger.debug(f"MATIC read failed: {e}")
            return Decimal("0")

    @property
    def usdc_total(self) -> Decimal:
        """All USDC the trader controls: wallet + deposited in Polymarket."""
        return self._usdce_balance + self._usdc_balance + self._polymarket_balance

    def to_dict(self) -> dict:
        return {
            "connected": self._connected,
            "address": self._address or "",
            "usdce_balance": str(self._usdce_balance),
            "usdc_balance": str(self._usdc_balance),
            "matic_balance": str(self._matic_balance),
            "polymarket_balance": str(self._polymarket_balance),
            "total_usdc": str(self.usdc_total),
        }

    def _empty_state(self) -> dict:
        return {
            "connected": False,
            "address": "",
            "usdce_balance": "0",
            "usdc_balance": "0",
            "matic_balance": "0",
            "polymarket_balance": "0",
            "total_usdc": "0",
        }

    async def close(self) -> None:
        await self._http.aclose()
