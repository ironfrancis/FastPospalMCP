from __future__ import annotations

import json
import os
from typing import Any

DEFAULT_SHOP_NAME_TO_ID: dict[str, str] = {
    "关天培店": "4151410",
    "4151410": "4151410",
    "山阳湖店": "4455361",
    "4455361": "4455361",
    "宙辉店": "5544638",
    "5544638": "5544638",
    "总店": "4456855",
    "4456855": "4456855",
}
DEFAULT_SHOP_ID = "4151410"


def _load_mapping() -> dict[str, str]:
    raw = os.environ.get("POSPAL_SHOP_NAME_TO_ID", "").strip()
    if not raw:
        return DEFAULT_SHOP_NAME_TO_ID
    try:
        data = json.loads(raw)
        if isinstance(data, dict):
            return {str(k): str(v) for k, v in data.items()}
    except json.JSONDecodeError:
        pass
    return DEFAULT_SHOP_NAME_TO_ID


def shop_name_to_id(shop_name: str = "") -> str:
    mapping = _load_mapping()
    if not shop_name:
        return DEFAULT_SHOP_ID
    name = shop_name.strip()
    if name not in mapping:
        raise ValueError("未配置该门店，请检查 POSPAL_SHOP_NAME_TO_ID")
    return _validated_id(mapping[name])


def _validated_id(value: str) -> str:
    if not value.isascii() or not value.isdecimal() or int(value) <= 0:
        raise ValueError("门店 ID 必须为正整数，请检查 POSPAL_SHOP_NAME_TO_ID")
    return value


def resolve_shop_id(shop_names: str | None) -> int:
    if not shop_names:
        return int(_validated_id(_load_mapping().get("关天培店", DEFAULT_SHOP_ID)))
    if "," in shop_names:
        raise ValueError("此查询仅支持单店，请按门店分别查询")
    return int(shop_name_to_id(shop_names))


def resolve_shop_ids(shop_names: str | None) -> list[int]:
    if not shop_names:
        return [int(DEFAULT_SHOP_ID)]
    ids: list[int] = []
    for name in shop_names.split(","):
        name = name.strip()
        if name:
            ids.append(int(shop_name_to_id(name)))
    return ids or [int(DEFAULT_SHOP_ID)]
