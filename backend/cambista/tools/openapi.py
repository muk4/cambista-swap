import json
import sys
from dataclasses import replace

from cambista.bot_check.memory import MemoryBotCheck
from cambista.config import Config
from cambista.domain.amounts import plain
from cambista.main import Outside, create_app
from cambista.prices.memory import MemoryPrices


def describe(config: Config) -> str:
    offer = {
        "assets": [asset.code for asset in config.offer.assets],
        "feePercent": {rate_type.value: plain(fee * 100) for rate_type, fee in config.offer.fees.items()},
        "amountDigits": {"whole": config.offer.amount_format.whole_digits, "fraction": config.offer.amount_format.fraction_digits},
        "networks": {
            asset.code: {"chain": asset.chain, "name": asset.network, "explorer": asset.explorer, "decimals": asset.decimals}
            for asset in config.offer.assets
        },
        "ethereumChainId": config.ethereum.chain_id,
        "tolerancePercent": plain(config.offer.deposit_tolerance * 100),
        "faucetAssets": config.faucet.assets,
        "isBotCheckOn": config.is_bot_check_on,
        "isBitcoinOn": config.offer.find("BTC") is not None,
    }
    outside = Outside(MemoryPrices({}), MemoryBotCheck(""))
    whole = replace(config, offer=replace(config.offer, switched_off=()))

    return json.dumps({"schema": create_app(whole, outside).openapi(), "offer": offer})


if __name__ == "__main__":
    sys.stdout.write(describe(Config(database_url="")))
