"""Focused, deterministic coverage for defensive paths and isolated helpers."""
import base64
import hashlib
import hmac
import io
import os
import runpy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import mongomock
import pytest
from fastapi import HTTPException
from fastapi.responses import Response
from PIL import Image, ImageDraw
from pymongo.errors import DuplicateKeyError
from starlette.requests import Request

import firebase_identity
import google_places
import logistics
import server
from shipment_documents import agreement_pdf, document_pdf, traffic_pdf
from instalments import confirm_instalment, create_instalment, due_stage, reconcile_instalments
from test_api_integration import app, enroll, headers, quote_body  # noqa: F401


def _http_response(status=200, payload=None, error=None):
    class Response:
        status_code = status

        def json(self):
            if error:
                raise error
            return payload or {}

    return Response()


class _AsyncClient:
    response = None
    error = None
    calls = []

    def __init__(self, **kwargs):
        self.calls.append(kwargs)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False

    async def request(self, *args, **kwargs):
        if self.error:
            raise self.error
        self.calls.append((args, kwargs))
        return self.response

    async def post(self, *args, **kwargs):
        if self.error:
            raise self.error
        self.calls.append((args, kwargs))
        return self.response


@pytest.mark.asyncio
async def test_places_request_modes_errors_and_details_fallback(monkeypatch):
    monkeypatch.setenv("GOOGLE_MAPS_API_KEY", "synthetic-key")
    _AsyncClient.calls = []
    _AsyncClient.error = None
    monkeypatch.setattr(google_places.httpx, "AsyncClient", _AsyncClient)
    _AsyncClient.response = _http_response(payload={"predictions": []})
    assert await google_places.places_request("places/id", params={"sessionToken": "token"}) == {"predictions": []}
    assert _AsyncClient.calls[-1][0] == ("GET", "https://places.googleapis.com/v1/places/id")
    assert await google_places.places_request("places:autocomplete", body={}, fields="id") == {"predictions": []}
    assert _AsyncClient.calls[-1][0] == ("POST", "https://places.googleapis.com/v1/places:autocomplete")
    assert _AsyncClient.calls[-1][1]["headers"]["X-Goog-FieldMask"] == "id"

    _AsyncClient.response = _http_response(status=429)
    with pytest.raises(HTTPException) as error:
        await google_places.places_request("places/id")
    assert error.value.status_code == 503
    _AsyncClient.response = _http_response(error=ValueError("invalid json"))
    with pytest.raises(HTTPException) as error:
        await google_places.places_request("places/id")
    assert "timed out" in error.value.detail

    async def missing_address(*args, **kwargs):
        return {"addressComponents": [{"types": ["country"], "shortText": "IN"}]}

    monkeypatch.setattr(google_places, "places_request", missing_address)
    with pytest.raises(HTTPException) as error:
        await google_places.details("place/id", "token")
    assert error.value.status_code == 422


@pytest.mark.asyncio
async def test_places_transport_error_and_autocomplete_fallback_titles(monkeypatch):
    monkeypatch.setenv("GOOGLE_MAPS_API_KEY", "synthetic-key")
    _AsyncClient.error = httpx.ConnectError("offline")
    monkeypatch.setattr(google_places.httpx, "AsyncClient", _AsyncClient)
    with pytest.raises(HTTPException) as error:
        await google_places.places_request("places/id")
    assert error.value.status_code == 503
    _AsyncClient.error = None
    _AsyncClient.response = _http_response(payload={"suggestions": [
        {"placePrediction": {"placeId": "p1", "text": {"text": "Fallback title"}}},
        {"placePrediction": {"text": {"text": "No ID"}}},
    ]})
    result = await google_places.autocomplete("  Chennai  ", "session")
    assert result == {"suggestions": [{"place_id": "p1", "title": "Fallback title", "subtitle": ""}]}
    assert _AsyncClient.calls[-1][1]["json"]["input"] == "Chennai"


@pytest.mark.asyncio
async def test_road_route_safety_responses_and_success(monkeypatch):
    departure = datetime(2026, 12, 20, 10, tzinfo=logistics.IST)
    monkeypatch.delenv("GOOGLE_MAPS_API_KEY", raising=False)
    with pytest.raises(HTTPException) as error:
        await logistics.road_route("A", "B", [], departure)
    assert error.value.status_code == 503
    monkeypatch.setenv("GOOGLE_MAPS_API_KEY", "synthetic-key")
    _AsyncClient.calls = []
    _AsyncClient.error = None
    monkeypatch.setattr(logistics.httpx, "AsyncClient", _AsyncClient)

    _AsyncClient.response = _http_response(status=403)
    with pytest.raises(HTTPException) as error:
        await logistics.road_route({"address": "A"}, "B", ["C"], departure)
    assert error.value.status_code == 503
    _AsyncClient.response = _http_response(payload={"routes": []})
    with pytest.raises(HTTPException) as error:
        await logistics.road_route("A", "B", [], departure)
    assert error.value.status_code == 422
    _AsyncClient.response = _http_response(payload={"routes": [{"duration": "30s", "distanceMeters": 0}]})
    with pytest.raises(HTTPException) as error:
        await logistics.road_route("A", "B", [], departure)
    assert error.value.status_code == 422
    _AsyncClient.response = _http_response(payload={"routes": [{
        "duration": "1.9s", "distanceMeters": 5, "staticDuration": "1s"}]})
    route = await logistics.road_route({"address": "A"}, "B", ["C"], departure)
    assert route["distance_km"] == 0.1 and route["duration_seconds"] == 1
    payload = _AsyncClient.calls[-1][1]["json"]
    assert payload["origin"] == {"address": "A"} and payload["intermediates"] == [{"address": "C"}]
    assert _AsyncClient.calls[-1][1]["headers"]["X-Goog-Api-Key"] == "synthetic-key"

    _AsyncClient.response = _http_response(payload={"routes": [{"duration": "bad", "distanceMeters": 5}]})
    with pytest.raises(HTTPException) as error:
        await logistics.road_route("A", "B", [], departure)
    assert "Unable to calculate" in error.value.detail


