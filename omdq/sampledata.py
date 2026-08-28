"""Synthetic OpenMetadata exports, for testing and for load runs.

Generates a catalogue where a known number of column names carry deliberately
inconsistent descriptions, so a scan's findings can be checked against what
was planted.
"""

from __future__ import annotations

import json
import random
from typing import Dict, List, Tuple

SERVICES = ["mysql_prod", "snowflake_dw", "bigquery_mart", "postgres_ops"]
DATABASES = ["sales", "finance", "crm", "logistics", "marketing"]
SCHEMAS = ["raw", "staging", "curated", "dbo", "public"]
TABLE_STEMS = [
    "orders", "customers", "payments", "invoices", "shipments", "products",
    "sessions", "events", "accounts", "transactions", "returns", "campaigns",
    "leads", "tickets", "subscriptions", "inventory", "suppliers", "refunds",
]

# name -> the one description it is supposed to have everywhere
CANONICAL: Dict[str, str] = {
    "customer_id": "Ma dinh danh duy nhat cua khach hang.",
    "order_id": "Ma dinh danh duy nhat cua don hang.",
    "product_id": "Ma dinh danh duy nhat cua san pham.",
    "total_amount": "Tong gia tri giao dich, don vi VND.",
    "created_at": "Thoi diem ban ghi duoc tao, theo mui gio UTC.",
    "updated_at": "Thoi diem ban ghi duoc cap nhat lan cuoi, theo mui gio UTC.",
    "email": "Dia chi thu dien tu cua khach hang.",
    "phone_number": "So dien thoai lien he, dinh dang E.164.",
    "status": "Trang thai hien tai cua ban ghi.",
    "currency_code": "Ma tien te theo chuan ISO 4217.",
    "quantity": "So luong san pham trong dong don hang.",
    "unit_price": "Don gia cua mot san pham truoc thue.",
    "discount_rate": "Ty le chiet khau ap dung, gia tri tu 0 den 1.",
    "channel": "Kenh ban hang phat sinh giao dich.",
    "country_code": "Ma quoc gia theo chuan ISO 3166-1 alpha-2.",
    "is_active": "Ban ghi con hieu luc hay khong.",
    "warehouse_id": "Ma dinh danh cua kho hang.",
    "invoice_number": "So hieu hoa don do he thong ke toan cap.",
    "payment_method": "Phuong thuc thanh toan khach hang su dung.",
    "campaign_id": "Ma dinh danh cua chien dich marketing.",
}

# Plausible ways a description drifts in a real catalogue. The first few are
# pure formatting, so a correct normaliser collapses them back to one variant.
WORDING_DRIFT = [
    lambda d: d,
    lambda d: d + "  ",
    lambda d: "  " + d,
    lambda d: f"**{d}**",
    lambda d: f"<p>{d}</p>",
    lambda d: d.upper(),
    lambda d: d.rstrip(".") + " (bat buoc).",
    lambda d: "Truong nay chua " + d[0].lower() + d[1:],
]

SEMANTIC_DRIFT: Dict[str, List[str]] = {
    "customer_id": ["Ma khach hang trong he thong CRM cu.", "Khoa ngoai tro toi bang users."],
    "total_amount": ["Tong tien sau thue, don vi USD.", "Gia tri don hang chua tru chiet khau."],
    "status": ["Trang thai thanh toan cua don hang.", "Trang thai giao hang."],
    "created_at": ["Ngay ban ghi duoc nap vao kho du lieu.", "Thoi diem su kien xay ra o he thong nguon."],
    "channel": ["Kenh tiep thi dua khach hang toi.", "Kenh cham soc khach hang xu ly yeu cau."],
    "quantity": ["So luong ton kho hien tai.", "So luong da giao cho khach."],
    "email": ["Email dang nhap cua tai khoan.", "Email nhan hoa don."],
    "unit_price": ["Don gia da bao gom thue VAT.", "Gia niem yet tren website."],
}

DATA_TYPES = ["BIGINT", "VARCHAR", "DECIMAL", "TIMESTAMP", "BOOLEAN", "INT", "TEXT"]


