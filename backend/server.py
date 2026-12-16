import asyncio
import sys
import copy
import re
import hashlib
import hmac
import secrets
import json
import logging
import math
import os
import uuid
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated, List, Literal, Optional
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import bcrypt
import httpx
import jwt
import razorpay
from dotenv import load_dotenv
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, Response
from motor.motor_asyncio import AsyncIOMotorClient
from pydantic import BaseModel, EmailStr, Field, field_validator, model_validator
from pymongo import ASCENDING, DESCENDING, IndexModel
from pymongo.errors import DuplicateKeyError, PyMongoError
from firebase_identity import verify_identity
import google_places
from rate_limit import enforce_rate_limit
from logistics import road_route, departure_at, delivery_window
from instalments import payment_plan, create_instalment, confirm_instalment, reconcile_instalments
from invoice_pdf import build_invoice_pdf
from starlette.middleware.cors import CORSMiddleware

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / ".env")

client = AsyncIOMotorClient(os.environ["MONGO_URL"])
db = client[os.environ["DB_NAME"]]

JWT_SECRET = os.environ.get("JWT_SECRET", "")
ALLOW_LEGACY_AUTH = os.environ.get("ALLOW_LEGACY_AUTH", "false").lower() == "true"
if ALLOW_LEGACY_AUTH and len(JWT_SECRET) < 32:
    raise RuntimeError("Legacy authentication requires JWT_SECRET with at least 32 characters")
ADMIN_EMAIL = os.environ.get("ADMIN_EMAIL", "").strip().lower()
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")
SUPPLIER = {
    "name": os.environ["SUPPLIER_NAME"],
    "gstin": os.environ["SUPPLIER_GSTIN"],
    "state": os.environ["SUPPLIER_STATE"],
    "address": os.environ["SUPPLIER_ADDRESS"],
    "pan": os.environ["SUPPLIER_PAN"],
    "bank": {
        "account_name": os.environ.get("SUPPLIER_BANK_ACCOUNT_NAME") or os.environ["SUPPLIER_NAME"], "bank_name": os.environ["SUPPLIER_BANK_NAME"],
        "account_number": os.environ["SUPPLIER_BANK_ACCOUNT"], "ifsc": os.environ["SUPPLIER_BANK_IFSC"],
        "branch": os.environ["SUPPLIER_BANK_BRANCH"],
    },
}
APP_ENV = os.environ["APP_ENV"]
APP_VERSION = os.environ["APP_VERSION"]
COMMISSION_RATE = 0.05
FLEET_RESERVATION_HOLD_MINUTES = 15
DEFAULT_PRODUCTION_PUBLIC_API_BASE_URL = "https://luggease-4oe2nqwp.uc.gateway.dev"

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)

INDEXES: dict[str, list[IndexModel]] = {
    "request_limits": [IndexModel([("expires_at", ASCENDING)], expireAfterSeconds=0)],
    "payment_sessions": [IndexModel([("session_key", ASCENDING)], unique=True),IndexModel([("razorpay_order_id", ASCENDING)],unique=True,sparse=True)],
    "transfer_agreements": [IndexModel([("agreement_id", ASCENDING)], unique=True)],
    "delivery_signatures": [IndexModel([("order_id", ASCENDING)], unique=True)],
    "pickup_signatures": [IndexModel([("order_id", ASCENDING)], unique=True)],
    "tracking_points": [IndexModel([("order_id", ASCENDING),("received_at", ASCENDING)]), IndexModel([("recorded_at", ASCENDING)], expireAfterSeconds=2592000)],
    "traffic_evidence": [IndexModel([("evidence_id", ASCENDING)], unique=True)],
    "users": [
        IndexModel([("email", ASCENDING)], name="email", unique=True),
        IndexModel([("user_id", ASCENDING)], name="user_id", unique=True),
        IndexModel([("firebase_uid", ASCENDING)], name="firebase_uid", unique=True, sparse=True),
        IndexModel([("role", ASCENDING), ("partner_status", ASCENDING)], name="role_status"),
    ],
    "user_sessions": [
        IndexModel([("session_token", ASCENDING)], name="session_token", unique=True),
        IndexModel([("user_id", ASCENDING)], name="user_id"),
        IndexModel([("expires_at", ASCENDING)], name="expires_ttl", expireAfterSeconds=0),
    ],
    "orders": [
        IndexModel([("order_id", ASCENDING)], name="order_id", unique=True),
        IndexModel([("customer_id", ASCENDING), ("created_at", DESCENDING)], name="customer_created"),
        IndexModel([("partner_id", ASCENDING), ("created_at", DESCENDING)], name="partner_created"),
        IndexModel([("status", ASCENDING), ("created_at", DESCENDING)], name="status_created"),
        IndexModel([("razorpay_order_id", ASCENDING)], name="rzp_order"),
    ],
    "fleet_vehicles": [
        IndexModel([("vehicle_id", ASCENDING)], name="vehicle_id", unique=True),
        IndexModel([("registration_number", ASCENDING)], name="registration_number", unique=True),
    ],
    "fleet_reservations": [
        IndexModel([("vehicle_id", ASCENDING), ("move_date", ASCENDING), ("time_slot", ASCENDING)],
                   name="vehicle_schedule", unique=True),
        IndexModel([("order_id", ASCENDING)], name="reservation_order", unique=True),
        IndexModel([("status", ASCENDING), ("expires_at", ASCENDING)], name="reservation_expiry"),
    ],
    "counters": [IndexModel([("key", ASCENDING)], name="key", unique=True)],
}


# MongoDB schema validation: rejects malformed writes at the database level.
VALIDATORS: dict[str, dict] = {
    "users": {"$jsonSchema": {
        "bsonType": "object",
        "required": ["user_id", "email", "created_at"],
        "properties": {
            "user_id": {"bsonType": "string", "pattern": "^user_"},
            "email": {"bsonType": "string"},
            "role": {"enum": [None, "customer", "partner", "admin"]},
            "partner_status": {"enum": [None, "incomplete", "pending", "approved", "rejected"]},
            "providers": {"bsonType": "array"},
        },
    }},
    "orders": {"$jsonSchema": {
        "bsonType": "object",
        "required": ["order_id", "customer_id", "status", "quote", "pickup_address", "drop_address", "created_at"],
        "properties": {
            "order_id": {"bsonType": "string"},
            "customer_id": {"bsonType": "string"},
            "status": {"enum": ["pending_payment", "paid", "assigned", "picked_up", "in_transit", "delivered", "cancelled"]},
            "quote": {"bsonType": "object", "required": ["taxable_value", "grand_total", "gst", "platform_commission", "partner_payout"]},
            "partner_id": {"bsonType": ["string", "null"]},
        },
    }},
}


async def ensure_validators() -> None:
    existing = set(await db.list_collection_names())
    for name, validator in VALIDATORS.items():
        try:
            if name in existing:
                await db.command({"collMod": name, "validator": validator, "validationLevel": "moderate"})
            else:
                await db.create_collection(name, validator=validator, validationLevel="moderate")
        except Exception as exc:
            logger.error("ensure_validators(%s): %s", name, exc)


async def ensure_indexes() -> None:
    for collection, models in INDEXES.items():
        for model in models:
            try:
                await db[collection].create_indexes([model])
            except Exception as exc:
                logger.error("ensure_indexes(%s.%s): %s", collection, model.document["name"], exc)
                if model.document.get("unique"):
                    raise RuntimeError(f"Required unique index failed: {collection}.{model.document['name']}") from exc


@asynccontextmanager
async def lifespan(app: FastAPI):
    await ensure_validators()
    await ensure_indexes()
    await seed_admin()
    try:
        yield
    finally:
        client.close()


app = FastAPI(lifespan=lifespan)


@app.get("/health", include_in_schema=False)
@app.head("/health", include_in_schema=False)
async def health():
    return {"status": "ok"}


api = APIRouter(prefix="/api")


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.isoformat()


# ----------------------------------------------------------------------------
# Catalog & pricing
# ----------------------------------------------------------------------------
ITEMS = [
    {"key": "parcel_small", "name": "Small Parcel / Documents", "weight": 5, "size": "light", "pack_hours": 0.1, "material": 20, "icon": "package-variant-closed"},
    {"key": "carton_box", "name": "Carton Box (Medium)", "weight": 20, "size": "light", "pack_hours": 0.25, "material": 60, "icon": "package-variant"},
    {"key": "clothes", "name": "Clothes (per bag)", "weight": 10, "size": "light", "pack_hours": 0.25, "material": 60, "icon": "tshirt-crew"},
    {"key": "kitchen_utensils", "name": "Kitchen Utensils (per box)", "weight": 15, "size": "heavy", "pack_hours": 0.5, "material": 120, "icon": "pot-steam"},
    {"key": "fridge_single", "min_vehicle": "three_wheeler", "name": "Fridge (Single Door)", "weight": 45, "size": "heavy", "pack_hours": 0.5, "material": 250, "icon": "fridge-outline"},
    {"key": "fridge_double", "min_vehicle": "mini_truck", "name": "Fridge (Double Door)", "weight": 80, "size": "heavy", "pack_hours": 0.75, "material": 400, "icon": "fridge"},
    {"key": "sofa", "min_vehicle": "mini_truck", "name": "Sofa (3 Seater)", "weight": 70, "size": "heavy", "pack_hours": 0.75, "material": 350, "icon": "sofa"},
    {"key": "couch", "min_vehicle": "three_wheeler", "name": "Couch (2 Seater)", "weight": 45, "size": "heavy", "pack_hours": 0.5, "material": 250, "icon": "sofa-single"},
    {"key": "dining_table", "min_vehicle": "mini_truck", "name": "Dining Table (4-6 Seater)", "weight": 50, "size": "heavy", "pack_hours": 1.0, "material": 400, "icon": "table-furniture"},
    {"key": "tv", "name": "TV Set", "weight": 15, "size": "heavy", "pack_hours": 0.5, "material": 300, "icon": "television"},
    {"key": "washing_machine", "min_vehicle": "mini_truck", "name": "Washing Machine", "weight": 65, "size": "heavy", "pack_hours": 0.5, "material": 300, "icon": "washing-machine"},
    {"key": "cot", "min_vehicle": "mini_truck", "name": "Cot", "weight": 40, "size": "heavy", "pack_hours": 1.0, "material": 250, "icon": "bed-single-outline"},
    {"key": "bed", "min_vehicle": "mini_truck", "name": "Bed (Double / King)", "weight": 90, "size": "heavy", "pack_hours": 1.5, "material": 450, "icon": "bed-king-outline"},
    {"key": "mattress", "name": "Mattress", "weight": 20, "size": "heavy", "pack_hours": 0.25, "material": 150, "icon": "bed-outline"},
]
ITEM_MAP = {i["key"]: i for i in ITEMS}