def test_firebase_app_initialization_configuration_and_cache(monkeypatch):
    firebase_identity.firebase_app.cache_clear()
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("FIREBASE_AUTH_EMULATOR_HOST", "localhost:9099")
    with pytest.raises(HTTPException) as error:
        firebase_identity.firebase_app()
    assert error.value.status_code == 503

    monkeypatch.delenv("FIREBASE_AUTH_EMULATOR_HOST")
    monkeypatch.delenv("FIREBASE_PROJECT_ID", raising=False)
    with pytest.raises(HTTPException) as error:
        firebase_identity.firebase_app()
    assert error.value.status_code == 503

    monkeypatch.setenv("FIREBASE_PROJECT_ID", "demo-project")
    existing = object()
    get_app = Mock(return_value=existing)
    monkeypatch.setattr(firebase_identity.firebase_admin, "get_app", get_app)
    assert firebase_identity.firebase_app() is existing
    get_app.assert_called_once_with("luggease")
    firebase_identity.firebase_app.cache_clear()
    get_app.side_effect = ValueError("not initialized")
    initialized = object()
    initialize = Mock(return_value=initialized)
    monkeypatch.setattr(firebase_identity.firebase_admin, "initialize_app", initialize)
    assert firebase_identity.firebase_app() is initialized
    initialize.assert_called_once_with(options={"projectId": "demo-project"}, name="luggease")
    firebase_identity.firebase_app.cache_clear()


def test_due_stage_rejects_cancelled_unready_balance_and_fully_paid():
    plan = {"advance_paid_paise": 0, "advance_paise": 50, "balance_paid_paise": 0, "balance_paise": 50}
    with pytest.raises(HTTPException):
        due_stage({"status": "cancelled", "payment_plan": plan})
    with pytest.raises(HTTPException):
        due_stage({"status": "paid", "payment_plan": plan})
    with pytest.raises(HTTPException):
        due_stage({"status": "assigned", "payment_plan": {**plan, "advance_paid_paise": 50}})
    with pytest.raises(HTTPException):
        due_stage({"status": "picked_up", "payment_plan": {
            **plan, "advance_paid_paise": 50, "balance_paid_paise": 50},
            "pickup_signatures_completed_at": "now"})


@pytest.mark.asyncio
async def test_instalment_duplicate_provider_failure_and_reconciliation_errors():
    class Sessions:
        def __init__(self):
            self.find_one = AsyncMock()
            self.insert_one = AsyncMock()
            self.delete_one = AsyncMock()
            self.update_one = AsyncMock()
            self.find = Mock()

    sessions = Sessions()
    ctx = SimpleNamespace(
        db=SimpleNamespace(payment_sessions=sessions),
        DuplicateKeyError=DuplicateKeyError,
        rzp_client=lambda: SimpleNamespace(order=SimpleNamespace(create=Mock())),
        os=SimpleNamespace(environ={"RAZORPAY_KEY_ID": "synthetic"}),
        iso=lambda _: "2026-12-01T00:00:00+00:00",
        now_utc=lambda: datetime(2026, 12, 1, tzinfo=timezone.utc),
        public_base=lambda: "https://checkout.example",
    )
    order = {"order_id": "O1", "customer_id": "C1", "status": "pending_payment",
             "payment_plan": {"advance_paid_paise": 0, "advance_paise": 500,
                              "balance_paid_paise": 0, "balance_paise": 500}}
    user = {"email": "c@example.com"}
    sessions.insert_one.side_effect = DuplicateKeyError("duplicate")
    sessions.find_one.side_effect = [None, {"status": "creating"}]
    with pytest.raises(HTTPException) as error:
        await create_instalment(ctx, order, user, "advance")
    assert error.value.status_code == 409
    assert sessions.find_one.await_count == 2
    sessions.find_one.side_effect = None
    sessions.find_one.return_value = {
        "status": "created", "session_key": "O1:advance", "stage": "advance",
        "amount_paise": 500, "razorpay_order_id": "rzp-O1"}
    assert (await create_instalment(ctx, order, user, "advance"))["checkout_url"].endswith("rzp-O1")

    sessions.insert_one.side_effect = None
    sessions.find_one.return_value = None
    ctx.rzp_client = lambda: SimpleNamespace(order=SimpleNamespace(
        create=Mock(side_effect=RuntimeError("provider offline"))))
    with pytest.raises(HTTPException) as error:
        await create_instalment(ctx, order, user, "advance")
    assert error.value.status_code == 502 and sessions.delete_one.await_count == 1

    ctx.rzp_client = lambda: SimpleNamespace(order=SimpleNamespace(
        create=Mock(return_value={"id": "rzp-O1", "amount": 1, "currency": "INR"})))
    with pytest.raises(HTTPException) as error:
        await create_instalment(ctx, order, user, "advance")
    assert error.value.status_code == 502

    session = {"customer_id": "C1", "razorpay_order_id": "rzp-O1", "amount_paise": 500,
               "order_id": "O1", "stage": "advance", "session_key": "O1:advance"}
    sig = hmac.new(b"secret", b"rzp-O1|pay1", hashlib.sha256).hexdigest()
    ctx.os.environ.update({"RAZORPAY_KEY_SECRET": "secret"})
    ctx.db.orders = SimpleNamespace(find_one=AsyncMock(return_value={
        "order_id": "O1", "customer_id": "C1", "status": "pending_payment", "payments": []}))
    ctx.rzp_client = lambda: SimpleNamespace(payment=SimpleNamespace(
        fetch=Mock(side_effect=RuntimeError("provider offline"))))
    with pytest.raises(HTTPException) as error:
        await confirm_instalment(ctx, session, "pay1", sig, "C1")
    assert error.value.status_code == 502

    ctx.rzp_client = lambda: SimpleNamespace(payment=SimpleNamespace(
        fetch=Mock(return_value={"order_id": "rzp-O1", "amount": 500, "currency": "INR",
                                "status": "authorized"}),
        capture=Mock(side_effect=RuntimeError("capture uncertain"))))
    with pytest.raises(HTTPException) as error:
        await confirm_instalment(ctx, session, "pay1", sig, "C1")
    assert error.value.status_code == 502

    class Cursor:
        async def to_list(self, _):
            return [{"razorpay_order_id": "rzp-O1", "amount_paise": 500}]

    sessions.find.return_value = Cursor()
    ctx.rzp_client = lambda: SimpleNamespace(order=SimpleNamespace(
        payments=Mock(side_effect=RuntimeError("provider offline"))))
    with pytest.raises(HTTPException) as error:
        await reconcile_instalments(ctx, {"order_id": "O1", "customer_id": "C1"})
    assert error.value.status_code == 502


