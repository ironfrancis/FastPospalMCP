"""Synthetic product snapshots only."""
from copy import deepcopy
from dataclasses import replace
from unittest.mock import Mock

import pytest

from fastpospal.raw.product_update import preview_product_update


@pytest.fixture
def service():
    api = Mock()
    api.client.user_id = 5
    api.get_product.return_value = {
        "id": 7, "uid": "0123", "userId": 5, "name": "Sample", "sellPrice": "3.20",
        "customerPrices": [{"price": 2}], "productUnitExchangeList": [], "productTags": [],
        "productimages": [], "supplierRangeList": [], "productExtBarcodes": [],
    }
    return api


@pytest.mark.parametrize("key", ["customerPrices", "productTags", "productExtBarcodes"])
@pytest.mark.parametrize("missing", [True, False])
def test_no_invented_empty_lists(service, key, missing):
    product = service.get_product.return_value
    product[key] = None
    if missing:
        del product[key]
    with pytest.raises(ValueError):
        preview_product_update(service, 7, name="New")
    service.save_product.assert_not_called()


def test_preview_recheck_and_readback(service):
    plan = preview_product_update(service, 7, sellPrice="0.00")
    assert plan.changes == (("sellPrice", "3.20", "0.00"),)
    payload = plan.checked_payload(service)
    assert payload["customerPrices"] == [{"price": 2}]
    with pytest.raises(ValueError):
        plan.verify(service)
    service.get_product.return_value = {**deepcopy(payload), "sellPrice": 0}
    plan.verify(service)
    service.get_product.return_value["customerPrices"].clear()
    with pytest.raises(ValueError):
        plan.verify(service)
    service.save_product.assert_not_called()


@pytest.mark.parametrize("change", [{"uid": 456}, {"userId": 6}, {"id": 8}, {"name": "Changed"}])
def test_stale_preview(service, change):
    plan = preview_product_update(service, 7, name="New")
    service.get_product.return_value.update(change)
    with pytest.raises(ValueError):
        plan.checked_payload(service)


def test_no_identity_edit(service):
    plan = preview_product_update(service, 7, name="New")
    with pytest.raises(ValueError):
        replace(plan, changes=(("id", "7", "8"),)).checked_payload(service)


@pytest.mark.parametrize("price", ["-1", "1.234", "NaN", ""])
def test_invalid_price(service, price):
    with pytest.raises(ValueError):
        preview_product_update(service, 7, sellPrice=price)