VEHICLES = [
    {"key": "two_wheeler", "name": "2-Wheeler", "max_kg": 20, "base": 45, "per_km": 45, "icon": "moped"},
    {"key": "three_wheeler", "name": "3-Wheeler", "max_kg": 500, "base": 125, "per_km": 140, "icon": "rickshaw"},
    {"key": "mini_truck", "name": "Mini Truck (Tata Ace)", "max_kg": 750, "base": 150, "per_km": 175, "icon": "truck-outline"},
    {"key": "pickup_8ft", "name": "Pickup 8ft", "max_kg": 1250, "base": 550, "per_km": 32, "icon": "truck"},
    {"key": "truck_14ft", "name": "Truck 14ft", "max_kg": 3500, "base": 1400, "per_km": 48, "icon": "truck-cargo-container"},
]
VEHICLE_KEYS = [v["key"] for v in VEHICLES]
FREE_KM = 2
HANDLING_PER_KG = 2.0
FLOOR_PER_KG = 0.5
LABOUR_RATE = {"shift_only": 200, "pack_and_shift": 350}  # per helper per hour (INR)
STOP_CHARGE = 100          # per extra pickup/drop stop (Porter multi-stop)
JUNK_FEE = {"heavy": 150, "light": 30}  # eco-disposal / donation drop per item (Lugg junk removal)
INTERCITY_KM = 100
TOLL_PER_KM = 2.0          # toll & state-permit estimate beyond 100 km
TIP_MAX = 2000
GST_RULES = {
    "shift_only": {"rate": 5, "sac": "996511", "desc": "Road transport services of goods (GTA)"},
    "pack_and_shift": {"rate": 18, "sac": "996729", "desc": "Packing & moving services (composite supply)"},
}
SERVICE_CATEGORIES = [
    {"key": "home_shifting", "name": "Home shifting", "desc": "Full house or room moves with helpers", "icon": "home-export-outline"},
    {"key": "furniture", "name": "Furniture & appliances", "desc": "Sofa, bed, fridge, washing machine", "icon": "sofa"},
    {"key": "store_pickup", "name": "Store pickup", "desc": "Bring home what you bought from any store", "icon": "storefront-outline"},
    {"key": "parcel", "name": "Send a parcel", "desc": "2-Wheeler for documents & small boxes", "icon": "package-variant-closed"},
    {"key": "junk_removal", "name": "Junk removal", "desc": "Haul away or donate old items", "icon": "delete-sweep-outline"},
    {"key": "intercity", "name": "Intercity move", "desc": "City to city with toll & permit included", "icon": "highway"},
]
CATEGORY_KEYS = [c["key"] for c in SERVICE_CATEGORIES]
COUPONS = {
    "FIRST50": {"type": "flat", "value": 50, "min": 300, "desc": "₹50 off on bookings above ₹300"},
    "LUGG10": {"type": "percent", "value": 10, "max": 200, "min": 500, "desc": "10% off up to ₹200 on bookings above ₹500"},
    "MOVE200": {"type": "flat", "value": 200, "min": 3000, "category": "home_shifting", "desc": "₹200 off home shifting above ₹3,000"},
}
CANCELLATION_FEE = 100  # once a partner is assigned
TIME_SLOTS = ["Now", "08:00-10:00", "10:00-12:00", "12:00-14:00", "14:00-16:00", "16:00-18:00", "18:00-20:00"]

INDIAN_STATES = [
    "Andhra Pradesh", "Arunachal Pradesh", "Assam", "Bihar", "Chhattisgarh", "Delhi", "Goa", "Gujarat",
    "Haryana", "Himachal Pradesh", "Jammu and Kashmir", "Jharkhand", "Karnataka", "Kerala", "Madhya Pradesh",
    "Maharashtra", "Manipur", "Meghalaya", "Mizoram", "Nagaland", "Odisha", "Puducherry", "Punjab", "Rajasthan",
    "Sikkim", "Tamil Nadu", "Telangana", "Tripura", "Uttar Pradesh", "Uttarakhand", "West Bengal",
]


class ItemQty(BaseModel):
    key: str
    qty: int = Field(ge=1, le=100)


class QuoteRequest(BaseModel):
    pickup_address: str = Field(min_length=3,max_length=500)
    drop_address: str = Field(min_length=3,max_length=500)
    pickup_state: str
    drop_state: str
    pickup_city: Optional[str] = Field(default=None, max_length=100)
    drop_city: Optional[str] = Field(default=None, max_length=100)
    distance_km: float = Field(gt=0, le=3000)
    items: List[ItemQty] = Field(min_length=1,max_length=100)
    service_type: Literal["shift_only", "pack_and_shift"]
    service_category: str = "home_shifting"
    vehicle_key: Optional[str] = None
    helpers: Optional[int] = Field(default=None, ge=0, le=6)
    hours: Optional[float] = Field(default=None, ge=0, le=72)
    extra_stops: List[Annotated[str, Field(min_length=3,max_length=500)]] = Field(default_factory=list, max_length=3)
    pickup_floor: int = Field(default=0, ge=0, le=50)
    drop_floor: int = Field(default=0, ge=0, le=50)
    lift_available: bool = True
    coupon_code: Optional[str] = None
    tip: float = Field(default=0, ge=0, le=TIP_MAX)
    customer_gstin: Optional[str] = None
    move_date: Optional[str] = None
    time_slot: Optional[str] = None
    agreement_id: Optional[str] = None


def r2(x: float) -> float:
    return round(x + 1e-9, 2)


def recommended_helpers(total_kg: float, service_type: str) -> int:
    if total_kg <= 20:
        return 1 if service_type == "pack_and_shift" else 0
    if total_kg <= 100:
        return 1
    if total_kg <= 500:
        return 2
    return 3


def apply_coupon(code: Optional[str], subtotal: float, category: str):
    """Returns (discount, applied_code, message)."""
    if not code:
        return 0.0, None, None
    c = COUPONS.get(code.strip().upper())
    if not c:
        return 0.0, None, "Invalid coupon code"
    if c.get("category") and c["category"] != category:
        return 0.0, None, "Coupon not valid for this service"
    if subtotal < c["min"]:
        return 0.0, None, f"Add ₹{c['min'] - subtotal:,.0f} more to use this coupon"
    disc = c["value"] if c["type"] == "flat" else min(subtotal * c["value"] / 100, c["max"])
    return r2(disc), code.strip().upper(), c["desc"]


def compute_quote(q: QuoteRequest, with_options: bool = True,
                  available_vehicle_keys: Optional[set[str]] = None) -> dict:
    if q.pickup_state not in INDIAN_STATES or q.drop_state not in INDIAN_STATES:
        raise HTTPException(400, "Choose a supported pickup state to continue.")
    if q.service_category not in CATEGORY_KEYS:
        raise HTTPException(400, "Choose a delivery service to continue.")
    lines, total_kg, heavy_kg, est_pack_hours, material, junk_fee = [], 0.0, 0.0, 0.0, 0.0, 0.0
    for it in q.items:
        item = ITEM_MAP.get(it.key)
        if not item:
            raise HTTPException(400, "An item in your list is unavailable. Review the item list and try again.")
        kg = item["weight"] * it.qty
        total_kg += kg
        if item["size"] == "heavy":
            heavy_kg += kg
        est_pack_hours += item["pack_hours"] * it.qty
        material += item["material"] * it.qty
        junk_fee += JUNK_FEE[item["size"]] * it.qty
        lines.append({"key": it.key, "name": item["name"], "qty": it.qty, "unit_kg": item["weight"], "total_kg": kg, "icon": item["icon"]})

    min_idx = max([VEHICLE_KEYS.index(ITEM_MAP[i.key].get("min_vehicle", "two_wheeler")) for i in q.items] + [0])
    if heavy_kg > 0:
        min_idx = max(min_idx, 1)
    eligible = [v for i, v in enumerate(VEHICLES)
                if i >= min_idx and v["max_kg"] >= total_kg
                and (available_vehicle_keys is None or v["key"] in available_vehicle_keys)]
    if not eligible:
        if available_vehicle_keys is not None:
            raise HTTPException(409, "No fleet vehicle is available for this load and pickup time.")
        raise HTTPException(400, "Load exceeds 3500 kg. Please split into multiple bookings.")
    if q.vehicle_key:
        vehicle = next((v for v in eligible if v["key"] == q.vehicle_key), None)
        if not vehicle:
            if available_vehicle_keys is not None:
                raise HTTPException(409, "The selected vehicle is unavailable for this load and pickup time.")
            raise HTTPException(400, "Selected vehicle is too small for this load")
    else:
        vehicle = eligible[0]

    # Helpers (Lugg Pros / Porter labour). Pack & Shift always needs at least one packer.
    rec_helpers = recommended_helpers(total_kg, q.service_type)
    min_helpers = 1 if q.service_type == "pack_and_shift" else 0
    helpers = rec_helpers if q.helpers is None else max(q.helpers, min_helpers)

    shift_hours = max(1.0, math.ceil(total_kg / 150 * 2) / 2) if total_kg > 20 else 0.0
    pack_hours = math.ceil(est_pack_hours * 2) / 2 if q.service_type == "pack_and_shift" else 0.0
    recommended_hours = shift_hours + pack_hours
    billable_labour = helpers > 0
    min_hours = (1.0 if total_kg > 20 else 0.5) if billable_labour else 0.0
    hours = recommended_hours if q.hours is None else q.hours
    hours = max(hours, min_hours) if billable_labour else 0.0

    km_beyond_free = max(q.distance_km - FREE_KM, 0)
    base = vehicle["base"]
    distance_charge = vehicle["per_km"] * km_beyond_free
    handling = HANDLING_PER_KG * heavy_kg if billable_labour else 0.0
    labour = LABOUR_RATE[q.service_type] * hours * helpers
    packing_material = material if q.service_type == "pack_and_shift" else 0.0
    floors = 0 if q.lift_available else (q.pickup_floor + q.drop_floor)
    floor_charge = FLOOR_PER_KG * heavy_kg * floors if billable_labour else 0.0
    stops = [s.strip() for s in q.extra_stops if s.strip()]
    stop_charge = STOP_CHARGE * len(stops)
    toll = TOLL_PER_KM * max(q.distance_km - INTERCITY_KM, 0)
    junk = junk_fee if q.service_category == "junk_removal" else 0.0

    charges = [
        {"label": f"Base fare ({vehicle['name']}, first {FREE_KM} km)", "amount": r2(base)},
        {"label": f"Distance charge ({r2(km_beyond_free)} km × ₹{vehicle['per_km']}/km)", "amount": r2(distance_charge)},
        {"label": f"Extra stops ({len(stops)} × ₹{STOP_CHARGE})", "amount": r2(stop_charge)},
        {"label": f"Toll & state permit estimate ({r2(max(q.distance_km - INTERCITY_KM, 0))} km × ₹{TOLL_PER_KM:g})", "amount": r2(toll)},
        {"label": f"Loading/unloading by weight ({r2(heavy_kg)} kg × ₹{HANDLING_PER_KG:g})", "amount": r2(handling)},
        {"label": f"Labour ({helpers} helper{'s' if helpers != 1 else ''} × {hours:g} hr × ₹{LABOUR_RATE[q.service_type]})", "amount": r2(labour)},
        {"label": "Packing material", "amount": r2(packing_material)},
        {"label": f"Floor charge ({floors} floor(s) without lift)", "amount": r2(floor_charge)},
        {"label": "Eco-disposal / donation drop fee", "amount": r2(junk)},
    ]
    charges = [c for c in charges if c["amount"] > 0 or c["label"].startswith("Base")]
    subtotal = r2(sum(c["amount"] for c in charges))
    discount, coupon, coupon_msg = apply_coupon(q.coupon_code, subtotal, q.service_category)
    if discount:
        charges.append({"label": f"Coupon discount ({coupon})", "amount": -discount})
    taxable = r2(subtotal - discount)

    rule = GST_RULES[q.service_type]
    place_of_supply = q.pickup_state
    intra = place_of_supply == SUPPLIER["state"]
    gst_total = r2(taxable * rule["rate"] / 100)
    if intra:
        cgst = r2(gst_total / 2)
        sgst = r2(gst_total - cgst)
        igst = 0.0
    else:
        cgst = sgst = 0.0
        igst = gst_total
    gross = taxable + gst_total
    invoice_total = float(math.floor(gross + 0.5))  # round half up, as on Indian tax invoices
    round_off = r2(invoice_total - gross)
    tip = r2(q.tip)
    grand_total = r2(invoice_total + tip)
    commission = r2(taxable * COMMISSION_RATE)
    payout = r2(taxable - commission + tip)

    options = []
    if with_options:
        for v in eligible:
            alt = compute_quote(q.model_copy(update={"vehicle_key": v["key"], "coupon_code": None, "tip": 0}), with_options=False)
            options.append({**v, "estimate": alt["grand_total"]})

    return {
        "items": lines,
        "total_weight_kg": r2(total_kg),
        "vehicle": vehicle,
        "vehicle_options": options,
        "service_type": q.service_type,
        "service_category": q.service_category,
        "helpers": helpers,
        "recommended_helpers": rec_helpers,
        "min_helpers": min_helpers,
        "recommended_hours": recommended_hours,
        "labour_billable": billable_labour,
        "min_hours": min_hours,
        "hours": hours,
        "distance_km": r2(q.distance_km),
        "extra_stops": stops,
        "charges": charges,
        "subtotal": subtotal,
        "discount": discount,
        "coupon_code": coupon,
        "coupon_message": coupon_msg,
        "taxable_value": taxable,
        "gst": {
            "sac": rule["sac"], "description": rule["desc"], "rate": rule["rate"],
            "supply_type": "Intra-State" if intra else "Inter-State",
            "cgst_rate": rule["rate"] / 2 if intra else 0, "sgst_rate": rule["rate"] / 2 if intra else 0,
            "igst_rate": 0 if intra else rule["rate"],
            "cgst": cgst, "sgst": sgst, "igst": igst, "total": gst_total,
        },
        "place_of_supply": place_of_supply,
        "round_off": round_off,
        "invoice_total": invoice_total,
        "tip": tip,
        "grand_total": grand_total,
        "amount_in_words": amount_in_words(int(invoice_total)),
        "commission_rate": COMMISSION_RATE * 100,
        "platform_commission": commission,
        "partner_payout": payout,
    }