@pytest.mark.asyncio
async def test_seed_demo_is_idempotent_in_memory(monkeypatch, capsys):
    import pymongo

    memory = mongomock.MongoClient()
    monkeypatch.setattr(pymongo, "MongoClient", lambda *args, **kwargs: memory)
    monkeypatch.setenv("MONGO_URL", "mongodb://memory.invalid")
    monkeypatch.setenv("DB_NAME", "seed_test")
    runpy.run_path(os.path.join(os.path.dirname(__file__), "..", "..", "seed_demo.py"), run_name="__main__")
    first_users = memory["seed_test"].users.count_documents({})
    first_orders = memory["seed_test"].orders.count_documents({})
    assert first_users == 10 and first_orders == 6
    assert "password Demo@12345" in capsys.readouterr().out
    # Running again exercises the existing-order path and preserves the same demo records.
    runpy.run_path(os.path.join(os.path.dirname(__file__), "..", "..", "seed_demo.py"), run_name="__main__")
    assert memory["seed_test"].users.count_documents({}) == first_users
    assert memory["seed_test"].orders.count_documents({}) == first_orders
    assert memory["seed_test"].users.find_one({"user_id": "user_demopart01"})["rating_count"] == 1


@pytest.mark.asyncio
async def test_auth_helpers_legacy_registration_login_role_and_logout(app, monkeypatch):
    client, db = app
    monkeypatch.setattr(server, "ALLOW_LEGACY_AUTH", True)
    registered = await client.post("/api/auth/register", json={
        "name": "  Test Person ", "email": "Test@Example.com", "password": "valid-password"})
    assert registered.status_code == 200 and registered.json()["user"]["name"] == "Test Person"
    assert (await client.post("/api/auth/register", json={
        "name": "Test Person", "email": "test@example.com", "password": "valid-password"})).status_code == 409
    logged = await client.post("/api/auth/login", json={"email": " TEST@example.com ", "password": "valid-password"})
    assert logged.status_code == 200
    assert (await client.post("/api/auth/login", json={"email": "test@example.com", "password": "wrong-password"})).status_code == 401
    with pytest.raises(HTTPException) as error:
        await server.set_role(server.RoleBody(role="customer", phone="123"), user={
            "user_id": "admin-role", "email": "admin@example.com", "role": "admin"})
    assert error.value.status_code == 400
    await db.users.insert_one({"user_id": "role-test", "role": None, "email": "role@example.com"})
    assigned = await server.set_role(server.RoleBody(role="partner", phone="555"), user={
        "user_id": "role-test", "role": None, "email": "role@example.com"})
    assert assigned["role"] == "partner"
    request = Request({"type": "http", "method": "POST", "path": "/", "headers": [
        (b"authorization", b"Bearer session-token")], "query_string": b""})
    await db.user_sessions.insert_one({"session_token": "session-token"})
    assert await server.logout(request) == {"ok": True}
    assert await db.user_sessions.count_documents({}) == 0


@pytest.mark.asyncio
async def test_auth_profile_and_bearer_privilege_paths(app, monkeypatch):
    _, db = app
    user = await server.firebase_profile({
        "uid": "profile-admin", "email": " ADMIN@EXAMPLE.COM ", "email_verified": True,
        "luggeaseAdmin": True}, create=True)
    assert user["role"] == "admin"
    assert (await db.users.find_one({"firebase_uid": "profile-admin"}))["admin_claim_required"]
    await db.users.update_one({"firebase_uid": "profile-admin"}, {"$set": {"admin_claim_required": True}})
    with pytest.raises(HTTPException) as error:
        await server.firebase_profile({"uid": "profile-admin", "email": "admin@example.com"})
    assert error.value.status_code == 403
    with pytest.raises(HTTPException) as error:
        await server.firebase_profile({"uid": "missing", "email": "new@example.com"})
    assert error.value.status_code == 401
    with pytest.raises(HTTPException) as error:
        await server.firebase_profile({"uid": "legacy", "email": "ADMIN@example.com"}, create=True)
    assert error.value.status_code == 409

    monkeypatch.setattr(server, "ALLOW_LEGACY_AUTH", True)
    await db.users.update_one({"firebase_uid": "profile-admin"}, {"$set": {"user_id": "profile-admin"}})
    token = server.issue_jwt("profile-admin")
    request = Request({"type": "http", "method": "GET", "path": "/", "headers": [
        (b"authorization", f"Bearer {token}".encode())], "query_string": b""})
    assert (await server.current_user(request))["role"] == "admin"
    monkeypatch.setenv("TRUST_API_GATEWAY", "true")
    forwarded = Request({"type": "http", "method": "GET", "path": "/", "headers": [
        (b"authorization", b"Bearer ignored"), (b"x-forwarded-authorization", f"Bearer {token}".encode())],
        "query_string": b""})
    assert server.bearer(forwarded) == token


