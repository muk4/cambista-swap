from dataclasses import replace

from cambista.config import OFFER

WITH_BITCOIN = replace(OFFER, switched_off=())
WITHOUT_BITCOIN = replace(OFFER, switched_off=("BTC",))
