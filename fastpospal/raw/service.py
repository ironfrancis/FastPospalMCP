from __future__ import annotations

import json
import time
import uuid
from typing import Any

from fastpospal.raw.builders import (
    customer_for_update,
    new_customer_payload,
    new_product_payload,
    new_supplier_payload,
    product_for_update,
)
from fastpospal.raw.client import PospalClient
from fastpospal.raw.parsers import (
    parse_business_summary_view,
    parse_customer_rows,
    parse_html_table,
    parse_product_rows,
    parse_stock_change_rows,
    parse_summary_span,
    parse_ticket_rows,
)


def _to_report_v2_datetime(value: str) -> str:
    text = (value or "").strip()
    if " " in text:
        date_part, time_part = text.split(" ", 1)
        return date_part.replace("-", ".") + " " + time_part
    return text.replace("-", ".")


class PospalService:
    """银豹业务 API 封装。"""

    def __init__(self, client: PospalClient) -> None:
        self.client = client

    # ── 分类 ──────────────────────────────────────────────

    def list_categories(self, user_id: int | None = None) -> list[dict[str, Any]]:
        uid = user_id or self.client.user_id
        result = self.client.ajax("/Category/LoadCategoryDDLJson", {"userId": uid})
        if not result.get("successed"):
            raise RuntimeError(result.get("msg") or "加载分类失败")
        return result.get("categorys") or []

    def create_category(
        self,
        name: str,
        *,
        parent_name: str = "",
        user_id: int | None = None,
    ) -> dict[str, Any]:
        uid = user_id or self.client.user_id
        cat_uid = self.client.ajax("/Category/CreateCategoryUid", {})
        if not cat_uid.get("successed"):
            raise RuntimeError(cat_uid.get("msg") or "生成分类 UID 失败")
        result = self.client.ajax(
            "/Category/AddNewCategory",
            {
                "userId": uid,
                "uid": cat_uid["uid"],
                "parentCategoryName": parent_name,
                "categoryName": name,
                "categoryType": "",
                "mnemonicCode": "",
                "getSyncStores": "true",
            },
        )
        if not result.get("successed"):
            raise RuntimeError(result.get("msg") or "创建分类失败")
        return result

    def update_category(
        self,
        category_uid: str,
        new_name: str,
        *,
        parent_name: str = "",
        user_id: int | None = None,
    ) -> dict[str, Any]:
        uid = user_id or self.client.user_id
        result = self.client.ajax(
            "/Category/Update",
            {
                "userId": uid,
                "categoryUid": category_uid,
                "newCategoryName": new_name,
                "parentCategoryName": parent_name,
                "mnemonicCode": "",
                "getSyncStores": "true",
            },
        )
        if not result.get("successed"):
            raise RuntimeError(result.get("msg") or "更新分类失败")
        return result

    def delete_categories(
        self,
        category_uids: list[str],
        *,
        user_id: int | None = None,
    ) -> dict[str, Any]:
        uid = user_id or self.client.user_id
        result = self.client.ajax(
            "/Category/Delete",
            {
                "userId": uid,
                "categoryUidsJson": json.dumps(category_uids),
                "getSyncStores": "true",
            },
        )
        if not result.get("successed"):
            raise RuntimeError(result.get("msg") or "删除分类失败")
        return result

    # ── 商品（读） ────────────────────────────────────────

    def product_summary(
        self,
        *,
        keyword: str = "",
        enable: str = "1",
        user_id: int | None = None,
    ) -> dict[str, Any]:
        uid = user_id or self.client.user_id
        return self.client.ajax(
            "/Product/LoadProductSummary",
            {
                "groupBySpu": "false",
                "userId": uid,
                "enable": enable,
                "categorysJson": "[]",
                "productTagUidsJson": "[]",
                "keyword": keyword,
            },
        )

    def list_products(
        self,
        *,
        keyword: str = "",
        page_index: int = 1,
        page_size: int = 20,
        enable: str = "1",
        order_column: str = "",
        asc: bool = False,
        user_id: int | None = None,
    ) -> dict[str, Any]:
        uid = user_id or self.client.user_id
        criteria = {
            "groupBySpu": "false",
            "userId": uid,
            "enable": enable,
            "categorysJson": "[]",
            "productTagUidsJson": "[]",
            "keyword": keyword,
            "pageIndex": page_index,
            "pageSize": page_size,
        }
        if order_column:
            criteria["orderColumn"] = order_column
            criteria["asc"] = "true" if asc else "false"
        summary = self.client.ajax("/Product/LoadProductSummary", criteria)
        page = self.client.ajax("/Product/LoadProductsByPage", criteria)
        products = parse_product_rows(page.get("contentView") or "")
        return {
            "successed": summary.get("successed") and page.get("successed"),
            "totalRecord": summary.get("totalRecord"),
            "pageIndex": page_index,
            "pageSize": page_size,
            "products": products,
        }

    def get_product(self, product_id: int) -> dict[str, Any]:
        result = self.client.ajax("/Product/FindProduct", {"productId": product_id})
        product = result.get("product")
        if not product:
            raise RuntimeError("商品不存在")
        return product

    def _exact_product(self, barcode: str) -> tuple[int, dict[str, Any]] | None:
        """列表仅提供候选，详情中的主条码才用于精确匹配。"""
        if not isinstance(barcode, str) or not barcode.strip():
            raise ValueError("请提供非空条码字符串")
        self.client.ensure_login()
        store = self.client.user_id
        if not store:
            raise RuntimeError("未获取到 userId")
        candidates: dict[int, str | None] = {}
        page_size = 20
        for status in ("1", "0"):
            seen: set[int] = set()
            total = None
            page = 1
            while True:
                result = self.list_products(
                    keyword=barcode, enable=status, page_index=page, page_size=page_size, user_id=store
                )
                count = result["totalRecord"]
                if result["successed"] is not True or type(count) is not int or count < 0:
                    raise RuntimeError("商品查询不完整")
                if count > 100:
                    raise RuntimeError("条码候选过多，请缩小查询范围")
                if total is not None and count != total:
                    raise RuntimeError("商品总数发生变化")
                total = count
                if len(result["products"]) != min(page_size, total - len(seen)):
                    raise RuntimeError("商品分页不完整")
                for row in result["products"]:
                    pid, uid = row["productId"], row.get("uid")
                    if pid in seen or candidates.setdefault(pid, uid) != uid:
                        raise RuntimeError("商品分页重复或 UID 不一致")
                    seen.add(pid)
                if len(seen) == total:
                    break
                page += 1

        match = None
        for pid, uid in candidates.items():
            product = self.get_product(pid)
            if str(product.get("id")) != str(pid) or str(product.get("userId")) != str(store):
                raise RuntimeError("商品详情 ID 或门店不一致")
            if product.get("barcode") is not None and not isinstance(product["barcode"], str):
                raise RuntimeError("商品条码格式异常")
            if uid is not None and str(product.get("uid")) != str(uid):
                raise RuntimeError("商品详情 UID 不一致")
            if product.get("barcode") == barcode:
                if match is not None:
                    raise RuntimeError("条码对应多个商品，请按商品 ID 核对")
                match = pid, product
        return match

    def find_product_by_barcode(self, barcode: str) -> dict[str, Any]:
        match = self._exact_product(barcode)
        if match is None:
            raise RuntimeError(f"未找到条码为 {barcode} 的商品")
        return match[1]

    def find_product_id_by_barcode(self, barcode: str) -> int | None:
        match = self._exact_product(barcode)
        return match[0] if match else None

    # ── 商品（写） ────────────────────────────────────────

    def save_product(self, product: dict[str, Any]) -> dict[str, Any]:
        result = self.client.ajax(
            "/Product/SaveProduct",
            {"productJson": json.dumps(product, ensure_ascii=False)},
        )
        if not result.get("successed"):
            raise RuntimeError(result.get("msg") or "保存商品失败")
        return result

    def create_product(
        self,
        name: str,
        barcode: str | None = None,
        *,
        category_uid: str | None = None,
        sell_price: str = "9.99",
        buy_price: str = "5.00",
    ) -> dict[str, Any]:
        uid = self.client.user_id
        if not uid:
            raise RuntimeError("未获取到 userId")
        categories = self.list_categories()
        if not categories:
            raise RuntimeError("无可用分类")
        cat = next((c for c in categories if c.get("uid") == category_uid), categories[0])
        bc = barcode or f"MCP{int(time.time())}{uuid.uuid4().hex[:4].upper()}"
        payload = new_product_payload(
            user_id=uid,
            name=name,
            barcode=bc,
            category_uid=str(cat["uid"]),
            category_name=cat.get("name", ""),
            sell_price=sell_price,
            buy_price=buy_price,
        )
        result = self.save_product(payload)
        # 保存已成功，即使索引尚未更新也不能引导调用方重新建档。
        try:
            match = self._exact_product(bc)
            if match and result.get("productUid") is not None and (
                str(match[1].get("uid")) != str(result["productUid"])
            ):
                match = None
        except Exception:
            match = None
        if match is None:
            return {
                **result, "barcode": bc, "productId": None,
                "lookupWarning": "保存成功，商品 ID 尚未确认，请核对原记录，勿重复创建",
            }
        product_id = match[0]
        return {
            **result,
            "barcode": bc,
            "productId": product_id,
            "productUid": result.get("productUid"),
        }

    def update_product(self, product_id: int, **changes: Any) -> dict[str, Any]:
        current = self.get_product(product_id)
        payload = product_for_update(current, **changes)
        return self.save_product(payload)

    def delete_product(self, product_id: int) -> dict[str, Any]:
        result = self.client.ajax(
            "/Product/DeleteProduct",
            {"productId": product_id, "getSyncStores": "true"},
        )
        if not result.get("successed"):
            raise RuntimeError(result.get("msg") or "删除商品失败")
        return result

    # ── 会员（读） ────────────────────────────────────────

    def find_customer(self, number: str) -> dict[str, Any] | None:
        result = self.client.ajax("/Customer/FindCustomer", {"number": number})
        return result.get("customer")

    def list_customers(
        self,
        *,
        keyword: str = "",
        page_index: int = 1,
        page_size: int = 20,
        customer_type: str = "1",
        order_column: str = "createdDate",
        asc: bool = False,
        create_user_id: int | None = None,
    ) -> dict[str, Any]:
        uid = create_user_id if create_user_id is not None else (self.client.user_id or "")
        query = {
            "createUserId": str(uid) if uid else "",
            "categoryUid": "",
            "tagUid": "",
            "type": customer_type,
            "guiderUid": "",
            "keyword": keyword,
        }
        criteria = {
            **query,
            "pageIndex": page_index,
            "pageSize": page_size,
            "orderColumn": order_column,
            "asc": "true" if asc else "false",
        }
        summary = self.client.ajax("/Customer/LoadCustomerSummary", query)
        page = self.client.ajax("/Customer/LoadCustomersByPage", criteria)
        customers = parse_customer_rows(page.get("contentView") or "")
        return {
            "successed": summary.get("successed") and page.get("successed"),
            "totalRecord": summary.get("totalRecord", 0),
            "summary": parse_summary_span(summary.get("summaryView") or ""),
            "pageIndex": page_index,
            "pageSize": page_size,
            "customers": customers,
        }

    def get_customer_extras(self, number: str) -> dict[str, Any]:
        """会员附属：次卡、权益卡、购物卡、优惠券。"""
        endpoints = {
            "passProducts": "/Customer/LoadCustomerPassProducts",
            "privilegeCards": "/Customer/LoadCustomerPrivilegeCards",
            "shoppingCards": "/Customer/LoadCustomerShoppingCards",
            "couponCodes": "/Customer/LoadCustomerCouponCodes",
        }
        out: dict[str, Any] = {"number": number}
        for key, path in endpoints.items():
            try:
                out[key] = self.client.ajax(path, {"number": number})
            except Exception as exc:  # noqa: BLE001
                out[key] = {"error": str(exc)}
        return out

    # ── 会员（写） ────────────────────────────────────────

    def save_customer(
        self,
        customer: dict[str, Any],
        *,
        original_money: str | float = "0",
        original_point: str | float = "0",
    ) -> dict[str, Any]:
        result = self.client.ajax(
            "/Customer/SaveCustomer",
            {
                "customerJson": json.dumps(customer, ensure_ascii=False),
                "originalMoney": str(original_money),
                "originalPoint": str(original_point),
            },
        )
        if not result.get("successed"):
            raise RuntimeError(result.get("msg") or "保存会员失败")
        return result

    def create_customer(
        self,
        number: str,
        name: str,
        *,
        tel: str = "",
        remarks: str = "",
    ) -> dict[str, Any]:
        payload = new_customer_payload(number=number, name=name, tel=tel, remarks=remarks)
        return self.save_customer(payload)

    def update_customer(self, number: str, **changes: Any) -> dict[str, Any]:
        current = self.find_customer(number)
        if not current:
            raise RuntimeError(f"会员 {number} 不存在")
        payload = customer_for_update(current, **changes)
        return self.save_customer(
            payload,
            original_money=current.get("money", 0),
            original_point=current.get("point", 0),
        )

    def delete_customer(self, number: str) -> dict[str, Any]:
        result = self.client.ajax("/Customer/DeleteCustomer", {"number": number})
        if not result.get("successed"):
            raise RuntimeError(result.get("msg") or "删除会员失败")
        return result

    # ── 库存 / 货流（读） ─────────────────────────────────

    def list_stock(
        self,
        *,
        keyword: str = "",
        page_index: int = 1,
        page_size: int = 20,
        order_column: str = "",
        asc: bool = False,
        user_id: int | None = None,
    ) -> dict[str, Any]:
        uid = user_id or self.client.user_id
        criteria = {
            "groupByArtNo": "false",
            "mulUserIds": json.dumps([uid]),
            "enable": "1",
            "categorysJson": "[]",
            "productTagUidsJson": "[]",
            "keyword": keyword,
            "pageIndex": page_index,
            "pageSize": page_size,
        }
        if order_column:
            criteria["orderColumn"] = order_column
            criteria["asc"] = "true" if asc else "false"
        summary = self.client.ajax("/Inventory/LoadStockCountSummary", criteria)
        page = self.client.ajax("/Inventory/LoadStockCountByPage", criteria)
        items = parse_html_table(page.get("contentView") or "")
        return {
            "successed": summary.get("successed") and page.get("successed"),
            "totalRecord": summary.get("totalRecord", 0),
            "pageIndex": page_index,
            "pageSize": page_size,
            "items": items,
        }

    def stock_change_history(
        self,
        barcode: str,
        *,
        begin_time: str,
        end_time: str,
        user_id: int | None = None,
    ) -> dict[str, Any]:
        uid = user_id or self.client.user_id
        result = self.client.ajax(
            "/Inventory/LoadStockChangeHistory",
            {
                "userId": uid,
                "barcode": barcode,
                "beginDateTime": begin_time,
                "endDateTime": end_time,
                "changeType": "",
            },
        )
        return {
            "successed": result.get("successed"),
            "logs": parse_stock_change_rows(result.get("mainTableView") or ""),
            "summary": parse_summary_span(result.get("summaryView") or ""),
        }

    def list_stock_flows(
        self,
        *,
        begin_time: str,
        end_time: str,
        page_index: int = 1,
        page_size: int = 20,
        user_id: int | None = None,
    ) -> dict[str, Any]:
        uid = user_id or self.client.user_id
        criteria: dict[str, Any] = {
            "stockFlowType": "",
            "stockFlowState": "",
            "supplierUid": "",
            "cashierUid": "",
            "timeType": "0",
            "beginTime": begin_time,
            "endTime": end_time,
            "sn": "",
            "pageIndex": page_index,
            "pageSize": page_size,
        }
        form: list[tuple[str, str]] = [(k, str(v)) for k, v in criteria.items()]
        form.append(("userId", str(uid)))
        summary = self.client.ajax_form("/StockFlow/LoadStockFlowSummary", form)
        page = self.client.ajax_form("/StockFlow/LoadStockFlowByPage", form)
        flows = parse_html_table(page.get("contentView") or page.get("view") or "")
        return {
            "successed": summary.get("successed") and page.get("successed"),
            "totalRecord": summary.get("totalRecord", 0),
            "pageIndex": page_index,
            "pageSize": page_size,
            "flows": flows,
        }

    def set_product_stock_limit(
        self,
        product_uid: str,
        *,
        min_stock: float = 0,
        max_stock: float = 999,
        user_id: int | None = None,
    ) -> dict[str, Any]:
        uid = user_id or self.client.user_id
        products = [
            {
                "uid": product_uid,
                "minStock": min_stock,
                "maxStock": max_stock,
            }
        ]
        result = self.client.ajax(
            "/Product/SaveProductStockLimit",
            {
                "assignUserIds": json.dumps([uid]),
                "products": json.dumps(products),
            },
        )
        if not result.get("successed"):
            raise RuntimeError(result.get("msg") or "设置库存上下限失败")
        return result

    # ── 供应商 ────────────────────────────────────────────

    def list_suppliers(self, user_id: int | None = None) -> list[dict[str, Any]]:
        uid = user_id or self.client.user_id
        result = self.client.ajax("/Supplier/LoadSupplierDDLJson", {"userId": uid})
        if not result.get("successed"):
            raise RuntimeError(result.get("msg") or "加载供应商失败")
        raw = result.get("suppliersJson") or "[]"
        return json.loads(raw) if isinstance(raw, str) else raw

    def get_supplier_number(self) -> str:
        result = self.client.ajax("/Supplier/GetRandomCustomerNumber", {})
        if not result.get("successed"):
            raise RuntimeError(result.get("msg") or "获取供货商编号失败")
        number = result.get("number")
        if not number:
            raise RuntimeError("获取供货商编号失败")
        return str(number)

    def save_supplier(self, payload: dict[str, Any]) -> dict[str, Any]:
        result = self.client.ajax(
            "/Supplier/SaveSupplier",
            {
                "supplierJson": json.dumps(payload, ensure_ascii=False),
                "getSyncStores": "true",
            },
        )
        if not result.get("successed"):
            raise RuntimeError(result.get("msg") or "保存供货商失败")
        return result

    def create_supplier(
        self,
        name: str,
        *,
        linkman: str = "",
        tel: str = "",
        address: str = "",
        remarks: str = "",
        business_mode: str = "0",
        settlement_type: str = "2",
    ) -> dict[str, Any]:
        uid = self.client.user_id
        if not uid:
            raise RuntimeError("未获取到 userId")
        payload = new_supplier_payload(
            user_id=uid,
            name=name,
            number=self.get_supplier_number(),
            linkman=linkman,
            tel=tel,
            address=address,
            remarks=remarks,
            business_mode=business_mode,
            settlement_type=settlement_type,
        )
        result = self.save_supplier(payload)
        supplier_id = result.get("supplierId")
        supplier = next(
            (s for s in self.list_suppliers(uid) if str(s.get("id")) == str(supplier_id)),
            None,
        )
        return {
            **result,
            "supplierId": supplier_id,
            "supplier": supplier,
        }

    def delete_supplier(self, supplier_id: int | str) -> dict[str, Any]:
        result = self.client.ajax("/Supplier/DeleteSupplier", {"id": str(supplier_id)})
        if not result.get("successed"):
            raise RuntimeError(result.get("msg") or "删除供货商失败")
        return result

    # ── 营业 / 销售报表 ────────────────────────────────────

    def business_summary(
        self,
        *,
        begin_datetime: str,
        end_datetime: str,
        user_id: int | None = None,
    ) -> dict[str, Any]:
        """Dashboard 营业概况（营业实收、客单数等）。"""
        uid = user_id or self.client.user_id
        result = self.client.ajax(
            "/Dashboard/LoadBusinessSummary",
            {
                "beginDateTime": begin_datetime,
                "endDateTime": end_datetime,
                "userId": uid,
            },
        )
        return {
            "successed": result.get("successed"),
            "store_name": self.client.get_store_name(),
            "begin_datetime": begin_datetime,
            "end_datetime": end_datetime,
            "metrics": parse_business_summary_view(result.get("view") or ""),
        }

    def list_product_sale_by_page(
        self,
        *,
        begin_datetime: str,
        end_datetime: str,
        keyword: str = "",
        categorys_json: str = "[]",
        page_index: int = 1,
        page_size: int = 10000,
        user_id: int | None = None,
    ) -> dict[str, Any]:
        """ReportV2 商品销售汇总分页（与银豹后台「报表→商品销售」一致）。"""
        uid = user_id or self.client.user_id
        form: list[tuple[str, str]] = [
            ("groupByArtNo", "false"),
            ("keyword", keyword or ""),
            ("userIds[]", str(uid)),
            ("isSellWell", "1"),
            ("beginDateTime", _to_report_v2_datetime(begin_datetime)),
            ("endDateTime", _to_report_v2_datetime(end_datetime)),
            ("productbrand", ""),
            ("supplierUid", ""),
            ("productTagUidsJson", ""),
            ("tagSelect", "null"),
            ("categorysJson", categorys_json or "[]"),
            ("productbrands", "[]"),
            ("supplierUids", "[]"),
            ("isCustomer", ""),
            ("isNewly", ""),
            ("artKeyword", ""),
            ("pageIndex", str(page_index)),
            ("pageSize", str(page_size)),
            ("orderColumn", "barcode"),
            ("asc", "true"),
        ]
        page = self.client.ajax_form("/ReportV2/LoadProductSaleByPage", form)
        items = parse_html_table(page.get("contentView") or "")
        return {
            "successed": page.get("successed"),
            "totalRecord": page.get("totalRecord", len(items)),
            "pageIndex": page_index,
            "pageSize": page_size,
            "items": items,
        }

    def product_sale_summary(
        self,
        *,
        begin_datetime: str,
        end_datetime: str,
        order_source: str = "",
        keyword: str = "",
        page_index: int = 1,
        page_size: int = 20,
        user_id: int | None = None,
    ) -> dict[str, Any]:
        """商品销售明细汇总（总单数、商品实收、利润等）。"""
        uid = user_id or self.client.user_id
        criteria: dict[str, Any] = {
            "beginDateTime": begin_datetime,
            "endDateTime": end_datetime,
            "userId": uid,
            "orderSource": order_source,
            "pageIndex": page_index,
            "pageSize": page_size,
            "keyword": keyword or "",
        }
        summary = self.client.ajax("/Report/LoadProductSaleDetailsSummary", criteria)
        page = self.client.ajax("/Report/LoadProductSaleDetailsByPage", criteria)
        items = parse_html_table(page.get("contentView") or "")
        return {
            "successed": summary.get("successed") and page.get("successed"),
            "store_name": self.client.get_store_name(),
            "begin_datetime": begin_datetime,
            "end_datetime": end_datetime,
            "order_source": order_source or "全部渠道",
            "totalRecord": summary.get("totalRecord", 0),
            "summary": parse_summary_span(summary.get("summaryView") or ""),
            "pageIndex": page_index,
            "pageSize": page_size,
            "items": items,
        }

    # ── 会员充值 ──────────────────────────────────────────

    def recharge_summary(
        self,
        *,
        begin_datetime: str,
        end_datetime: str,
        user_id: int | None = None,
    ) -> dict[str, Any]:
        """会员充值汇总（总充值金额、总赠送金额、记录数）。"""
        uid = user_id or self.client.user_id
        criteria: dict[str, Any] = {
            "beginDateTime": begin_datetime,
            "endDateTime": end_datetime,
            "userId": uid,
            "pageIndex": 1,
            "pageSize": 1,
        }
        result = self.client.ajax("/CardReport/LoadRechargeLogsSummary", criteria)
        return {
            "successed": result.get("successed"),
            "store_name": self.client.get_store_name(),
            "begin_datetime": begin_datetime,
            "end_datetime": end_datetime,
            "totalRecord": result.get("totalRecord", 0),
            "summary": parse_summary_span(result.get("summaryView") or ""),
        }

    def list_recharge_logs(
        self,
        *,
        begin_datetime: str,
        end_datetime: str,
        keyword: str = "",
        payment_method: str = "",
        guider_uid: str = "",
        page_index: int = 1,
        page_size: int = 20,
        user_id: int | None = None,
    ) -> dict[str, Any]:
        """会员充值明细分页（逐笔充值流水）。"""
        uid = user_id or self.client.user_id
        summary_criteria: dict[str, Any] = {
            "beginDateTime": begin_datetime,
            "endDateTime": end_datetime,
            "userId": uid,
            "pageIndex": page_index,
            "pageSize": page_size,
            "keyword": keyword,
            "paymentMethod": payment_method,
            "guiderUid": guider_uid,
            "createUserId": str(uid) if uid else "",
        }
        page_criteria = {**summary_criteria}
        summary = self.client.ajax("/CardReport/LoadRechargeLogsSummary", summary_criteria)
        page = self.client.ajax("/CardReport/LoadRechargelogsByPage", page_criteria)
        logs = parse_html_table(page.get("contentView") or "")
        return {
            "successed": summary.get("successed") and page.get("successed"),
            "store_name": self.client.get_store_name(),
            "begin_datetime": begin_datetime,
            "end_datetime": end_datetime,
            "totalRecord": summary.get("totalRecord", 0),
            "summary": parse_summary_span(summary.get("summaryView") or ""),
            "pageIndex": page_index,
            "pageSize": page_size,
            "logs": logs,
        }

    # ── 销售单据 ──────────────────────────────────────────

    _TICKETS_EMPTY_HINT = (
        "销售单据接口返回 0 条时，不代表无营业；请改用 business_summary 或 product_sale_summary。"
    )

    def list_tickets(
        self,
        *,
        begin_time: str,
        end_time: str,
        sn: str = "",
        ticket_type: str = "0",
        page_index: int = 1,
        page_size: int = 20,
        user_ids: list[int] | None = None,
    ) -> dict[str, Any]:
        uid = self.client.user_id
        ids = user_ids or ([uid] if uid else [])
        criteria: dict[str, Any] = {
            "sn": sn,
            "beginTime": begin_time,
            "endTime": end_time,
            "cashierUid": "",
            "guiderUid": "",
            "tableUids": "[]",
            "ticketTagUids": "",
            "reversed": ticket_type,
            "onlyCustomer": "false",
            "onlyWholesale": "false",
            "onlyReturn": "false",
            "pageIndex": page_index,
            "pageSize": page_size,
        }
        form: list[tuple[str, str]] = [(k, str(v)) for k, v in criteria.items()]
        for store_id in ids:
            form.append(("userIds", str(store_id)))

        self.client.ensure_login()
        summary = self.client.ajax_form("/Report/LoadTicketSummary", form)
        page = self.client.ajax_form("/Report/LoadTicketsByPage", form)
        tickets = parse_ticket_rows(page.get("contentView") or "")
        total = summary.get("totalRecord", 0)
        result: dict[str, Any] = {
            "successed": summary.get("successed") and page.get("successed"),
            "totalRecord": total,
            "summary": parse_summary_span(summary.get("summaryView") or ""),
            "pageIndex": page_index,
            "pageSize": page_size,
            "tickets": tickets,
        }
        if total == 0:
            result["hint"] = self._TICKETS_EMPTY_HINT
        return result

    # ── 网单 / 采购 ───────────────────────────────────────

    def list_eshop_orders(
        self,
        *,
        begin_time: str,
        end_time: str,
        keyword: str = "",
        page_index: int = 1,
        page_size: int = 20,
        user_id: int | None = None,
    ) -> dict[str, Any]:
        uid = user_id or self.client.user_id
        criteria: dict[str, Any] = {
            "keyword": keyword,
            "orderState": "",
            "orderSource": "",
            "timeType": "0",
            "beginTime": begin_time,
            "endTime": end_time,
            "paymentMethod": "",
            "pageIndex": page_index,
            "pageSize": page_size,
        }
        form: list[tuple[str, str]] = [(k, str(v)) for k, v in criteria.items()]
        form.append(("userIds", str(uid)))
        summary = self.client.ajax_form("/EshopOrder/LoadOrderSummary", form)
        page = self.client.ajax_form("/EshopOrder/LoadOrdersByPage", form)
        orders = parse_html_table(page.get("contentView") or "")
        return {
            "successed": summary.get("successed") and page.get("successed"),
            "totalRecord": summary.get("totalRecord", 0),
            "pageIndex": page_index,
            "pageSize": page_size,
            "orders": orders,
        }

    def list_product_purchases(
        self,
        *,
        begin_time: str,
        end_time: str,
        keyword: str = "",
        page_index: int = 1,
        page_size: int = 20,
        user_id: int | None = None,
    ) -> dict[str, Any]:
        uid = user_id or self.client.user_id
        criteria = {
            "userId": uid,
            "cashierUid": "",
            "supplierUid": "",
            "payStatus": "",
            "status": "",
            "timeType": "0",
            "beginDatetime": begin_time,
            "endDatetime": end_time,
            "keyword": keyword,
            "pageIndex": page_index,
            "pageSize": page_size,
        }
        summary = self.client.ajax("/ProductPurchase/LoadProductPurchaseSummary", criteria)
        page = self.client.ajax("/ProductPurchase/LoadProductPurchaseByPage", criteria)
        purchases = parse_html_table(page.get("contentView") or "")
        return {
            "successed": summary.get("successed") and page.get("successed"),
            "totalRecord": summary.get("totalRecord", 0),
            "pageIndex": page_index,
            "pageSize": page_size,
            "purchases": purchases,
        }