@pytest.mark.asyncio
async def test_server_geo_order_and_public_base_validation(app, monkeypatch):
    client, db = app
    await enroll(client, "coverage-customer")
    response = await client.post("/api/geo/distance", headers=headers("coverage-customer"),
                                 json={"pickup": "Pickup road", "drop": "Drop road"})
    assert response.status_code == 200
    assert response.headers["cache-control"] == "private, no-store"
    monkeypatch.delenv("PUBLIC_API_BASE_URL", raising=False)
    with pytest.raises(HTTPException) as error:
        server.public_base()
    assert error.value.status_code == 503
    monkeypatch.setenv("PUBLIC_API_BASE_URL", "http://bad.example:invalid")
    with pytest.raises(HTTPException):
        server.public_base()

    with pytest.raises(HTTPException):
        await server.list_orders(user={"role": None, "user_id": "unknown"})
    order = {"order_id": "visibility-test", "customer_id": "someone", "status": "paid",
             "is_test": True, "testing": {"allowed_partner_id": "invited"},
             "partner_id": None, "quote": {"vehicle": {"key": "mini_truck"}}}
    await db.orders.insert_one(order)
    invited = await server.get_order_for("visibility-test", {
        "role": "partner", "user_id": "invited", "partner_profile": {"vehicle_type": "mini_truck"}})
    assert invited["customer_phone"] is None
    admin_rows = await server.list_orders(user={"role": "admin", "user_id": "admin"})
    assert len(admin_rows) == 1 and admin_rows[0]["order_id"] == "visibility-test"
    with pytest.raises(HTTPException) as error:
        await server.get_order_for("missing-order", {"role": "admin", "user_id": "admin"})
    assert error.value.status_code == 404


@pytest.mark.asyncio
async def test_server_auth_geo_and_quote_edge_branches(app, monkeypatch):
    _, db = app
    server.now_utc()
    monkeypatch.setenv("ALLOW_LEGACY_AUTH", "true")
    monkeypatch.setenv("JWT_SECRET", "short")
    with pytest.raises(RuntimeError, match="JWT_SECRET"):
        runpy.run_path(server.__file__, run_name="server_invalid_settings")
    assert server.apply_coupon("MOVE200", 100, "other")[2] == "Coupon not valid for this service"
    quote_body_model = server.QuoteRequest(
        pickup_address="Pickup", drop_address="Drop", pickup_state="Karnataka",
        drop_state="Karnataka", distance_km=5, service_type="shift_only",
        items=[{"key": "sofa", "qty": 1}])
    with pytest.raises(HTTPException) as error:
        server.compute_quote(quote_body_model.model_copy(update={"service_category": ""}))
    assert error.value.status_code == 400
    with pytest.raises(HTTPException) as error:
        server.compute_quote(quote_body_model.model_copy(update={"vehicle_key": "two_wheeler"}))
    assert error.value.status_code == 400
    with pytest.raises(HTTPException) as error:
        server.compute_quote(
            quote_body_model.model_copy(update={"vehicle_key": "two_wheeler"}),
            available_vehicle_keys={"mini_truck"})
    assert error.value.status_code == 409
    assert (await server.me({"user_id": "u", "email": "u@example.com"}))["user_id"] == "u"

    with pytest.raises(HTTPException) as error:
        await server.places_autocomplete(Response(), input="ab", session_token="a" * 16,
                                         user={"user_id": "geo-user"})
    assert error.value.status_code == 422
    with pytest.raises(HTTPException) as error:
        await server.place_details("bad/id", Response(), session_token="a" * 16,
                                   user={"user_id": "geo-user"})
    assert error.value.status_code == 422

    existing = {"user_id": "same-uid", "role": "customer"}
    users = SimpleNamespace(
        find_one=AsyncMock(side_effect=[None, None, existing]),
        insert_one=AsyncMock(side_effect=DuplicateKeyError("racing insert")))
    monkeypatch.setattr(server, "db", SimpleNamespace(users=users))
    result = await server.firebase_profile({
        "uid": "same-uid", "email": "new@example.com", "email_verified": True}, create=True)
    assert result == existing

    duplicate_users = SimpleNamespace(
        find_one=AsyncMock(side_effect=[None, None, None]),
        insert_one=AsyncMock(side_effect=DuplicateKeyError("duplicate")))
    monkeypatch.setattr(server, "db", SimpleNamespace(users=duplicate_users))
    with pytest.raises(HTTPException) as error:
        await server.firebase_profile({
            "uid": "racing-uid", "email": "racing@example.com", "email_verified": True}, create=True)
    assert error.value.status_code == 409


@pytest.mark.asyncio
async def test_remaining_server_coverage_branches(app, monkeypatch):
    _, db = app
    assert await server.health() == {"status": "ok"}
    await db.orders.insert_one({
        "order_id": "partner-own-order", "customer_id": "customer", "partner_id": "partner",
        "status": "assigned", "customer_email": "private@example.com", "pickup_otp": "1234"})
    partner_order = await server.get_order_for(
        "partner-own-order", {"role": "partner", "user_id": "partner"})
    assert partner_order["pickup_otp"] is None

    test_order = {
        "order_id": "assignment-edge", "status": "paid", "is_test": True,
        "testing": {"allowed_partner_id": "invited"}, "partner_id": None,
        "quote": {"vehicle": {"key": "mini_truck"}}}
    await db.orders.insert_one(test_order)
    with pytest.raises(HTTPException) as error:
        await server.assign("assignment-edge", {"user_id": "other"}, "partner")
    assert error.value.status_code == 409
    with pytest.raises(HTTPException) as error:
        await server.assign("assignment-edge", {
            "user_id": "invited", "partner_profile": {"vehicle_type": "two_wheeler"}}, "partner")
    assert error.value.status_code == 400
    with pytest.raises(HTTPException) as error:
        await server.accept_order("not-found", user={"user_id": "partner"})
    assert error.value.status_code == 404

    race_order = {"order_id": "race", "partner_id": "driver", "status": "assigned",
                  "timeline": [], "pickup_otp": None}
    race_db = SimpleNamespace(orders=SimpleNamespace(
        find_one=AsyncMock(return_value=race_order),
        update_one=AsyncMock(return_value=SimpleNamespace(modified_count=0))))
    monkeypatch.setattr(server, "db", race_db)
    with pytest.raises(HTTPException) as error:
        await server.update_status("race", server.StatusBody(status="picked_up"),
                                   user={"user_id": "driver"})
    assert error.value.status_code == 409

    class Collection:
        def __init__(self, value=None):
            self.value = value
        async def find_one(self, *_args, **_kwargs):
            return self.value

    monkeypatch.setattr(server, "db", SimpleNamespace(
        users=Collection({"user_id": "partner", "role": "partner", "partner_status": "approved",
                          "partner_profile": {"vehicle_type": "mini_truck"}}),
        orders=Collection()))
    with pytest.raises(HTTPException) as error:
        await server.admin_assign("missing", server.AssignBody(partner_id="partner"), user={})
    assert error.value.status_code == 404

    await db.orders.insert_one({
        "order_id": "nonpending-payment", "customer_id": "payer", "status": "paid",
        "quote": {"grand_total": 1}})
    monkeypatch.setattr(server, "db", db)
    with pytest.raises(HTTPException) as error:
        await server.create_payment(server.PayBody(order_id="nonpending-payment"),
                                    user={"user_id": "payer", "role": "customer"})
    assert error.value.status_code == 400


