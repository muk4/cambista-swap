from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pydantic import JsonValue

    from cambista.domain.amounts import AmountFormat
    from cambista.domain.offer import Offer


def asset_choices(offer: Offer) -> dict[str, JsonValue]:
    return {"enum": [asset.code for asset in offer.offered]}


def amount_shape(digits: AmountFormat) -> str:
    return rf"^[0-9]{{1,{digits.whole_digits}}}(\.[0-9]{{1,{digits.fraction_digits}}})?$"