# Word stock for inventing extra column names, so a load test can cover a
# catalogue with tens of thousands of distinct names rather than twenty.
_PREFIX = ["src", "dim", "fact", "agg", "ext", "raw", "cur", "ref", "hist", "snap"]
_SUBJECT = [
    "customer", "order", "product", "invoice", "shipment", "vendor", "account",
    "contract", "ticket", "session", "device", "branch", "region", "employee",
]
_ASPECT = [
    "code", "name", "date", "amount", "count", "flag", "ratio", "score",
    "level", "note", "ts", "key", "rank", "size",
]


def _invent_names(count: int, rng: random.Random) -> Dict[str, str]:
    """Build ``count`` extra column names, each with one correct description.

    The three word lists only combine into a couple of thousand names, so past
    that point names get a numeric suffix. Enumerating rather than sampling
    keeps the count exact however large it gets.
    """
    out: Dict[str, str] = {}
    round_number = 0
    while len(out) < count:
        for prefix in _PREFIX:
            for subject in _SUBJECT:
                for aspect in _ASPECT:
                    stem = f"{prefix}_{subject}_{aspect}"
                    name = stem if round_number == 0 else f"{stem}_{round_number}"
                    if name in CANONICAL:
                        continue
                    out[name] = (
                        f"Truong {aspect} cua thuc the {subject} trong kho du lieu."
                    )
                    if len(out) >= count:
                        return out
        round_number += 1
    return out


def write_sample(
    path: str,
    tables: int = 1000,
    columns_per_table: int = 25,
    conflict_rate: float = 0.05,
    missing_rate: float = 0.08,
    seed: int = 7,
    extra_names: int = 0,
) -> Dict[str, int]:
    """Write a JSON Lines export of ``tables`` table entities.

    ``conflict_rate`` is the share of column occurrences given a drifted
    description; ``missing_rate`` the share left blank. ``extra_names`` adds
    invented column names on top of the fixed set, for load testing.
    """
    rng = random.Random(seed)
    catalog = dict(CANONICAL)
    if extra_names:
        catalog.update(_invent_names(extra_names, rng))
    names = list(catalog)
    conflicting: set = set()
    n_columns = 0

    with open(path, "w", encoding="utf-8") as fh:
        for i in range(tables):
            service = rng.choice(SERVICES)
            database = rng.choice(DATABASES)
            schema = rng.choice(SCHEMAS)
            stem = rng.choice(TABLE_STEMS)
            table_name = f"{stem}_{i:06d}"
            fqn = f"{service}.{database}.{schema}.{table_name}"

            chosen = rng.sample(names, min(columns_per_table, len(names)))
            columns = []
            for name in chosen:
                description, drifted = _describe(
                    name, catalog[name], rng, conflict_rate, missing_rate
                )
                if drifted:
                    conflicting.add(name)
                columns.append(
                    {
                        "name": name,
                        "dataType": rng.choice(DATA_TYPES),
                        "dataLength": 255,
                        "description": description,
                        "fullyQualifiedName": f"{fqn}.{name}",
                    }
                )
                n_columns += 1

            entity = {
                "id": f"{i:08x}-0000-0000-0000-000000000000",
                "name": table_name,
                "fullyQualifiedName": fqn,
                "tableType": "Regular",
                "description": f"Bang du lieu {stem}.",
                "service": {"name": service, "type": "databaseService"},
                "database": {"name": database, "type": "database"},
                "databaseSchema": {"name": schema, "type": "databaseSchema"},
                "columns": columns,
            }
            fh.write(json.dumps(entity, ensure_ascii=False) + "\n")

    return {
        "tables": tables,
        "columns": n_columns,
        "distinct_names": len(catalog),
        "conflicting_names": len(conflicting),
    }


def _describe(
    name: str,
    canonical: str,
    rng: random.Random,
    conflict_rate: float,
    missing_rate: float,
) -> Tuple[str, bool]:
    roll = rng.random()
    if roll < missing_rate:
        return rng.choice(["", "", "TBD", "n/a"]), False
    if roll < missing_rate + conflict_rate:
        alternatives = SEMANTIC_DRIFT.get(name)
        if alternatives:
            return rng.choice(alternatives), True
        text = rng.choice(WORDING_DRIFT)(canonical)
        return text, text.strip().casefold() != canonical.strip().casefold()
    return canonical, False