@pytest.mark.asyncio
async def test_invalid_legacy_jwt_falls_back_to_firebase_profile(app, monkeypatch):
    _, db = app
    await db.users.insert_one({
        "user_id": "firebase-user", "firebase_uid": "firebase-user",
        "email": "firebase@example.com", "role": "customer"})
    monkeypatch.setattr(server, "db", db)
    monkeypatch.setattr(server, "ALLOW_LEGACY_AUTH", True)
    monkeypatch.setattr(server, "verify_identity", AsyncMock(return_value={
        "uid": "firebase-user", "email": "firebase@example.com", "email_verified": True}))
    request = Request({"type": "http", "method": "GET", "path": "/", "headers": [
        (b"authorization", b"Bearer malformed-token")], "query_string": b""})
    assert (await server.current_user(request))["user_id"] == "firebase-user"


@pytest.mark.asyncio
async def test_server_partner_order_and_admin_action_failure_branches(app, monkeypatch):
    client, db = app
    partner = await enroll(client, "coverage-driver", "partner")
    partner["partner_status"] = "approved"
    partner["partner_profile"] = {"vehicle_type": "two_wheeler"}
    order = {"order_id": "accept-test", "status": "paid", "is_test": True,
             "testing": {"allowed_partner_id": "someone-else"}, "partner_id": None,
             "quote": {"vehicle": {"key": "mini_truck"}}}
    await db.orders.insert_one(order)
    with pytest.raises(HTTPException) as error:
        await server.accept_order("accept-test", user=partner)
    assert error.value.status_code == 409
    await db.orders.update_one({"order_id": "accept-test"}, {"$set": {
        "testing.allowed_partner_id": partner["user_id"]}})
    partner["partner_profile"] = {"vehicle_type": "two_wheeler"}
    with pytest.raises(HTTPException) as error:
        await server.accept_order("accept-test", user=partner)
    assert error.value.status_code == 400
    with pytest.raises(HTTPException) as error:
        await server.update_status("absent", server.StatusBody(status="picked_up"), user=partner)
    assert error.value.status_code == 404
    with pytest.raises(HTTPException) as error:
        await server.rate_order("absent", server.RateBody(stars=5), user={
            "user_id": "not-customer", "role": "customer"})
    assert error.value.status_code == 404

    profile = server.PartnerProfile(
        full_name="Test Driver", phone="9876543210", city="Bengaluru",
        vehicle_type="mini_truck", vehicle_number="ka01 ab1234",
        license_number="LICENSE123", id_proof="ABCD", bank_account_holder="Driver")
    with pytest.raises(HTTPException) as error:
        await server.save_partner_profile(profile, user=partner)
    assert error.value.status_code == 422
    with pytest.raises(HTTPException) as error:
        await server.partner_decision("missing", server.DecisionBody(decision="approved"), user={})
    assert error.value.status_code == 404


@pytest.mark.asyncio
async def test_server_fleet_assignment_and_settlement_failures(monkeypatch):
    class Collection:
        def __init__(self, value=None, result=None):
            self.value = value
            self.result = result or SimpleNamespace(matched_count=0, modified_count=0)

        async def find_one(self, *_args, **_kwargs):
            return self.value

        async def update_one(self, *_args, **_kwargs):
            return self.result

    missing = SimpleNamespace(users=Collection(), orders=Collection(), fleet_vehicles=Collection())
    monkeypatch.setattr(server, "db", missing)
    vehicle_body = server.FleetVehicleBody(
        registration_number="KA01 AB1234", vehicle_type="mini_truck", make="Make",
        model="Model", year=2024, odometer_km=10)
    with pytest.raises(HTTPException) as error:
        await server.admin_add_vehicle(vehicle_body.model_copy(update={"partner_id": "not-approved"}), user={})
    assert error.value.status_code == 400
    with pytest.raises(HTTPException) as error:
        await server.admin_add_maintenance("missing", server.MaintenanceBody(
            service_type="Oil change", service_date="2026-01-01", odometer_km=10, cost_paise=100), user={})
    assert error.value.status_code == 404

    missing.fleet_vehicles = Collection({"odometer_km": 10})
    with pytest.raises(HTTPException) as error:
        await server.admin_add_maintenance("vehicle", server.MaintenanceBody(
            service_type="Oil change", service_date="2026-01-01", odometer_km=20, cost_paise=100), user={})
    assert error.value.status_code == 409
    with pytest.raises(HTTPException) as error:
        await server.admin_assign("order", server.AssignBody(partner_id="missing"), user={})
    assert error.value.status_code == 404

    approved = {"user_id": "p1", "role": "partner", "partner_status": "approved",
                "partner_profile": {"vehicle_type": "two_wheeler"}}
    missing.users = Collection(approved)
    missing.orders = Collection({"order_id": "o1", "quote": {"vehicle": {"key": "mini_truck"}}})
    with pytest.raises(HTTPException) as error:
        await server.admin_assign("o1", server.AssignBody(partner_id="p1"), user={})
    assert error.value.status_code == 400

    missing.orders = Collection()
    with pytest.raises(HTTPException) as error:
        await server.settle_order("missing", server.SettleBody(utr="ABCDEF"), user={})
    assert error.value.status_code == 404
    missing.orders = Collection({"order_id": "o2", "status": "paid"})
    with pytest.raises(HTTPException) as error:
        await server.settle_order("o2", server.SettleBody(utr="ABCDEF"), user={})
    assert error.value.status_code == 400
    missing.orders = Collection({"order_id": "o3", "status": "delivered",
                                 "partner_id": "p1", "quote": {"partner_payout": 10}})
    missing.users = Collection({"partner_profile": {}})
    with pytest.raises(HTTPException) as error:
        await server.settle_order("o3", server.SettleBody(utr="ABCDEF"), user={})
    assert error.value.status_code == 400