ONES = ["", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten", "Eleven", "Twelve",
        "Thirteen", "Fourteen", "Fifteen", "Sixteen", "Seventeen", "Eighteen", "Nineteen"]
TENS = ["", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety"]


def _two(n: int) -> str:
    return ONES[n] if n < 20 else (TENS[n // 10] + (" " + ONES[n % 10] if n % 10 else ""))


def _three(n: int) -> str:
    h, rest = divmod(n, 100)
    parts = []
    if h:
        parts.append(ONES[h] + " Hundred")
    if rest:
        parts.append(_two(rest))
    return " ".join(parts)


def amount_in_words(n: int) -> str:
    if n == 0:
        return "Rupees Zero Only"
    parts = []
    crore, n = divmod(n, 10_000_000)
    lakh, n = divmod(n, 100_000)
    thousand, n = divmod(n, 1000)
    if crore:
        parts.append(_three(crore) + " Crore")
    if lakh:
        parts.append(_two(lakh) + " Lakh")
    if thousand:
        parts.append(_two(thousand) + " Thousand")
    if n:
        parts.append(_three(n))
    return "Rupees " + " ".join(parts) + " Only"


# ----------------------------------------------------------------------------
# Auth (email/password JWT + Emergent Google sessions share one users collection)
# ----------------------------------------------------------------------------
def public_user(u: dict) -> dict:
    return {
        "user_id": u["user_id"], "email": u["email"], "name": u.get("name") or "",
        "picture": u.get("picture"), "role": u.get("role"), "phone": u.get("phone"),
        "partner_status": u.get("partner_status"), "partner_profile": u.get("partner_profile"),
        "rating": r2(u["rating_sum"] / u["rating_count"]) if u.get("rating_count") else None,
        "rating_count": u.get("rating_count", 0),
    }


def issue_jwt(user_id: str) -> str:
    n = now_utc()
    return jwt.encode({"sub": user_id, "iat": n, "exp": n + timedelta(days=7)}, JWT_SECRET, algorithm="HS256")


async def firebase_profile(claims: dict, create: bool = False) -> dict:
    uid = claims["uid"]
    # Only a signed, administrator-provisioned claim can grant this role.
    admin_access = claims.get("luggeaseAdmin") is True and claims.get("email_verified") is True
    user = await db.users.find_one({"firebase_uid": uid}, {"_id": 0})
    if user:
        if user.get("admin_claim_required") and not admin_access:
            raise HTTPException(403, "Administrator access is no longer available. Contact support.")
        if admin_access and (user.get("role") != "admin" or not user.get("admin_claim_required")):
            await db.users.update_one({"firebase_uid": uid}, {"$set": {"role": "admin", "admin_claim_required": True}})
            user.update({"role": "admin", "admin_claim_required": True})
        return user
    if not create:
        raise HTTPException(401, "Complete account setup first")
    # Do not link an existing privileged/legacy account just because its email matches.
    existing = await db.users.find_one({"email": claims["email"].strip().lower()}, {"_id": 0})
    if existing:
        # Another request may have enrolled this same verified UID after our first lookup.
        if existing.get("firebase_uid") == uid:
            return existing
        raise HTTPException(409, "This account needs help completing sign-in. Please contact support.")
    user = {"user_id": f"user_{uuid.uuid4().hex[:12]}", "firebase_uid": uid,
            "email": claims["email"].strip().lower(), "name": claims.get("name") or "",
            "picture": claims.get("picture"), "role": "admin" if admin_access else None,
            "admin_claim_required": admin_access, "created_at": iso(now_utc())}
    try:
        await db.users.insert_one(user)
    except DuplicateKeyError:
        user = await db.users.find_one({"firebase_uid": uid}, {"_id": 0})
        if not user:
            raise HTTPException(409, "Account already exists; contact support")
    return user


def bearer(request: Request) -> str:
    header = request.headers.get("Authorization", "")
    if os.environ.get("TRUST_API_GATEWAY") == "true":
        # Gateway replaces Authorization with its IAM token; verify the original
        # Firebase token independently, including revocation and email verification.
        header = request.headers.get("X-Forwarded-Authorization", header)
    if not header.lower().startswith("bearer ") or not header[7:].strip():
        raise HTTPException(401, "Please sign in to continue.")
    return header[7:].strip()


async def current_user(request: Request) -> dict:
    token = bearer(request)
    if ALLOW_LEGACY_AUTH:
        try:
            user_id = jwt.decode(token, JWT_SECRET, algorithms=["HS256"]).get("sub")
        except jwt.InvalidTokenError:
            user_id = None
        if user_id:
            user = await db.users.find_one({"user_id": user_id}, {"_id": 0})
            if user:
                return user
    claims = await verify_identity(token)
    return await firebase_profile(claims)


@api.post("/auth/firebase/session")
async def firebase_session(request: Request):
    claims = await verify_identity(bearer(request))
    return public_user(await firebase_profile(claims, create=True))


def require_role(*roles: str):
    async def dep(user=Depends(current_user)):
        if user.get("role") not in roles:
            raise HTTPException(403, "Your account does not have permission to do this.")
        return user
    return dep


class RegisterBody(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    email: EmailStr
    password: str = Field(min_length=8, max_length=72)


class LoginBody(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=72)


@api.post("/auth/register")
async def register(body: RegisterBody):
    if not ALLOW_LEGACY_AUTH:
        raise HTTPException(410, "This sign-in method is no longer supported. Please sign in using email or Google.")
    email = body.email.strip().lower()
    if await db.users.find_one({"email": email}):
        raise HTTPException(409, "An account already exists for this email")
    user = {
        "user_id": f"user_{uuid.uuid4().hex[:12]}", "email": email, "name": body.name.strip(),
        "password_hash": bcrypt.hashpw(body.password.encode(), bcrypt.gensalt(12)).decode(),
        "providers": ["password"], "role": None, "created_at": iso(now_utc()),
    }
    await db.users.insert_one(user)
    return {"token": issue_jwt(user["user_id"]), "user": public_user(user)}


@api.post("/auth/login")
async def login(body: LoginBody):
    if not ALLOW_LEGACY_AUTH:
        raise HTTPException(410, "This sign-in method is no longer supported. Please sign in using email or Google.")
    user = await db.users.find_one({"email": body.email.strip().lower()}, {"_id": 0})
    ok = bool(user and user.get("password_hash") and bcrypt.checkpw(body.password.encode(), user["password_hash"].encode()))
    if not ok:
        raise HTTPException(401, "Invalid email or password")
    return {"token": issue_jwt(user["user_id"]), "user": public_user(user)}


@api.get("/auth/me")
async def me(user=Depends(current_user)):
    return public_user(user)


@api.post("/auth/logout")
async def logout(request: Request):
    token = request.headers.get("Authorization", "")[7:].strip()
    if token:
        await db.user_sessions.delete_one({"session_token": token})
    return {"ok": True}


class RoleBody(BaseModel):
    role: Literal["customer", "partner"]
    phone: Optional[str] = None


@api.post("/auth/role")
async def set_role(body: RoleBody, user=Depends(current_user)):
    if user.get("role") == "admin":
        raise HTTPException(400, "Admin role cannot be changed")
    if user.get("role") and user["role"] != body.role:
        raise HTTPException(400, "Role already chosen for this account. Use a different account for the other role.")
    update = {"role": body.role}
    if body.phone:
        update["phone"] = body.phone
    if body.role == "partner" and not user.get("partner_status"):
        update["partner_status"] = "incomplete"
    result = await db.users.update_one({"user_id": user["user_id"], "role": user.get("role")}, {"$set": update})
    if result.matched_count != 1:
        raise HTTPException(409, "Account role changed. Refresh before continuing.")
    return public_user(await db.users.find_one({"user_id": user["user_id"]}, {"_id": 0}))


# ----------------------------------------------------------------------------
# Catalog / geo / quote
# ----------------------------------------------------------------------------
@api.get("/catalog")
async def catalog():
    return {"items": ITEMS, "vehicles": VEHICLES, "states": INDIAN_STATES, "supplier": SUPPLIER,
            "gst_rules": GST_RULES, "commission_rate": COMMISSION_RATE * 100, "categories": SERVICE_CATEGORIES,
            "coupons": [{"code": k, "desc": v["desc"]} for k, v in COUPONS.items()], "time_slots": TIME_SLOTS,
            "cancellation_fee": CANCELLATION_FEE, "stop_charge": STOP_CHARGE,
            "payment_configuration": payment_configuration()}


async def limit_places(user):
    await enforce_rate_limit(db.request_limits,user['user_id'],now_utc())


@api.get("/places/autocomplete")
async def places_autocomplete(response: Response, input: str = Query(min_length=3, max_length=200),
                              session_token: str = Query(pattern=r"^[A-Za-z0-9_-]{16,36}$"),
                              user=Depends(current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    await limit_places(user)
    if len(input.strip()) < 3:
        raise HTTPException(422, "Enter at least three characters")
    return await google_places.autocomplete(input, session_token)


@api.get("/places/details/{place_id}")
async def place_details(place_id: str, response: Response,
                        session_token: str = Query(pattern=r"^[A-Za-z0-9_-]{16,36}$"),
                        user=Depends(current_user)):
    if not 1 <= len(place_id) <= 256 or not all(c.isalnum() or c in "_-" for c in place_id):
        raise HTTPException(422, "This address suggestion is no longer available. Search and select the address again.")
    response.headers["Cache-Control"] = "private, no-store"
    await limit_places(user)
    return await google_places.details(place_id, session_token)


class DistanceBody(BaseModel):
    pickup: str = Field(min_length=3, max_length=500)
    drop: str = Field(min_length=3, max_length=500)
    extra_stops: List[Annotated[str, Field(min_length=3,max_length=500)]] = Field(default_factory=list, max_length=3)
    move_date: Optional[str] = None
    time_slot: Optional[str] = None


def fleet_schedule(body: QuoteRequest) -> tuple[str, str, datetime]:
    departure = departure_at(body.move_date, body.time_slot)
    local_departure = departure.astimezone(ZoneInfo("Asia/Kolkata"))
    slot = body.time_slot or "Now"
    if slot == "Now":
        slot = f"Now-{local_departure:%H:%M}"
    return local_departure.strftime("%d-%m-%Y"), slot, departure


async def available_fleet_vehicles(body: QuoteRequest, vehicle_key: Optional[str] = None) -> list[dict]:
    move_date, time_slot, _ = fleet_schedule(body)
    now = iso(now_utc())
    active_orders = await db.orders.find(
        {"status": {"$in": ["assigned", "picked_up", "in_transit"]}, "is_test": {"$ne": True}},
        {"_id": 0, "order_id": 1},
    ).to_list(1000)
    active_order_ids = [order["order_id"] for order in active_orders]
    busy_reservations = await db.fleet_reservations.find(
        {"order_id": {"$in": active_order_ids}, "status": "confirmed"},
        {"_id": 0, "vehicle_id": 1},
    ).to_list(1000) if active_order_ids else []
    busy_vehicle_ids = {reservation["vehicle_id"] for reservation in busy_reservations}
    vehicles = await db.fleet_vehicles.find(
        {"vehicle_type": {"$in": VEHICLE_KEYS}, "status": {"$in": ["available", None]}},
        {"_id": 0},
    ).sort("created_at", 1).to_list(500)
    available = []
    for vehicle in vehicles:
        key = vehicle["vehicle_type"]
        if vehicle_key and key != vehicle_key:
            continue
        due_km = max(
            (entry["next_service_due_km"] for entry in vehicle.get("maintenance_logs", [])
             if entry.get("next_service_due_km") is not None),
            default=None,
        )
        if due_km is not None and vehicle.get("odometer_km", 0) >= due_km:
            continue
        partner_id = vehicle.get("partner_id")
        if partner_id:
            partner = await db.users.find_one(
                {"user_id": partner_id, "role": "partner", "partner_status": "approved"},
                {"_id": 0, "partner_profile.vehicle_type": 1},
            )
            partner_vehicle = ((partner or {}).get("partner_profile") or {}).get("vehicle_type")
            if not partner_vehicle or not vehicle_ok(partner_vehicle, key):
                continue
        if vehicle["vehicle_id"] in busy_vehicle_ids:
            continue
        reservation = await db.fleet_reservations.find_one({
            "vehicle_id": vehicle["vehicle_id"],
            "move_date": move_date,
            "time_slot": time_slot,
            "$or": [
                {"status": "confirmed"},
                {"status": "held", "expires_at": {"$gt": now}},
            ],
        }, {"_id": 0, "order_id": 1})
        if not reservation:
            available.append(vehicle)
    return available


async def reserve_fleet_vehicle(body: QuoteRequest, order_id: str, customer_id: str, vehicle_key: str) -> dict:
    move_date, time_slot, departure = fleet_schedule(body)
    candidates = await available_fleet_vehicles(body, vehicle_key)
    for vehicle in candidates:
        expires_at = iso(now_utc() + timedelta(minutes=FLEET_RESERVATION_HOLD_MINUTES))
        reservation = {
            "vehicle_id": vehicle["vehicle_id"],
            "vehicle_type": vehicle["vehicle_type"],
            "linked_partner_id": vehicle.get("partner_id"),
            "order_id": order_id,
            "customer_id": customer_id,
            "move_date": move_date,
            "time_slot": time_slot,
            "departure_at": iso(departure),
            "status": "held",
            "expires_at": expires_at,
            "created_at": iso(now_utc()),
            "updated_at": iso(now_utc()),
        }
        replace = await db.fleet_reservations.update_one(
            {
                "vehicle_id": vehicle["vehicle_id"], "move_date": move_date, "time_slot": time_slot,
                "$or": [
                    {"status": "released"},
                    {"status": "held", "expires_at": {"$lte": iso(now_utc())}},
                ],
            },
            {"$set": reservation},
        )
        if replace.modified_count:
            return reservation
        try:
            await db.fleet_reservations.insert_one(reservation)
            return reservation
        except DuplicateKeyError:
            continue
    raise HTTPException(409, "All suitable fleet vehicles were just booked. Refresh the quote and choose another pickup time.")


async def fleet_reservation(order_id: str) -> Optional[dict]:
    reservation = await db.fleet_reservations.find_one({"order_id": order_id}, {"_id": 0})
    if reservation and reservation.get("status") == "held" and reservation.get("expires_at", "") <= iso(now_utc()):
        return None
    if reservation and reservation.get("status") not in ("held", "confirmed"):
        return None
    return reservation


async def confirm_fleet_reservation(order_id: str) -> bool:
    now = iso(now_utc())
    result = await db.fleet_reservations.update_one(
        {"order_id": order_id, "status": "held", "expires_at": {"$gt": now}},
        {"$set": {"status": "confirmed", "updated_at": now}, "$unset": {"expires_at": ""}},
    )
    if result.modified_count:
        return True
    return await db.fleet_reservations.find_one(
        {"order_id": order_id, "status": "confirmed"}, {"_id": 1}
    ) is not None


async def extend_fleet_reservation(order_id: str, minutes: int) -> bool:
    now = now_utc()
    result = await db.fleet_reservations.update_one(
        {"order_id": order_id, "status": "held", "expires_at": {"$gt": iso(now)}},
        {"$set": {"expires_at": iso(now + timedelta(minutes=minutes)), "updated_at": iso(now)}},
    )
    return result.modified_count == 1


async def release_fleet_reservation(order_id: str, reason: str) -> None:
    await db.fleet_reservations.update_one(
        {"order_id": order_id, "status": {"$in": ["held", "confirmed"]}},
        {"$set": {"status": "released", "release_reason": reason, "updated_at": iso(now_utc())},
         "$unset": {"expires_at": ""}},
    )


@api.post("/geo/distance")
async def distance(body: DistanceBody, response: Response, user=Depends(current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    await limit_places(user)
    return await road_route(body.pickup, body.drop, body.extra_stops, departure_at(body.move_date, body.time_slot))


async def routed_quote(body: QuoteRequest):
    _, _, departure = fleet_schedule(body)
    route = await road_route(f"{body.pickup_address}, {body.pickup_state}, India",
        f"{body.drop_address}, {body.drop_state}, India", body.extra_stops, departure)
    inventory = await available_fleet_vehicles(body)
    available_keys = {vehicle["vehicle_type"] for vehicle in inventory}
    quote = compute_quote(body.model_copy(update={"distance_km": route["distance_km"]}),
                          available_vehicle_keys=available_keys)
    quote["route"] = route
    quote["delivery_estimate"] = delivery_window(departure, route["duration_seconds"], quote["hours"])
    return quote


@api.post("/quote")
async def quote(body: QuoteRequest, user=Depends(current_user)):
    await limit_places(user)
    return await routed_quote(body)


# ----------------------------------------------------------------------------
# Orders
# ----------------------------------------------------------------------------
STATUS_FLOW = ["pending_payment", "paid", "assigned", "picked_up", "in_transit", "delivered"]


async def next_invoice_no() -> str:
    n = now_utc()
    fy_start = n.year if n.month >= 4 else n.year - 1
    fy = f"{fy_start}-{str(fy_start + 1)[-2:]}"
    c = await db.counters.find_one_and_update({"key": f"inv_{fy}"}, {"$inc": {"seq": 1}}, upsert=True,
                                              return_document=True)
    return f"LE/{fy}/{c['seq']:06d}"


def order_out(o: dict) -> dict:
    o.pop("_id", None)
    return o


@api.post("/orders")
async def create_order(body: QuoteRequest, user=Depends(require_role("customer"))):
    agreement = await validate_booking_agreement(body, user)
    q = agreement["quote"]
    n = now_utc()
    order_id = f"LE{n.strftime('%y%m%d')}{uuid.uuid4().hex[:6].upper()}"
    try:
        await reserve_fleet_vehicle(body, order_id, user["user_id"], q["vehicle"]["key"])
    except HTTPException:
        if agreement.get("agreement_id"):
            await db.transfer_agreements.update_one(
                {"agreement_id": agreement["agreement_id"], "status": "reviewed"},
                {"$unset": {"used_at": ""}},
            )
        raise
    order = {
        "order_id": order_id,
        "customer_id": user["user_id"], "customer_name": user.get("name"), "customer_email": user["email"],
        "customer_phone": user.get("phone"), "customer_gstin": (body.customer_gstin or "").strip().upper() or None,
        "pickup_address": body.pickup_address, "drop_address": body.drop_address,
        "pickup_state": body.pickup_state, "drop_state": body.drop_state,
        "pickup_city": (body.pickup_city or "").strip() or None, "drop_city": (body.drop_city or "").strip() or None,
        "pickup_floor": body.pickup_floor, "drop_floor": body.drop_floor, "lift_available": body.lift_available,
        "move_date": body.move_date, "time_slot": body.time_slot, "extra_stops": q["extra_stops"],
        "service_category": body.service_category, "pickup_otp": f"{secrets.randbelow(10000):04d}",
        "rating": None, "quote": q, "delivery_estimate": q.get("delivery_estimate"),
        "fleet_reserved": True,
        "agreement_id": agreement["agreement_id"], "requires_pickup_signatures": True, "requires_delivery_signature": True, "status": "pending_payment", "partner_id": None,
        "partner_name": None, "invoice_no": None, "payment": None, "payment_plan": payment_plan(q["grand_total"]), "payments": [],
        "timeline": [{"status": "pending_payment", "at": iso(n)}],
        "created_at": iso(n), "updated_at": iso(n),
    }
    try:
        await db.orders.insert_one(order)
    except PyMongoError:
        await release_fleet_reservation(order_id, "order_creation_failed")
        raise
    return order_out(order)


@api.get("/orders")
async def list_orders(user=Depends(current_user)):
    role = user.get("role")
    if role == "customer":
        f = {"customer_id": user["user_id"]}
    elif role == "partner":
        f = {"partner_id": user["user_id"]}
    elif role == "admin":
        f = {}
    else:
        raise HTTPException(403, "Choose a role first")
    rows = await db.orders.find(f, {"_id": 0}).sort("created_at", -1).limit(200).to_list(200)
    return [partner_view(r) for r in rows] if role == "partner" else rows


def hide_contact(o: dict) -> dict:
    """Partners see customer contact details only after they accept the job."""
    return {**o, "customer_email": None, "customer_phone": None, "pickup_otp": None}


def partner_view(o: dict) -> dict:
    """The pickup OTP is shared by the customer in person; partners never receive it from the API."""
    return {**o, "pickup_otp": None}


async def get_order_for(order_id: str, user: dict) -> dict:
    o = await db.orders.find_one({"order_id": order_id}, {"_id": 0})
    if not o:
        raise HTTPException(404, "Order not found")
    role = user.get("role")
    if role == "admin" or o["customer_id"] == user["user_id"]:
        return o
    if o.get("partner_id") == user["user_id"]:
        return partner_view(o)
    if role=="partner" and o.get("is_test") and o.get("testing",{}).get("allowed_partner_id")==user["user_id"] and o["status"]=="paid" and not o.get("partner_id") and (o.get("testing",{}).get("allow_vehicle_mismatch") or vehicle_ok((user.get("partner_profile") or {}).get("vehicle_type"),o["quote"]["vehicle"]["key"])):
        return hide_contact(o)
    if role == "partner" and user.get("partner_status") == "approved" and o["status"] == "paid" and not o.get("partner_id") and not o.get("is_test"):
        reservation = await fleet_reservation(order_id)
        if o.get("fleet_reserved") and (
            not reservation or reservation.get("linked_partner_id") not in (None, user["user_id"])
        ):
            raise HTTPException(404, "Order not found")
        if vehicle_ok((user.get("partner_profile") or {}).get("vehicle_type"), o["quote"]["vehicle"]["key"]):
            return hide_contact(o)
    raise HTTPException(404, "Order not found")


@api.get("/orders/{order_id}")
async def get_order(order_id: str, user=Depends(current_user)):
    return await get_order_for(order_id, user)


@api.get("/orders/{order_id}/invoice.pdf")
async def download_invoice(order_id: str, user=Depends(current_user)):
    query = {"order_id": order_id}
    if user.get("role") != "admin":
        query["customer_id"] = user["user_id"]
    order = await db.orders.find_one(query)
    if not order:
        raise HTTPException(404, "Order not found")
    if not order.get("invoice_no") or not order.get("invoice_date"):
        raise HTTPException(409, "Sales invoice is available after payment.")
    signed = await db.pickup_signatures.find_one({"order_id": order_id})
    if signed:
        order["invoice_pickup_signature"] = bytes(signed["invoice_signature"])
        order["invoice_pickup_signed_at"] = signed["captured_at"]
    delivery=await db.delivery_signatures.find_one({"order_id":order_id})
    if delivery:
        order["invoice_delivery_signature"]=bytes(delivery["signature"])
        order["invoice_delivery_signed_at"]=delivery["captured_at"]
        order["invoice_delivery_recipient"]=delivery["recipient_name"]
    data = await asyncio.to_thread(build_invoice_pdf, order, order.get("invoice_supplier") or SUPPLIER)
    filename = re.sub(r"[^A-Za-z0-9_-]", "-", str(order["invoice_no"]))[:80]
    return Response(data, media_type="application/pdf", headers={
        "Content-Disposition": f'attachment; filename="LuggEase-Sales-Invoice-{filename}.pdf"',
        "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


@api.post("/orders/{order_id}/cancel")
async def cancel_order(order_id: str, user=Depends(require_role("customer", "admin"))):
    o = await get_order_for(order_id, user)
    if o["status"] not in ("pending_payment", "paid", "assigned"):
        raise HTTPException(400, "Order can no longer be cancelled")
    paid_amount = 0 if o.get("is_test") else o["payment_plan"]["paid_paise"] / 100 if o.get("payment_plan") else (o["quote"]["grand_total"] if o["status"] != "pending_payment" else 0)
    fee = min(CANCELLATION_FEE, paid_amount) if o["status"] == "assigned" else 0
    refund = r2(max(0,paid_amount - fee))
    refund_note = None
    if o["status"] != "pending_payment" and not o.get("is_test"):
        refund_note = f"Refund of ₹{refund:,.2f} is due to the original payment method. It has not been processed by the app; contact support@innovease-ai.in for processing or status" + (
            f" (₹{fee} cancellation fee as a partner was already assigned)" if fee else "")
    result = await db.orders.update_one({"order_id": order_id, "status": o["status"]}, {
        "$set": {"status": "cancelled", "refund_note": refund_note, "cancellation_fee": fee, "refund_amount": refund,
                 "updated_at": iso(now_utc())},
        "$push": {"timeline": {"status": "cancelled", "at": iso(now_utc())}}})
    if result.modified_count != 1:
        raise HTTPException(409, "Order changed; please refresh")
    await release_fleet_reservation(order_id, "cancelled")
    return await db.orders.find_one({"order_id": order_id}, {"_id": 0})


def vehicle_ok(partner_vehicle: str, order_vehicle: str) -> bool:
    return partner_vehicle in VEHICLE_KEYS and order_vehicle in VEHICLE_KEYS and VEHICLE_KEYS.index(partner_vehicle) >= VEHICLE_KEYS.index(order_vehicle)


def mask(num: Optional[str]) -> Optional[str]:
    return f"XXXX{num[-4:]}" if num else None


def settlement_snapshot(partner: dict) -> dict:
    p = partner.get("partner_profile") or {}
    return {
        "status": "pending", "account_holder": p.get("bank_account_holder"), "account_number_masked": mask(p.get("bank_account_number")),
        "ifsc": p.get("bank_ifsc"), "bank_name": p.get("bank_name"), "upi_id": p.get("upi_id"), "utr": None, "settled_at": None,
    }


async def assign(order_id: str, partner: dict, by: str):
    candidate = await db.orders.find_one({"order_id":order_id}, {"is_test":1,"testing.allowed_partner_id":1,"testing.allow_vehicle_mismatch":1,"quote.vehicle.key":1,"fleet_reserved":1})
    test_job=bool(candidate and candidate.get("is_test"))
    if test_job and (by!="partner" or candidate.get("testing",{}).get("allowed_partner_id")!=partner["user_id"]):
        raise HTTPException(409,"This test job is only available to its invited delivery partner.")
    reservation = await fleet_reservation(order_id)
    if candidate and candidate.get("fleet_reserved") and not reservation:
        raise HTTPException(409, "The fleet reservation expired. Ask the customer to choose another pickup time.")
    if reservation and reservation.get("linked_partner_id") not in (None, partner["user_id"]):
        raise HTTPException(409, "This fleet vehicle is reserved for another delivery partner.")
    scope={"is_test":True,"testing.allowed_partner_id":partner["user_id"]} if test_job else {"is_test":{"$ne":True}}
    if test_job and not vehicle_ok((partner.get("partner_profile") or {}).get("vehicle_type"),candidate.get("quote",{}).get("vehicle",{}).get("key")):
        if not candidate.get("testing",{}).get("allow_vehicle_mismatch"):
            raise HTTPException(400,"Your vehicle is too small for this load")
        scope["testing.allow_vehicle_mismatch"]=True
    n = iso(now_utc())
    res = await db.orders.update_one(
        {"order_id": order_id, "status": "paid", "partner_id": None, **scope},
        {"$set": {"status": "assigned", "partner_id": partner["user_id"], "partner_name": partner.get("name"),
                  "partner_phone": partner.get("phone"),
                  "partner_vehicle": (partner.get("partner_profile") or {}).get("vehicle_number"),
                  "settlement": settlement_snapshot(partner),
                  "assigned_by": by, "updated_at": n},
         "$push": {"timeline": {"status": "assigned", "at": n}}})
    if res.modified_count == 0:
        raise HTTPException(409, "Order is no longer open")
    if reservation:
        await db.fleet_reservations.update_one(
            {"order_id": order_id, "status": {"$in": ["held", "confirmed"]}},
            {"$set": {"status": "confirmed", "assigned_partner_id": partner["user_id"],
                      "updated_at": n}, "$unset": {"expires_at": ""}},
        )
    return await db.orders.find_one({"order_id": order_id}, {"_id": 0})


@api.post("/orders/{order_id}/accept")
async def accept_order(order_id: str, user=Depends(require_role("partner"))):
    o = await db.orders.find_one({"order_id": order_id}, {"_id": 0})
    if not o:
        raise HTTPException(404, "Order not found")
    if o.get("is_test"):
        if o.get("testing",{}).get("allowed_partner_id")!=user["user_id"]:
            raise HTTPException(409,"This test job is only available to its invited delivery partner.")
    elif user.get("partner_status") != "approved":
        raise HTTPException(403, "Your partner account is not approved yet")
    if not (o.get("is_test") and o.get("testing",{}).get("allow_vehicle_mismatch")) and not vehicle_ok((user.get("partner_profile") or {}).get("vehicle_type"), o["quote"]["vehicle"]["key"]):
        raise HTTPException(400, "Your vehicle is too small for this load")
    return partner_view(await assign(order_id, user, "partner"))


class StatusBody(BaseModel):
    status: Literal["picked_up", "in_transit", "delivered"]
    otp: Optional[str] = None


@api.post("/orders/{order_id}/status")
async def update_status(order_id: str, body: StatusBody, user=Depends(require_role("partner"))):
    o = await db.orders.find_one({"order_id": order_id, "partner_id": user["user_id"]}, {"_id": 0})
    if not o:
        raise HTTPException(404, "Order not found")
    if o["status"] not in STATUS_FLOW or STATUS_FLOW.index(body.status) != STATUS_FLOW.index(o["status"]) + 1:
        raise HTTPException(400, "This status change is unavailable. Refresh the order and follow the next delivery step.")
    if body.status == "in_transit" and o.get("payment_plan") and o["payment_plan"]["paid_paise"] < o["payment_plan"]["total_paise"]:
        raise HTTPException(409,"The remaining 50% pickup balance must be paid after loading and before departure.")
    if body.status == "picked_up" and o.get("requires_pickup_signatures") and not o.get("pickup_signatures_completed_at"):
        raise HTTPException(409, "Capture customer signatures on the invoice and transfer agreement after loading, before leaving pickup.")
    if body.status == "picked_up" and o.get("pickup_otp") and body.otp != o["pickup_otp"]:
        raise HTTPException(400, "Incorrect pickup OTP. Ask the customer for the 4-digit code.")
    if body.status == "delivered" and o.get("requires_delivery_signature",o.get("requires_pickup_signatures",False)) and not o.get("delivery_signature_completed_at"):
        raise HTTPException(409,"Capture the customer invoice signature after unloading at the destination before completing delivery.")
    n = iso(now_utc())
    upd = {"status": body.status, "updated_at": n}
    if body.status == "delivered":
        upd["delivered_at"] = n
    result = await db.orders.update_one({"order_id": order_id, "partner_id": user["user_id"], "status": o["status"]}, {"$set": upd, "$push": {"timeline": {"status": body.status, "at": n}}})
    if result.modified_count != 1:
        raise HTTPException(409, "Order changed; please refresh")
    if body.status == "delivered":
        await release_fleet_reservation(order_id, "delivered")
    return partner_view(await db.orders.find_one({"order_id": order_id}, {"_id": 0}))


class RateBody(BaseModel):
    stars: int = Field(ge=1, le=5)
    comment: Optional[str] = Field(default=None, max_length=300)


@api.post("/orders/{order_id}/rate")
async def rate_order(order_id: str, body: RateBody, user=Depends(require_role("customer"))):
    o = await db.orders.find_one({"order_id": order_id, "customer_id": user["user_id"]}, {"_id": 0})
    if not o:
        raise HTTPException(404, "Order not found")
    if o["status"] != "delivered" or not o.get("partner_id"):
        raise HTTPException(400, "You can rate only after delivery")
    if o.get("rating"):
        raise HTTPException(409, "Your feedback has already been submitted.")
    rating = {"stars": body.stars, "comment": (body.comment or "").strip() or None, "at": iso(now_utc())}
    result=await db.orders.update_one({"order_id": order_id,"customer_id":user["user_id"],"status":"delivered","rating":None}, {"$set": {"rating": rating}})
    if result.modified_count!=1: raise HTTPException(409,"Feedback has already been submitted or the order has changed. Refresh to check its status.")
    if not o.get("is_test"):
        await db.users.update_one({"user_id": o["partner_id"]}, {"$inc": {"rating_sum": body.stars, "rating_count": 1}})
    return await db.orders.find_one({"order_id": order_id}, {"_id": 0})


# ----------------------------------------------------------------------------
# Partners
# ----------------------------------------------------------------------------
class PartnerProfile(BaseModel):
    full_name: str = Field(min_length=2)
    phone: str = Field(pattern=r"^(\+91)?[6-9]\d{9}$")
    city: str = Field(min_length=2)
    vehicle_type: Literal["two_wheeler", "three_wheeler", "mini_truck", "pickup_8ft", "truck_14ft"]
    vehicle_number: str = Field(min_length=4)
    license_number: str = Field(min_length=5)
    id_proof: str = Field(min_length=4, description="PAN or Aadhaar (last 4)")
    upi_id: Optional[str] = None
    gstin: Optional[str] = None
    bank_account_holder: Optional[str] = Field(default=None, max_length=80)
    bank_account_number: Optional[str] = Field(default=None, pattern=r"^\d{9,18}$")
    bank_ifsc: Optional[str] = Field(default=None, pattern=r"^[A-Z]{4}0[A-Z0-9]{6}$")
    bank_name: Optional[str] = Field(default=None, max_length=80)


@api.post("/partner/profile")
async def save_partner_profile(body: PartnerProfile, user=Depends(require_role("partner"))):
    profile = body.model_dump()
    profile["vehicle_number"] = profile["vehicle_number"].upper()
    bank = [profile.get(k) for k in ("bank_account_holder", "bank_account_number", "bank_ifsc")]
    if any(bank) and not all(bank):
        raise HTTPException(422, "Enter account holder, account number and IFSC together")
    profile["submitted_at"] = iso(now_utc())
    await db.users.update_one({"user_id": user["user_id"]}, {"$set": {
        "partner_profile": profile, "partner_status": "pending", "phone": body.phone, "name": body.full_name}})
    return public_user(await db.users.find_one({"user_id": user["user_id"]}, {"_id": 0}))


@api.get("/partner/jobs")
async def open_jobs(scope:Literal["live","test"]="live", user=Depends(require_role("partner"))):
    if scope=="live" and user.get("partner_status")!="approved":return []
    vt=(user.get("partner_profile") or {}).get("vehicle_type")
    if vt not in VEHICLE_KEYS:return []
    query={"status":"paid","partner_id":None,"quote.vehicle.key":{"$in":VEHICLE_KEYS[:VEHICLE_KEYS.index(vt)+1]}}
    if scope=="test":
        capacity=query.pop("quote.vehicle.key")
        query.update({"is_test":True,"testing.allowed_partner_id":user["user_id"],"$or":[{"quote.vehicle.key":capacity},{"testing.allow_vehicle_mismatch":True}]})
    else:query["is_test"]={"$ne":True}
    jobs=await db.orders.find(query,{"_id":0}).sort("created_at",-1).to_list(100)
    if scope == "live":
        visible = []
        for job in jobs:
            reservation = await fleet_reservation(job["order_id"])
            if job.get("fleet_reserved") and (
                not reservation or reservation.get("linked_partner_id") not in (None, user["user_id"])
            ):
                continue
            visible.append(job)
        jobs = visible
    return [hide_contact(job) for job in jobs]


@api.get("/partner/earnings")
async def earnings(user=Depends(require_role("partner"))):
    orders = await db.orders.find({"partner_id": user["user_id"],"is_test":{"$ne":True}}, {"_id": 0}).to_list(1000)
    delivered = [o for o in orders if o["status"] == "delivered"]
    active = [o for o in orders if o["status"] in ("assigned", "picked_up", "in_transit")]
    return {
        "delivered_count": len(delivered), "active_count": len(active),
        "gross_fare": r2(sum(o["quote"]["taxable_value"] for o in delivered)),
        "commission": r2(sum(o["quote"]["platform_commission"] for o in delivered)),
        "net_earnings": r2(sum(o["quote"]["partner_payout"] for o in delivered)),
        "tips": r2(sum(o["quote"].get("tip", 0) for o in delivered)),
        "pending_payout": r2(sum(o["quote"]["partner_payout"] for o in active)),
        "settled": r2(sum(o["quote"]["partner_payout"] for o in delivered if (o.get("settlement") or {}).get("status") == "settled")),
        "awaiting_settlement": r2(sum(o["quote"]["partner_payout"] for o in delivered if (o.get("settlement") or {}).get("status") != "settled")),
    }


# ----------------------------------------------------------------------------
# Admin
# ----------------------------------------------------------------------------
@api.get("/admin/partners")
async def admin_partners(status: Optional[str] = None, user=Depends(require_role("admin"))):
    f = {"role": "partner", "partner_status": status} if status else {"role": "partner", "partner_status": {"$ne": "incomplete"}}
    rows = await db.users.find(f, {"_id": 0, "password_hash": 0}).limit(500).to_list(500)
    return [public_user(r) for r in rows]


class DecisionBody(BaseModel):
    decision: Literal["approved", "rejected"]


@api.post("/admin/partners/{user_id}/decision")
async def partner_decision(user_id: str, body: DecisionBody, user=Depends(require_role("admin"))):
    res = await db.users.update_one({"user_id": user_id, "role": "partner", "partner_profile": {"$ne": None}},
                                    {"$set": {"partner_status": body.decision}})
    if res.matched_count == 0:
        raise HTTPException(404, "Partner not found")
    return {"ok": True}


class FleetVehicleBody(BaseModel):
    registration_number: str = Field(min_length=4, max_length=15)
    vehicle_type: Literal["two_wheeler", "three_wheeler", "mini_truck", "pickup_8ft", "truck_14ft"]
    make: str = Field(min_length=2, max_length=60)
    model: str = Field(min_length=1, max_length=60)
    year: int = Field(ge=1980, le=2100)
    odometer_km: int = Field(ge=0, le=10_000_000)
    partner_id: Optional[str] = None

    @field_validator("registration_number", mode="before")
    @classmethod
    def normalize_registration(cls, value):
        return re.sub(r"\s+", "", value).upper() if isinstance(value, str) else value

    @field_validator("make", "model", mode="before")
    @classmethod
    def normalize_vehicle_text(cls, value):
        return value.strip() if isinstance(value, str) else value


class FleetVehicleStatusBody(BaseModel):
    status: Literal["available", "maintenance", "inactive"]


class MaintenanceBody(BaseModel):
    service_type: str = Field(min_length=2, max_length=80)
    service_date: date
    odometer_km: int = Field(ge=0, le=10_000_000)
    cost_paise: int = Field(ge=0, le=1_000_000_000)
    next_service_due_km: Optional[int] = Field(default=None, ge=0, le=10_000_000)
    notes: Optional[str] = Field(default=None, max_length=500)

    @field_validator("service_type", "notes", mode="before")
    @classmethod
    def normalize_maintenance_text(cls, value):
        return value.strip() if isinstance(value, str) else value

    @model_validator(mode="after")
    def next_service_after_current_odometer(self):
        if self.next_service_due_km is not None and self.next_service_due_km < self.odometer_km:
            raise ValueError("Next service mileage cannot be lower than the current odometer")
        return self


@api.get("/admin/fleet")
async def admin_fleet(user=Depends(require_role("admin"))):
    vehicles = await db.fleet_vehicles.find({}, {"_id": 0}).sort("created_at", -1).to_list(500)
    orders = await db.orders.find(
        {"status": "delivered", "is_test": {"$ne": True}, "settlement.status": {"$ne": "settled"}},
        {"_id": 0, "order_id": 1, "partner_id": 1, "partner_name": 1, "quote.partner_payout": 1,
         "delivered_at": 1, "updated_at": 1},
    ).sort("delivered_at", -1).limit(500).to_list(500)
    related_partner_ids = {
        row["partner_id"] for row in [*orders, *vehicles] if row.get("partner_id")
    }
    partners = await db.users.find(
        {"role": "partner", "$or": [
            {"partner_status": "approved"},
            {"user_id": {"$in": list(related_partner_ids)}},
        ]},
        {"_id": 0, "user_id": 1, "name": 1, "partner_status": 1, "partner_profile": 1},
    ).limit(500).to_list(500)
    partner_rows = []
    for partner in partners:
        profile = partner.get("partner_profile") or {}
        partner_rows.append({
            "user_id": partner["user_id"], "name": profile.get("full_name") or partner.get("name") or "",
            "partner_status": partner.get("partner_status"),
            "vehicle_type": profile.get("vehicle_type"), "vehicle_number": profile.get("vehicle_number"),
            "city": profile.get("city"), "bank_account_holder": profile.get("bank_account_holder"),
            "bank_account_number_masked": mask(profile.get("bank_account_number")),
            "bank_ifsc": profile.get("bank_ifsc"), "bank_name": profile.get("bank_name"),
            "upi_id": profile.get("upi_id"),
        })
    return {"vehicles": vehicles, "partners": partner_rows, "settlements": orders}


@api.post("/admin/vehicles", status_code=201)
async def admin_add_vehicle(body: FleetVehicleBody, user=Depends(require_role("admin"))):
    partner_id = body.partner_id
    if partner_id:
        partner = await db.users.find_one(
            {"user_id": partner_id, "role": "partner", "partner_status": "approved"}, {"_id": 1})
        if not partner:
            raise HTTPException(400, "Select an approved delivery partner")
    vehicle = {
        "vehicle_id": f"vehicle_{uuid.uuid4().hex[:12]}",
        **body.model_dump(exclude={"partner_id"}),
        "partner_id": partner_id,
        "status": "available",
        "maintenance_logs": [],
        "created_at": iso(now_utc()),
        "updated_at": iso(now_utc()),
    }
    try:
        await db.fleet_vehicles.insert_one(vehicle)
    except DuplicateKeyError:
        raise HTTPException(409, "A vehicle with this registration number already exists")
    vehicle.pop("_id", None)
    return vehicle


@api.patch("/admin/vehicles/{vehicle_id}")
async def admin_update_vehicle_status(vehicle_id: str, body: FleetVehicleStatusBody,
                                      user=Depends(require_role("admin"))):
    vehicle = await db.fleet_vehicles.find_one({"vehicle_id": vehicle_id}, {"_id": 0, "status": 1})
    if not vehicle:
        raise HTTPException(404, "Vehicle not found")
    if body.status != "available":
        active = await db.fleet_reservations.find_one({
            "vehicle_id": vehicle_id,
            "$or": [
                {"status": "confirmed"},
                {"status": "held", "expires_at": {"$gt": iso(now_utc())}},
            ],
        }, {"_id": 0, "order_id": 1})
        if active:
            raise HTTPException(409, "This vehicle has an active booking reservation and cannot be taken out of service.")
    result = await db.fleet_vehicles.update_one(
        {"vehicle_id": vehicle_id},
        {"$set": {"status": body.status, "updated_at": iso(now_utc())}},
    )
    if result.modified_count != 1 and vehicle.get("status", "available") != body.status:
        raise HTTPException(409, "Vehicle status changed; refresh the fleet and try again.")
    return {"vehicle_id": vehicle_id, "status": body.status}


@api.post("/admin/vehicles/{vehicle_id}/maintenance", status_code=201)
async def admin_add_maintenance(vehicle_id: str, body: MaintenanceBody, user=Depends(require_role("admin"))):
    vehicle = await db.fleet_vehicles.find_one({"vehicle_id": vehicle_id}, {"_id": 0, "odometer_km": 1})
    if not vehicle:
        raise HTTPException(404, "Vehicle not found")
    if body.odometer_km < vehicle.get("odometer_km", 0):
        raise HTTPException(400, "Service odometer cannot be lower than the vehicle's current reading")
    record = {
        "maintenance_id": f"maintenance_{uuid.uuid4().hex[:12]}",
        **body.model_dump(),
        "service_date": body.service_date.isoformat(),
        "notes": body.notes or None,
        "created_at": iso(now_utc()),
    }
    result = await db.fleet_vehicles.update_one(
        {"vehicle_id": vehicle_id, "odometer_km": {"$lte": body.odometer_km}},
        {"$set": {"odometer_km": body.odometer_km, "updated_at": iso(now_utc())},
         "$push": {"maintenance_logs": record}},
    )
    if result.modified_count != 1:
        raise HTTPException(409, "Vehicle odometer changed; refresh and try again")
    return record


class AssignBody(BaseModel):
    partner_id: str


@api.post("/admin/orders/{order_id}/assign")
async def admin_assign(order_id: str, body: AssignBody, user=Depends(require_role("admin"))):
    p = await db.users.find_one({"user_id": body.partner_id, "role": "partner", "partner_status": "approved"}, {"_id": 0})
    if not p:
        raise HTTPException(404, "Approved partner not found")
    o = await db.orders.find_one({"order_id": order_id}, {"_id": 0})
    if not o:
        raise HTTPException(404, "Order not found")
    if not vehicle_ok(p["partner_profile"]["vehicle_type"], o["quote"]["vehicle"]["key"]):
        raise HTTPException(400, "Partner vehicle is too small for this load")
    return await assign(order_id, p, "admin")


class SettleBody(BaseModel):
    utr: str = Field(min_length=6, max_length=30, description="Bank transfer reference (UTR / NEFT / IMPS)")

    @field_validator("utr", mode="before")
    @classmethod
    def normalize_utr(cls, value):
        return value.strip().upper() if isinstance(value, str) else value


@api.post("/admin/orders/{order_id}/settle")
async def settle_order(order_id: str, body: SettleBody, user=Depends(require_role("admin"))):
    o = await db.orders.find_one({"order_id": order_id}, {"_id": 0})
    if not o:
        raise HTTPException(404, "Order not found")
    if o.get("is_test"):
        raise HTTPException(409,"This is a test order. Real payments and partner payouts are disabled for it.")
    if o["status"] != "delivered":
        raise HTTPException(400, "Settle only after delivery")
    if (o.get("settlement") or {}).get("status") == "settled":
        raise HTTPException(409, "This partner payment has already been settled.")
    p = await db.users.find_one({"user_id": o["partner_id"]}, {"_id": 0})
    snap = {**settlement_snapshot(p), **{k: v for k, v in (o.get("settlement") or {}).items() if v}}
    if not snap.get("account_number_masked") and not snap.get("upi_id"):
        raise HTTPException(400, "Partner has no bank account or UPI ID on file")
    snap.update({"status": "settled", "utr": body.utr.strip().upper(), "settled_at": iso(now_utc()),
                 "amount": o["quote"]["partner_payout"]})
    result = await db.orders.update_one(
        {"order_id": order_id, "status": "delivered", "settlement.status": {"$ne": "settled"}},
        {"$set": {"settlement": snap}})
    if result.modified_count != 1:
        raise HTTPException(409, "Already settled or order changed; please refresh")
    return await db.orders.find_one({"order_id": order_id}, {"_id": 0})


@api.get("/health")
async def api_health():
    await db.command("ping")
    return {"status": "ok", "env": APP_ENV}


@api.get("/system/info")
async def system_info():
    return {"env": APP_ENV, "version": APP_VERSION, "database": os.environ["DB_NAME"],
            "payments": "razorpay-" + ("live" if os.environ.get("RAZORPAY_KEY_ID", "").startswith("rzp_live") else "test"),
            "server_time": iso(now_utc())}


@api.post("/admin/seed-test-users")
async def seed_test_users(user=Depends(require_role("admin"))):
    if not ALLOW_LEGACY_AUTH:
        raise HTTPException(410, "Demo accounts are unavailable. Sign in with a registered account.")
    if APP_ENV == "production":
        raise HTTPException(403, "Test users cannot be seeded in production")
    import seed_demo
    await asyncio.to_thread(seed_demo.seed)
    return {"ok": True, "users": seed_demo.TEST_USERS_SUMMARY}


@api.get("/admin/stats")
async def admin_stats(user=Depends(require_role("admin"))):
    orders = await db.orders.find({"status": {"$nin": ["pending_payment", "cancelled"]},"is_test":{"$ne":True}}, {"_id": 0, "quote": 1, "status": 1}).to_list(5000)
    return {
        "paid_orders": len(orders),
        "open_orders": sum(1 for o in orders if o["status"] == "paid"),
        "gmv": r2(sum(o["quote"]["grand_total"] for o in orders)),
        "commission_earned": r2(sum(o["quote"]["platform_commission"] for o in orders)),
        "gst_collected": r2(sum(o["quote"]["gst"]["total"] for o in orders)),
        "pending_partners": await db.users.count_documents({"role": "partner", "partner_status": "pending"}),
    }


# ----------------------------------------------------------------------------
# Payments (Razorpay)
# ----------------------------------------------------------------------------
def payment_configuration():
    key=os.environ.get("RAZORPAY_KEY_ID", "")
    mode="test" if key.startswith("rzp_test_") else "live" if key.startswith("rzp_live_") else "unconfigured"
    ready=bool(os.environ.get("RAZORPAY_KEY_SECRET")) and mode!="unconfigured" and not (APP_ENV=="production" and mode=="test")
    return {"enabled":ready,"mode":mode,"booking_percent":50,"pickup_percent":50}


def rzp_client() -> razorpay.Client:
    key_id, secret = os.environ.get("RAZORPAY_KEY_ID"), os.environ.get("RAZORPAY_KEY_SECRET")
    if not key_id or not secret or not payment_configuration()["enabled"]:
        raise HTTPException(503, "Online payments are temporarily unavailable. Please try again later or contact support.")
    return razorpay.Client(auth=(key_id, secret))


def public_base() -> str:
    configured = os.environ.get("PUBLIC_API_BASE_URL")
    if configured is None or not configured.strip():
        if APP_ENV == "production":
            configured = DEFAULT_PRODUCTION_PUBLIC_API_BASE_URL
        else:
            logger.error("PUBLIC_API_BASE_URL is not configured")
            raise HTTPException(503, "Online checkout is temporarily unavailable. Please try again later.")
    configured = configured.strip()
    try:
        parsed = urlsplit(configured)
        parsed.port
    except ValueError:
        parsed = None
    if (
        parsed is None
        or parsed.scheme not in ("http", "https")
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
        or any(character.isspace() for character in configured)
        or (APP_ENV == "production" and parsed.scheme != "https")
    ):
        logger.error("Invalid PUBLIC_API_BASE_URL configuration")
        raise HTTPException(503, "Online checkout is temporarily unavailable. Please try again later.")
    return f"{parsed.scheme}://{parsed.netloc}"


class PayBody(BaseModel):
    order_id: str
    stage: Optional[Literal["advance", "balance"]] = None


@api.post("/payments/create")
async def create_payment(body: PayBody, user=Depends(require_role("customer"))):
    await limit_places(user)
    o = await db.orders.find_one({"order_id": body.order_id, "customer_id": user["user_id"]}, {"_id": 0})
    if not o:
        raise HTTPException(404, "Order not found")
    if o.get("is_test"):
        raise HTTPException(409,"This is a test order. Real payments and partner payouts are disabled for it.")
    if o.get("payment_plan"):
        reservation = await fleet_reservation(o["order_id"])
        if o.get("fleet_reserved") and not reservation:
            raise HTTPException(409, "The fleet reservation expired. Cancel and create a new booking before paying.")
        if reservation and reservation.get("status") == "held" and not await extend_fleet_reservation(o["order_id"], 30):
            raise HTTPException(409, "The fleet reservation expired. Cancel and create a new booking before paying.")
        return await create_instalment(sys.modules[__name__],o,user,body.stage)
    if o["status"] != "pending_payment":
        raise HTTPException(400, "Order is already paid or closed")
    rz = rzp_client()
    amount = int(round(o["quote"]["grand_total"] * 100))
    try:
        rorder = await asyncio.to_thread(rz.order.create, {
            "amount": amount, "currency": "INR", "receipt": o["order_id"],
            "notes": {"order_id": o["order_id"]}, "payment_capture": 1})
    except Exception as exc:
        logger.error("razorpay order create failed: %s", exc)
        raise HTTPException(502, "Could not start payment. Please try again.")
    await db.orders.update_one({"order_id": o["order_id"]}, {"$set": {"razorpay_order_id": rorder["id"], "amount_paise": amount}})
    return {"key_id": os.environ["RAZORPAY_KEY_ID"], "razorpay_order_id": rorder["id"], "amount": amount,
            "currency": "INR", "order_id": o["order_id"], "name": user.get("name"), "email": user["email"],
            "contact": f"+91{user['phone'][-10:]}" if user.get("phone") else "",
            "checkout_url": f"{public_base()}/api/payments/page/{rorder['id']}"}


async def mark_paid(rzp_order_id: str, payment_id: str, signature: str, customer_id: Optional[str] = None) -> dict:
    session = await db.payment_sessions.find_one({"razorpay_order_id":rzp_order_id},{"_id":0})
    if session:
        return await confirm_instalment(sys.modules[__name__],session,payment_id,signature,customer_id)
    o = await db.orders.find_one({"razorpay_order_id": rzp_order_id}, {"_id": 0})
    if not o or (customer_id and o["customer_id"] != customer_id):
        raise HTTPException(404, "The payment could not be found. Refresh the order or contact support.")
    if o.get("payment_plan"):
        raise HTTPException(409,"The instalment payment session was not found. Refresh the order.")
    if o["status"] != "pending_payment":
        return o
    secret = os.environ["RAZORPAY_KEY_SECRET"]
    expected = hmac.new(secret.encode(), f"{rzp_order_id}|{payment_id}".encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature):
        raise HTTPException(400, "The payment could not be verified. Refresh payment status before trying to pay again. Contact support if money was deducted.")
    pay = await asyncio.to_thread(rzp_client().payment.fetch, payment_id)
    if pay.get("order_id") != rzp_order_id or pay.get("amount") != o["amount_paise"] or pay.get("currency") != "INR" or pay.get("status") not in ("captured", "authorized"):
        raise HTTPException(400, "Payment not completed")
    if pay.get("status") == "authorized":
        await asyncio.to_thread(rzp_client().payment.capture, payment_id, o["amount_paise"], {"currency": "INR"})
    n = iso(now_utc())
    inv = await next_invoice_no()
    await db.orders.update_one({"order_id": o["order_id"], "status": "pending_payment"}, {
        "$set": {"status": "paid", "invoice_no": inv, "invoice_date": n, "invoice_supplier": copy.deepcopy(SUPPLIER), "updated_at": n,
                 "payment": {"provider": "razorpay", "payment_id": payment_id, "method": pay.get("method"), "paid_at": n}},
        "$push": {"timeline": {"status": "paid", "at": n}}})
    return await db.orders.find_one({"order_id": o["order_id"]}, {"_id": 0})


@api.post("/payments/reconcile")
async def reconcile_payment(body: PayBody, user=Depends(require_role("customer"))):
    await limit_places(user)
    order=await db.orders.find_one({"order_id":body.order_id,"customer_id":user["user_id"]},{"_id":0})
    if not order: raise HTTPException(404,"Order not found")
    if order.get("is_test"): raise HTTPException(409,"This is a test order. Real payments are disabled for it.")
    if not order.get("payment_plan"): raise HTTPException(409,"Contact support to reconcile a legacy payment.")
    return await reconcile_instalments(sys.modules[__name__],order)


class VerifyBody(BaseModel):
    razorpay_order_id: str
    razorpay_payment_id: str
    razorpay_signature: str


@api.post("/payments/verify")
async def verify_payment(body: VerifyBody, user=Depends(require_role("customer"))):
    await limit_places(user)
    return await mark_paid(body.razorpay_order_id, body.razorpay_payment_id, body.razorpay_signature, user["user_id"])


@api.get("/payments/page/{rzp_order_id}", response_class=HTMLResponse)
async def checkout_page(rzp_order_id: str):
    session=await db.payment_sessions.find_one({"razorpay_order_id":rzp_order_id},{"_id":0})
    o=await db.orders.find_one({"order_id":session["order_id"]} if session else {"razorpay_order_id":rzp_order_id},{"_id":0})
    if o and session:
        o["amount_paise"]=session["amount_paise"]
    if not o:
        raise HTTPException(404, "The payment could not be found. Refresh the order or contact support.")
    key_id = os.environ.get("RAZORPAY_KEY_ID", "")
    cb = f"{public_base()}/api/payments/callback"
    return f"""<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1">
<style>body{{font-family:sans-serif;display:flex;align-items:center;justify-content:center;height:100vh;margin:0;background:#FAFAFA;color:#1A1A1A}}</style></head>
<body><p>Opening secure Razorpay checkout...</p>
<script src="https://checkout.razorpay.com/v1/checkout.js"></script>
<script>
var rzp = new Razorpay({{key:{json.dumps(key_id)},amount:{o['amount_paise']},currency:"INR",name:"LuggEase",
description:{json.dumps(f"Order {o['order_id']}")},order_id:{json.dumps(rzp_order_id)},callback_url:{json.dumps(cb)},redirect:true,
prefill:{json.dumps({"name": o.get("customer_name") or "", "email": o["customer_email"], "contact": f"+91{o['customer_phone'][-10:]}" if o.get("customer_phone") else ""})},theme:{{color:"#CC5500"}},
modal:{{ondismiss:function(){{window.ReactNativeWebView&&window.ReactNativeWebView.postMessage("dismissed")}}}}}});
rzp.open();
</script></body></html>"""


@api.post("/payments/callback", response_class=HTMLResponse)
async def payment_callback(request: Request):
    form = await request.form()
    ok = False
    try:
        await mark_paid(str(form.get("razorpay_order_id", "")), str(form.get("razorpay_payment_id", "")),
                        str(form.get("razorpay_signature", "")))
        ok = True
    except Exception as exc:
        logger.warning("payment callback failed: %s", exc)
    msg = "success" if ok else "failed"
    text = "Payment successful. Returning to LuggEase..." if ok else "Payment could not be verified."
    return f"""<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"></head>
<body style="font-family:sans-serif;display:flex;align-items:center;justify-content:center;height:100vh">
<h3>{text}</h3><script>window.ReactNativeWebView&&window.ReactNativeWebView.postMessage("{msg}")</script></body></html>"""


from logistics_workflow import install_workflow
install_workflow(sys.modules[__name__])
from admin_reports import install_admin_routes
install_admin_routes(sys.modules[__name__])
app.include_router(api)

@app.middleware("http")
async def private_api_responses(request,call_next):
    response=await call_next(request)
    if request.url.path.startswith('/api/'):
        response.headers.setdefault('Cache-Control','private, no-store')
        response.headers.setdefault('X-Content-Type-Options','nosniff')
    return response

app.add_middleware(CORSMiddleware, allow_credentials=False,
                   allow_origins=[origin.strip() for origin in os.environ.get("CORS_ORIGINS", "http://localhost:5173").split(",") if origin.strip()],
                   allow_methods=["GET", "POST"], allow_headers=["Authorization", "Content-Type"])


async def seed_admin():
    # Explicit development bootstrap only; never reset credentials or promote an existing user.
    if APP_ENV == "production" or not ALLOW_LEGACY_AUTH or not ADMIN_EMAIL or not ADMIN_PASSWORD:
        return
    if not await db.users.find_one({"email": ADMIN_EMAIL}):
        await db.users.insert_one({
            "user_id": f"user_{uuid.uuid4().hex[:12]}", "email": ADMIN_EMAIL, "name": "LuggEase Admin",
            "password_hash": bcrypt.hashpw(ADMIN_PASSWORD.encode(), bcrypt.gensalt(12)).decode(),
            "providers": ["password"], "role": "admin", "created_at": iso(now_utc())})
