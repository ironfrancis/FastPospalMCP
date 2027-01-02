"""Opt-in checks around an existing product save. This module never submits a write."""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from decimal import Decimal

from fastpospal.raw.service import PospalService

_LISTS = ("customerPrices", "productUnitExchangeList", "productimages",
          "productTags", "supplierRangeList", "productExtBarcodes")
_PRICES = ("sellPrice", "buyPrice")


def _digest(value: object) -> str:
    data = json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":"))
    return hashlib.sha256(data.encode()).hexdigest()


def _read(service: PospalService, product_id: int) -> dict:
    if type(product_id) is not int or product_id <= 0:
        raise ValueError("商品 ID 必须为正整数")
    service.client.ensure_login()
    store = service.client.user_id
    product = service.get_product(product_id)
    if (not store
            or str(product.get("userId")) != str(store)
            or str(product.get("id")) != str(product_id)
            or not str(product.get("uid", "")).isdecimal() or int(product["uid"]) <= 0):
        raise ValueError("商品身份或登录门店不一致")
    if any(not isinstance(product.get(key), list) for key in _LISTS):
        raise ValueError("商品关联列表不完整，不能推断为空")
    return product


@dataclass(frozen=True)
class ProductUpdatePlan:
    product_id: int
    store_id: str
    uid: str
    changes: tuple[tuple[str, str, str], ...]
    snapshot: str
    protected: str

    def checked_payload(self, service: PospalService) -> dict:
        """Re-read immediately before a separately authorised save."""
        current = _read(service, self.product_id)
        if _digest(current) != self.snapshot:
            raise ValueError("商品已变化，请重新预览")
        edits = {key: new for key, _, new in self.changes}
        if _plan(current, edits) != self:
            raise ValueError("预览不一致")
        return {**current, **edits}

    def verify(self, service: PospalService) -> None:
        """Check the saved record without ever resubmitting it."""
        current = _read(service, self.product_id)
        if (str(current["uid"]) != self.uid or str(current["userId"]) != self.store_id
                or _digest([current[k] for k in _LISTS]) != self.protected):
            raise ValueError("保存后商品身份或关联列表有变化，请核对原记录")
        for key, _, new in self.changes:
            actual = str(current.get(key))
            if key in _PRICES and re.fullmatch(r"[0-9]+(?:[.][0-9]+)?", actual):
                if Decimal(actual) == Decimal(new):
                    continue
            if actual != new:
                raise ValueError("保存后字段不一致，请核对原记录")


def _plan(product: dict, edits: dict[str, str]) -> ProductUpdatePlan:
    changes = []
    for key, value in sorted(edits.items()):
        if (key not in ("name", *_PRICES) or not isinstance(value, str)
                or not value.strip() or product.get(key) is None):
            raise ValueError("仅支持已存在的名称、售价和进价字段")
        if key in _PRICES and not re.fullmatch(r"[0-9]+(?:[.][0-9]{1,2})?", value):
            raise ValueError("价格须为非负金额，最多两位小数")
        old = str(product[key])
        if old != value:
            changes.append((key, old, value))
    if not changes:
        raise ValueError("没有可预览的修改")
    return ProductUpdatePlan(
        int(product["id"]), str(product["userId"]), str(product["uid"]),
        tuple(changes), _digest(product), _digest([product[k] for k in _LISTS]),
    )


def preview_product_update(service: PospalService, product_id: int, **edits: str) -> ProductUpdatePlan:
    """Preview a limited change without manufacturing defaults for missing fields."""
    return _plan(_read(service, product_id), edits)