@pytest.mark.asyncio
async def test_server_health_admin_seed_and_bootstrap_helpers(monkeypatch, app):
    _, db = app
    monkeypatch.setattr(server, "db", db)
    assert (await server.api_health())["status"] == "ok"
    assert (await server.system_info())["database"] == os.environ["DB_NAME"]
    monkeypatch.setattr(server, "APP_ENV", "production")
    monkeypatch.setattr(server, "ALLOW_LEGACY_AUTH", True)
    await server.seed_admin()
    with pytest.raises(HTTPException) as error:
        await server.seed_test_users(user={"role": "admin"})
    assert error.value.status_code == 403
    monkeypatch.setattr(server, "APP_ENV", "test")
    monkeypatch.setattr(server, "ALLOW_LEGACY_AUTH", True)
    import seed_demo
    seeded = []
    monkeypatch.setattr(seed_demo, "seed", lambda: seeded.append(True))
    assert (await server.seed_test_users(user={"role": "admin"}))["ok"]
    assert seeded == [True]

    monkeypatch.setenv("RAZORPAY_KEY_ID", "rzp_test_synthetic")
    monkeypatch.setenv("RAZORPAY_KEY_SECRET", "secret")
    constructed = Mock(return_value="fake-client")
    monkeypatch.setattr(server.razorpay, "Client", constructed)
    assert server.rzp_client() == "fake-client"
    constructed.assert_called_once_with(auth=("rzp_test_synthetic", "secret"))

    monkeypatch.setattr(server, "ADMIN_EMAIL", "new-admin@example.com")
    monkeypatch.setattr(server, "ADMIN_PASSWORD", "synthetic-password")
    await server.seed_admin()
    assert await db.users.find_one({"email": "new-admin@example.com"})


@pytest.mark.asyncio
async def test_ensure_helpers_and_lifespan_error_policies(monkeypatch):
    class Db:
        async def list_collection_names(self):
            return ["existing"]

        async def command(self, value):
            if value.get("collMod") == "existing":
                raise RuntimeError("collMod unsupported")
            return None

        async def create_collection(self, name, **kwargs):
            if name == "uncreatable":
                raise RuntimeError("create failed")

        def __getitem__(self, name):
            return Collection(name)

    class Collection:
        def __init__(self, name):
            self.name = name

        async def create_indexes(self, models):
            raise RuntimeError("index failed")

    monkeypatch.setattr(server, "db", Db())
    monkeypatch.setattr(server, "VALIDATORS", {
        "existing": {}, "new": {}, "uncreatable": {}})
    monkeypatch.setattr(server, "INDEXES", {
        "ordinary": [SimpleNamespace(document={"name": "ordinary", "unique": False})],
        "required": [SimpleNamespace(document={"name": "required", "unique": True})]})
    await server.ensure_validators()
    with pytest.raises(RuntimeError, match="Required unique index failed"):
        await server.ensure_indexes()
    closed = []
    monkeypatch.setattr(server, "ensure_validators", AsyncMock())
    monkeypatch.setattr(server, "ensure_indexes", AsyncMock())
    monkeypatch.setattr(server, "seed_admin", AsyncMock())
    monkeypatch.setattr(server, "client", SimpleNamespace(close=lambda: closed.append(True)))
    async with server.lifespan(server.app):
        pass
    assert closed == [True]


@pytest.mark.asyncio
async def test_payment_legacy_create_checkout_and_callback(app, monkeypatch):
    client, db = app
    await enroll(client, "legacy-payer")
    order = (await client.post("/api/orders", headers=headers("legacy-payer"), json=quote_body())).json()
    await db.orders.update_one({"order_id": order["order_id"]}, {"$unset": {"payment_plan": ""}})
    remote = {"id": "rzp_legacy", "amount": int(round(order["quote"]["grand_total"] * 100)),
              "currency": "INR"}
    captured = []
    provider = SimpleNamespace(
        order=SimpleNamespace(create=lambda payload: remote),
        payment=SimpleNamespace(fetch=lambda pid: {
            "order_id": "rzp_legacy", "amount": remote["amount"], "currency": "INR",
            "status": "authorized", "method": "card"},
            capture=lambda *args: captured.append(args)))
    monkeypatch.setattr(server, "rzp_client", lambda: provider)
    monkeypatch.setenv("RAZORPAY_KEY_ID", "rzp_test_local")
    monkeypatch.setenv("RAZORPAY_KEY_SECRET", "synthetic-secret")
    created = await client.post("/api/payments/create", headers=headers("legacy-payer"),
                                json={"order_id": order["order_id"]})
    assert created.status_code == 200 and created.json()["razorpay_order_id"] == "rzp_legacy"
    checkout = await client.get("/api/payments/page/rzp_legacy")
    assert checkout.status_code == 200 and "checkout.razorpay.com" in checkout.text
    assert "http://test/api/payments/callback" in checkout.text
    payment_id = "pay_legacy"
    signature = hmac.new(b"synthetic-secret", b"rzp_legacy|pay_legacy", hashlib.sha256).hexdigest()
    verified = await client.post("/api/payments/verify", headers=headers("legacy-payer"), json={
        "razorpay_order_id": "rzp_legacy", "razorpay_payment_id": payment_id,
        "razorpay_signature": signature})
    assert verified.status_code == 200 and verified.json()["status"] == "paid"
    assert captured and captured[0][0] == payment_id
    callback = await client.post("/api/payments/callback", data={
        "razorpay_order_id": "missing", "razorpay_payment_id": "x", "razorpay_signature": "bad"})
    assert callback.status_code == 200 and "could not be verified" in callback.text
    callback = await client.post("/api/payments/callback", data={
        "razorpay_order_id": "rzp_legacy", "razorpay_payment_id": payment_id, "razorpay_signature": "ignored"})
    assert callback.status_code == 200 and "Payment successful" in callback.text
    await db.payment_sessions.insert_one({
        "session_key": "legacy:checkout", "order_id": order["order_id"],
        "razorpay_order_id": "rzp_session_page", "amount_paise": 321})
    session_checkout = await client.get("/api/payments/page/rzp_session_page")
    assert session_checkout.status_code == 200 and "amount:321" in session_checkout.text
    assert (await client.get("/api/payments/page/not-found")).status_code == 404


