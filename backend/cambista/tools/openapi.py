import json
import sys

from cambista.config import Config
from cambista.domain.amounts import plain
from cambista.main import create_app
from cambista.prices.memory import MemoryPrices


def describe(config: Config) -> str:
    offer = {
        "assets": [asset.code for asset in config.offer.assets],
        "feePercent": {rate_type.value: plain(fee * 100) for rate_type, fee in config.offer.fees.items()},
    }

    return json.dumps({"schema": create_app(config, MemoryPrices({})).openapi(), "offer": offer})


if __name__ == "__main__":
    sys.stdout.write(describe(Config(database_url="")))
