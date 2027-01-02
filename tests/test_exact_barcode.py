"""Synthetic catalogue, no network."""
from unittest.mock import Mock

import pytest

from fastpospal.raw import PospalService


def catalogue(active, disabled, barcodes):
    service = PospalService(Mock(user_id=1))

    def search(*, keyword, enable, page_index, page_size, user_id):
        ids = active if enable == "1" else disabled
        start = (page_index - 1) * page_size
        return {"successed": True, "totalRecord": len(ids), "products": [
            {"productId": i, "uid": str(i)} for i in ids[start:start + page_size]
        ]}

    service.list_products = Mock(side_effect=search)
    service.get_product = Mock(side_effect=lambda i: {"id": i, "userId": 1, "uid": i, "barcode": barcodes.get(i, "00070")})
    return service


def test_no_fuzzy_fallback():
    svc = catalogue([1], [], {})
    assert svc.find_product_id_by_barcode("0007") is None
    with pytest.raises(RuntimeError, match="未找到"):
        svc.find_product_by_barcode("0007")


def test_second_page_and_overlapping_indexes():
    svc = catalogue(list(range(1, 22)), [21], {21: "0007"})
    assert svc.find_product_id_by_barcode("0007") == 21
    assert svc.get_product.call_count == 21
    assert svc.list_products.call_count == 3


def test_disabled_and_ambiguous():
    svc = catalogue([], [2], {2: "0007"})
    assert svc.find_product_by_barcode("0007")["uid"] == 2
    with pytest.raises(RuntimeError, match="多个"):
        catalogue([1], [2], {1: "0007", 2: "0007"}).find_product_by_barcode("0007")


@pytest.mark.parametrize("ids", [[1, 1], list(range(101))])
def test_invalid_coverage(ids):
    with pytest.raises(RuntimeError):
        catalogue(ids, [], {}).find_product_id_by_barcode("0007")


def test_missing_page():
    svc = catalogue([], [], {})
    svc.list_products = Mock(return_value={"successed": True, "totalRecord": 1, "products": []})
    with pytest.raises(RuntimeError, match="不完整"):
        svc.find_product_id_by_barcode("0007")


def test_saved_but_unconfirmed():
    svc = catalogue([1], [], {1: "0007"})
    svc.list_categories = Mock(return_value=[{"uid": "3", "name": "Example"}])
    svc.save_product = Mock(return_value={"successed": True, "productUid": "2"})
    result = svc.create_product("Example", "0007")
    svc.save_product.assert_called_once()
    assert result["successed"] and result["productId"] is None and result["lookupWarning"]


@pytest.mark.parametrize("change", [{"id": 2}, {"userId": 2}, {"uid": 2}, {"barcode": 7}])
def test_inconsistent_detail(change):
    svc = catalogue([1], [], {})
    svc.get_product = Mock(return_value={"id": 1, "userId": 1, "uid": 1, "barcode": "0007", **change})
    with pytest.raises(RuntimeError):
        svc.find_product_id_by_barcode("0007")