@pytest.mark.asyncio
async def test_payment_create_errors_and_mark_paid_validation(app, monkeypatch):
    client, db = app
    await enroll(client, "payment-errors")
    order = (await client.post("/api/orders", headers=headers("payment-errors"), json=quote_body())).json()
    await db.orders.update_one({"order_id": order["order_id"]}, {"$unset": {"payment_plan": ""}})
    monkeypatch.setattr(server, "rzp_client", lambda: SimpleNamespace(
        order=SimpleNamespace(create=Mock(side_effect=RuntimeError("provider unavailable")))))
    monkeypatch.setenv("RAZORPAY_KEY_ID", "rzp_test_local")
    monkeypatch.setenv("RAZORPAY_KEY_SECRET", "synthetic-secret")
    response = await client.post("/api/payments/create", headers=headers("payment-errors"),
                                 json={"order_id": order["order_id"]})
    assert response.status_code == 502
    with pytest.raises(HTTPException) as error:
        await server.mark_paid("missing", "payment", "signature", "someone")
    assert error.value.status_code == 404
    await db.orders.insert_one({
        "order_id": "orphan-installment", "razorpay_order_id": "rzp-orphan",
        "customer_id": "payment-errors", "status": "pending_payment",
        "payment_plan": {"total_paise": 100}})
    with pytest.raises(HTTPException) as error:
        await server.mark_paid("rzp-orphan", "payment", "signature", "payment-errors")
    assert error.value.status_code == 409
    await db.orders.insert_one({
        "order_id": "legacy-invalid", "razorpay_order_id": "rzp-invalid",
        "customer_id": "payment-errors", "status": "pending_payment", "amount_paise": 100})
    with pytest.raises(HTTPException) as error:
        await server.mark_paid("rzp-invalid", "payment", "wrong", "payment-errors")
    assert error.value.status_code == 400
    signature = hmac.new(
        b"synthetic-secret", b"rzp-invalid|payment", hashlib.sha256).hexdigest()
    monkeypatch.setattr(server, "rzp_client", lambda: SimpleNamespace(
        payment=SimpleNamespace(fetch=Mock(return_value={
            "order_id": "rzp-invalid", "amount": 99, "currency": "INR", "status": "failed"}))))
    with pytest.raises(HTTPException) as error:
        await server.mark_paid("rzp-invalid", "payment", signature, "payment-errors")
    assert error.value.status_code == 400


@pytest.mark.asyncio
async def test_invoice_pdf_optional_discount_tip_and_igst_paths():
    from invoice_pdf import build_invoice_pdf
    quote = {
        "charges": [{"label": "Freight", "amount": 100}], "subtotal": 100, "discount": 10,
        "taxable_value": 90, "grand_total": 106.2, "invoice_total": 106.2,
        "tip": 5, "round_off": 0.2, "amount_in_words": "One hundred",
        "gst": {"supply_type": "interstate", "sac": "996511", "description": "Freight",
                "igst_rate": 18, "igst": 16.2, "cgst_rate": 0, "cgst": 0, "sgst_rate": 0, "sgst": 0},
    }
    supplier = {"name": "Test supplier", "address": "Test address", "gstin": "GST", "pan": "PAN"}
    output = build_invoice_pdf({
        "invoice_no": "TEST-1", "invoice_date": "2026-01-01", "order_id": "test",
        "customer_email": "a@example.com", "quote": quote,
    }, supplier)
    assert output.startswith(b"%PDF")


@pytest.mark.asyncio
async def test_admin_report_counts_undated_payments():
    from admin_reports import build_report
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    report = build_report([{
        "order_id": "undated", "status": "paid", "payments": [{"payment_id": "p1"}],
    }], start, start + timedelta(days=1))
    assert report["summary"]["undated_payment_records"] == 1


@pytest.mark.asyncio
async def test_traffic_evidence_lookup_not_found_and_found(app):
    client, db = app
    await enroll(client, "evidence-customer")
    order = (await client.post("/api/orders", headers=headers("evidence-customer"), json=quote_body())).json()
    path = f"/api/orders/{order['order_id']}/traffic-evidence"
    assert (await client.get(path, headers=headers("evidence-customer"))).status_code == 404
    await db.orders.update_one({"order_id": order["order_id"]}, {
        "$set": {"traffic_surcharge": {"evidence_id": "EVIDENCE"}}})
    await db.traffic_evidence.insert_one({"order_id": order["order_id"], "evidence_id": "EVIDENCE"})
    assert (await client.get(path, headers=headers("evidence-customer"))).status_code == 200


def _signature_data_url():
    image = Image.new("RGB", (240, 100), "white")
    ImageDraw.Draw(image).line([(10, 70), (90, 20), (220, 75)], fill="black", width=5)
    output = io.BytesIO()
    image.save(output, format="PNG")
    return "data:image/png;base64," + base64.b64encode(output.getvalue()).decode()


@pytest.mark.asyncio
async def test_workflow_expired_agreement_simulated_balance_and_unpaid_delivery(app):
    client, db = app
    await enroll(client, "workflow-edge-customer")
    partner = await enroll(client, "workflow-edge-partner", "partner")
    prepared = await client.post("/api/agreements/prepare", headers=headers("workflow-edge-customer"),
                                 json=quote_body())
    agreement = prepared.json()
    await client.get("/api/agreements/" + agreement["agreement_id"],
                     headers=headers("workflow-edge-customer"))
    await db.transfer_agreements.update_one({"agreement_id": agreement["agreement_id"]}, {
        "$set": {"expires_at": "2020-01-01T00:00:00+00:00"}})
    expired = await client.post("/api/agreements/" + agreement["agreement_id"] + "/accept",
                                headers=headers("workflow-edge-customer"), json={
                                    "ownership_confirmed": True,
                                    "agreement_sha256": agreement["document_sha256"]})
    assert expired.status_code == 409

    order = (await client.post("/api/orders", headers=headers("workflow-edge-customer"),
                               json=quote_body())).json()
    testing = {"allowed_partner_id": partner["user_id"], "actual_received_paise": 0}
    await db.orders.update_one({"order_id": order["order_id"]}, {"$set": {
        "is_test": True, "testing": testing, "status": "picked_up",
        "partner_id": partner["user_id"], "pickup_signatures_completed_at": "now"}})
    path = f"/api/orders/{order['order_id']}/simulate-pickup-balance"
    await db.orders.update_one({"order_id": order["order_id"]}, {"$set": {"payments": [{"id": "p"}]}})
    response = await client.post(path, headers=headers("workflow-edge-partner"),
                                 json={"confirm_no_money_received": True})
    assert response.status_code == 409
    await db.orders.update_one({"order_id": order["order_id"]}, {
        "$unset": {"payments": ""},
        "$set": {"payment_plan.advance_paid_paise": 0}})
    response = await client.post(path, headers=headers("workflow-edge-partner"),
                                 json={"confirm_no_money_received": True})
    assert response.status_code == 409

    await db.orders.update_one({"order_id": order["order_id"]}, {"$set": {
        "status": "in_transit", "payment_plan": {"total_paise": 1000, "paid_paise": 0}}})
    delivery = await client.post(f"/api/orders/{order['order_id']}/delivery-signature",
                                 headers=headers("workflow-edge-partner"), json={
                                     "signature": _signature_data_url(), "recipient_name": "Receiver",
                                     "arrived_at_destination": True, "goods_received_and_checked": True,
                                     "customer_present": True})
    assert delivery.status_code == 409


@pytest.mark.asyncio
async def test_workflow_duplicate_signature_records(app, monkeypatch):
    client, db = app
    await enroll(client, "duplicate-customer")
    partner = await enroll(client, "duplicate-partner", "partner")
    order = (await client.post("/api/orders", headers=headers("duplicate-customer"),
                               json=quote_body())).json()
    await db.orders.update_one({"order_id": order["order_id"]}, {"$set": {
        "status": "assigned", "partner_id": partner["user_id"], "invoice_no": "SYNTH-1"}})
    await db.transfer_agreements.insert_one({
        "agreement_id": order["agreement_id"], "customer_id": order["customer_id"],
        "status": "reviewed", "document_sha256": "a" * 64})
    await db.pickup_signatures.insert_one({"order_id": order["order_id"]})
    pickup = await client.post(f"/api/orders/{order['order_id']}/pickup-signatures",
                               headers=headers("duplicate-partner"), json={
                                   "invoice_signature": _signature_data_url(),
                                   "agreement_signature": _signature_data_url(),
                                   "pickup_otp": order["pickup_otp"], "customer_name": "Customer",
                                   "goods_loaded_and_checked": True, "customer_present": True})
    assert pickup.status_code == 409

    await db.orders.update_one({"order_id": order["order_id"]}, {"$set": {
        "status": "in_transit", "payment_plan": {"total_paise": 1000, "paid_paise": 1000}}})
    await db.delivery_signatures.insert_one({"order_id": order["order_id"]})
    delivery = await client.post(f"/api/orders/{order['order_id']}/delivery-signature",
                                 headers=headers("duplicate-partner"), json={
                                     "signature": _signature_data_url(), "recipient_name": "Receiver",
                                     "arrived_at_destination": True, "goods_received_and_checked": True,
                                     "customer_present": True})
    assert delivery.status_code == 409


def test_shipment_documents_signature_placeholder_date_fallback_and_igst():
    assert document_pdf("Test", ["line"], [("Customer", b"")]).startswith(b"%PDF")
    quote = server.compute_quote(server.QuoteRequest(**quote_body()))
    quote["delivery_estimate"] = {"expected_delivery_at": "not-a-date"}
    supplier = {"name": "Supplier", "address": "Address", "gstin": "GST", "pan": "PAN"}
    agreement = {
        "supplier": supplier, "quote": quote, "payload": {
            "pickup_address": "Pickup", "pickup_state": "Karnataka",
            "drop_address": "Drop", "drop_state": "Karnataka"},
        "agreement_id": "LTA-TEST", "version": 3, "status": "pending_review",
        "customer_name": "Customer", "customer_email": "customer@example.com"}
    assert agreement_pdf(agreement).startswith(b"%PDF")
    order = {
        "traffic_surcharge": {"amount": 100, "invoice_no": "SUP-1", "reason": "Road diversion",
                              "evidence_id": "E1", "point_count": 3, "status": "accepted",
                              "accepted_at": "2026-01-01"},
        "invoice_no": "INV-1", "order_id": "O1", "customer_name": "Customer",
        "customer_email": "customer@example.com", "quote": {
            "gst": {"rate": 18, "igst_rate": 18, "sac": "996511",
                    "place_of_supply": "Karnataka"},
            "place_of_supply": "Karnataka", "grand_total": 500}}
    assert traffic_pdf(order, supplier).startswith(b"%PDF")
