"""ASGI integration tests: real routing/validation/authorization + isolated Mongo substitute."""
import asyncio
import os
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock
from motor.motor_asyncio import AsyncIOMotorClient
import httpx
import pytest
import pytest_asyncio
from fastapi import HTTPException
from mongomock_motor import AsyncMongoMockClient
from pymongo.errors import PyMongoError
import server

@pytest_asyncio.fixture
async def app(monkeypatch):
    mongo = AsyncIOMotorClient(os.environ['LUGGEASE_TEST_MONGO_URL']) if os.environ.get('LUGGEASE_TEST_MONGO_URL') else AsyncMongoMockClient()
    database_name = 'luggease_review_' + uuid.uuid4().hex
    db = mongo[database_name]
    monkeypatch.setattr(server,'db',db)
    monkeypatch.setattr(server,'ALLOW_LEGACY_AUTH',False)
    async def verify(token):
        if token == 'invalid': raise HTTPException(401,'Invalid identity')
        if token == 'unverified': raise HTTPException(403,'Verify your email')
        return {'uid':token, 'email':f'{token}@example.com', 'email_verified':True, 'name':'Test User'}
    monkeypatch.setattr(server,'verify_identity',verify)
    # Existing booking/payment scenarios simulate an already reviewed ownership agreement.
    # Dedicated workflow tests below restore the real agreement validator.
    async def verified_test_agreement(body,user):
        return {'agreement_id':'TEST-PREVERIFIED','quote':server.compute_quote(body)}
    monkeypatch.setattr(server,'validate_booking_agreement',verified_test_agreement)
    async def test_route(pickup,drop,stops,departure):
        return {'distance_km':10,'duration_seconds':1200,'static_duration_seconds':1000,'source':'google_routes','departure_at':departure.isoformat()}
    monkeypatch.setattr(server,'road_route',test_route)
    await server.ensure_indexes()
    for vehicle_type in server.VEHICLE_KEYS:
        for index in range(20 if vehicle_type == "mini_truck" else 2):
            await db.fleet_vehicles.insert_one({
                "vehicle_id": f"test-{vehicle_type}-{index}",
                "registration_number": f"TEST{vehicle_type[:2].upper()}{index:02}",
                "vehicle_type": vehicle_type,
                "make": "Test",
                "model": "Fleet vehicle",
                "year": 2024,
                "odometer_km": 0,
                "partner_id": None,
                "status": "available",
                "maintenance_logs": [],
                "created_at": "2026-12-01T00:00:00Z",
                "updated_at": "2026-12-01T00:00:00Z",
            })
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app),base_url='http://test') as client:
        yield client,db
    await mongo.drop_database(database_name)
    if os.environ.get("LUGGEASE_TEST_MONGO_URL"): mongo.close()

def headers(token): return {'Authorization':f'Bearer {token}'}
async def enroll(client, token, role='customer'):
    response = await client.post('/api/auth/firebase/session',headers=headers(token))
    assert response.status_code == 200, response.text
    if role:
        assert (await client.post('/api/auth/role',headers=headers(token),json={'role':role})).status_code == 200
    return response.json()

def quote_body():
    return {'pickup_address':'Koramangala Bengaluru','drop_address':'Whitefield Bengaluru',
            'pickup_state':'Karnataka','drop_state':'Karnataka','distance_km':10,
            'items':[{'key':'sofa','qty':1}],'service_type':'shift_only'}

@pytest.mark.asyncio
async def test_reject_unauthenticated_unverified_and_legacy(app):
    client,_ = app
    assert (await client.get('/api/auth/me')).status_code == 401
    for token,code in [('invalid',401),('unverified',403)]:
        assert (await client.post('/api/auth/firebase/session',headers=headers(token))).status_code == code
    assert (await client.post('/api/auth/login',json={'email':'a@example.com','password':'password'})).status_code == 410
    assert (await client.post('/api/auth/register',json={'name':'Test','email':'a@example.com','password':'password'})).status_code == 410

@pytest.mark.asyncio
async def test_profile_is_idempotent_and_role_cannot_escalate(app):
    client,db = app
    first = await enroll(client,'alice',None)
    second = (await client.post('/api/auth/firebase/session',headers=headers('alice'))).json()
    assert first['user_id'] == second['user_id']
    assert await db.users.count_documents({}) == 1
    assert (await client.post('/api/auth/role',headers=headers('alice'),json={'role':'admin'})).status_code == 422
    assert (await client.get('/api/admin/partners',headers=headers('alice'))).status_code == 403
    await client.post('/api/auth/role',headers=headers('alice'),json={'role':'customer'})
    assert (await client.post('/api/auth/role',headers=headers('alice'),json={'role':'partner'})).status_code == 400

@pytest.mark.asyncio
async def test_matching_email_does_not_link_legacy_admin(app):
    client,db = app
    await db.users.insert_one({'user_id':'legacy','email':'alice@example.com','role':'admin'})
    response=await client.post('/api/auth/firebase/session',headers=headers('alice'))
    assert response.status_code == 409
    existing=await db.users.find_one({'user_id':'legacy'})
    assert existing['role']=='admin' and 'firebase_uid' not in existing

@pytest.mark.asyncio
async def test_customer_booking_and_order_privacy(app):
    client,db=app
    await enroll(client,'alice'); await enroll(client,'bob')
    response=await client.post('/api/orders',headers=headers('alice'),json=quote_body())
    assert response.status_code==200,response.text
    order=response.json(); oid=order['order_id']
    assert order['status']=='pending_payment' and len(order['pickup_otp'])==4
    assert (await client.get(f'/api/orders/{oid}',headers=headers('bob'))).status_code==404
    assert (await client.get('/api/orders',headers=headers('bob'))).json()==[]
    cancelled=await client.post(f'/api/orders/{oid}/cancel',headers=headers('alice'))
    assert cancelled.json()['status']=='cancelled'
    assert (await client.post(f'/api/orders/{oid}/cancel',headers=headers('alice'))).status_code==400

@pytest.mark.asyncio
async def test_partner_approval_and_otp_hidden(app):
    client,db=app
    customer=await enroll(client,'alice');partner=await enroll(client,'driver','partner')
    order=(await client.post('/api/orders',headers=headers('alice'),json=quote_body())).json();oid=order['order_id']
    await db.orders.update_one({'order_id':oid},{'$set':{'status':'paid','pickup_signatures_completed_at':'2026-11-16T00:00:00Z'},'$unset':{'payment_plan':''}})
    assert (await client.post(f'/api/orders/{oid}/accept',headers=headers('driver'))).status_code==403
    await db.users.update_one({'user_id':partner['user_id']},{'$set':{'partner_status':'approved','partner_profile':{'vehicle_type':'mini_truck'}}})
    listing=await client.get(f'/api/orders/{oid}',headers=headers('driver'))
    assert listing.json()['pickup_otp'] is None and listing.json()['customer_email'] is None
    accepted=await client.post(f'/api/orders/{oid}/accept',headers=headers('driver'))
    assert accepted.status_code==200 and accepted.json()['pickup_otp'] is None
    bad=await client.post(f'/api/orders/{oid}/status',headers=headers('driver'),json={'status':'picked_up','otp':'wrong'})
    assert bad.status_code==400
    good=await client.post(f'/api/orders/{oid}/status',headers=headers('driver'),json={'status':'picked_up','otp':order['pickup_otp']})
    assert good.status_code==200 and good.json()['pickup_otp'] is None
    assert (await client.post(f'/api/orders/{oid}/status',headers=headers('driver'),json={'status':'delivered'})).status_code==400

@pytest.mark.asyncio
async def test_admin_bootstrap_never_promotes_existing_account(app,monkeypatch):
    _,db=app
    monkeypatch.setattr(server,'ALLOW_LEGACY_AUTH',True)
    monkeypatch.setattr(server,'ADMIN_EMAIL','existing@example.com')
    monkeypatch.setattr(server,'ADMIN_PASSWORD','new-password')
    await db.users.insert_one({'user_id':'existing','email':'existing@example.com','role':'customer','password_hash':'original'})
    await server.seed_admin()
    user=await db.users.find_one({'user_id':'existing'})
    assert user['role']=='customer' and user['password_hash']=='original'

@pytest.mark.asyncio
async def test_admin_fleet_inventory_maintenance_and_partner_payment_privacy(app):
    client,db=app
    admin=await enroll(client,'fleet-admin',None)
    await db.users.update_one({'user_id':admin['user_id']},{'$set':{'role':'admin'}})
    driver=await enroll(client,'fleet-driver','partner')
    profile={'full_name':'Fleet Driver','phone':'9000000001','city':'Coimbatore','vehicle_type':'mini_truck',
        'vehicle_number':'TN01AA1234','bank_account_holder':'Fleet Driver','bank_account_number':'123456789012',
        'bank_ifsc':'SBIN0001234','bank_name':'Test Bank','upi_id':None}
    await db.users.update_one({'user_id':driver['user_id']},{'$set':{'partner_status':'approved','partner_profile':profile}})

    vehicle_body={'registration_number':'tn 01 aa 1234','vehicle_type':'mini_truck','make':'Tata',
        'model':'Ace','year':2024,'odometer_km':12000,'partner_id':driver['user_id']}
    created=await client.post('/api/admin/vehicles',headers=headers('fleet-admin'),json=vehicle_body)
    assert created.status_code==201,created.text
    vehicle=created.json()
    assert vehicle['registration_number']=='TN01AA1234' and vehicle['partner_id']==driver['user_id']
    assert (await client.post('/api/admin/vehicles',headers=headers('fleet-admin'),json=vehicle_body)).status_code==409
    maintenance={'service_type':'Oil and filter change','service_date':'2026-12-01','odometer_km':12500,
        'cost_paise':450000,'next_service_due_km':17500,'notes':'Synthetic fleet test'}
    recorded=await client.post(f"/api/admin/vehicles/{vehicle['vehicle_id']}/maintenance",headers=headers('fleet-admin'),json=maintenance)
    assert recorded.status_code==201,recorded.text
    assert recorded.json()['cost_paise']==450000 and recorded.json()['service_date']=='2026-12-01'
    assert (await client.post(f"/api/admin/vehicles/{vehicle['vehicle_id']}/maintenance",headers=headers('fleet-admin'),
        json={**maintenance,'next_service_due_km':12000})).status_code==422
    assert (await client.post(f"/api/admin/vehicles/{vehicle['vehicle_id']}/maintenance",headers=headers('fleet-admin'),
        json={**maintenance,'odometer_km':11000})).status_code==400
    await db.orders.insert_one({'order_id':'fleet-settlement-test','status':'delivered','partner_id':driver['user_id'],
        'partner_name':'Fleet Driver','delivered_at':'2026-12-02T10:00:00Z','quote':{'partner_payout':4500},
        'settlement':{'status':'pending'}})
    listing=await client.get('/api/admin/fleet',headers=headers('fleet-admin'))
    assert listing.status_code==200
    data=listing.json()
    assert any(row['vehicle_id']==vehicle['vehicle_id'] and len(row['maintenance_logs'])==1 for row in data['vehicles'])
    partner=next(row for row in data['partners'] if row['user_id']==driver['user_id'])
    assert partner['bank_account_number_masked']=='XXXX9012' and 'bank_account_number' not in partner
    assert any(row['order_id']=='fleet-settlement-test' for row in data['settlements'])
    assert (await client.get('/api/admin/fleet',headers=headers('fleet-driver'))).status_code==403
    assert (await client.post('/api/admin/vehicles',headers=headers('fleet-driver'),json=vehicle_body)).status_code==403


@pytest.mark.asyncio
async def test_booking_quotes_use_available_fleet_and_reserve_vehicle_by_pickup_slot(app):
    client,db=app
    await enroll(client,'fleet-booking-customer')
    admin=await enroll(client,"fleet-schedule-admin",None)
    await db.users.update_one({"user_id":admin["user_id"]},{"$set":{"role":"admin"}})
    await db.fleet_vehicles.delete_many({})
    await db.fleet_vehicles.insert_one({
        "vehicle_id":"schedule-mini",
        "registration_number":"TESTSCHED1",
        "vehicle_type":"mini_truck",
        "make":"Test",
        "model":"Mini",
        "year":2024,
        "odometer_km":100,
        "partner_id":None,
        "status":"available",
        "maintenance_logs":[],
        "created_at":"2026-12-01T00:00:00Z",
        "updated_at":"2026-12-01T00:00:00Z",
    })
    from datetime import date, timedelta
    pickup_date=(date.today()+timedelta(days=2)).strftime("%d-%m-%Y")
    body={**quote_body(),"move_date":pickup_date,"time_slot":"08:00-10:00",
          "extra_stops":["Second address"]}
    quote=await client.post('/api/quote',headers=headers('fleet-booking-customer'),json=body)
    assert quote.status_code==200,quote.text
    data=quote.json()
    assert [vehicle["key"] for vehicle in data["vehicle_options"]]==["mini_truck"]
    assert data["extra_stops"]==["Second address"]
    assert any(line["label"].startswith("Extra stops") and line["amount"]==100 for line in data["charges"])

    order=await client.post('/api/orders',headers=headers('fleet-booking-customer'),json=body)
    assert order.status_code==200,order.text
    reservation=await db.fleet_reservations.find_one({"order_id":order.json()["order_id"]})
    assert reservation["vehicle_id"]=="schedule-mini" and reservation["status"]=="held"
    unavailable_status=await client.patch("/api/admin/vehicles/schedule-mini",
        headers=headers("fleet-schedule-admin"),json={"status":"inactive"})
    assert unavailable_status.status_code==409

    unavailable=await client.post('/api/quote',headers=headers('fleet-booking-customer'),json=body)
    assert unavailable.status_code==409
    other_slot=await client.post('/api/quote',headers=headers('fleet-booking-customer'),
        json={**body,"time_slot":"10:00-12:00"})
    assert other_slot.status_code==200
    await client.post(f"/api/orders/{order.json()['order_id']}/cancel",
        headers=headers('fleet-booking-customer'))
    deactivated=await client.patch("/api/admin/vehicles/schedule-mini",
        headers=headers("fleet-schedule-admin"),json={"status":"inactive"})
    assert deactivated.status_code==200
    no_active_inventory=await client.post('/api/quote',headers=headers('fleet-booking-customer'),json=body)
    assert no_active_inventory.status_code==409
    activated=await client.patch("/api/admin/vehicles/schedule-mini",
        headers=headers("fleet-schedule-admin"),json={"status":"available"})
    assert activated.status_code==200
    available_again=await client.post('/api/quote',headers=headers('fleet-booking-customer'),json=body)
    assert available_again.status_code==200


@pytest.mark.asyncio
async def test_vehicle_availability_excludes_due_service_incompatible_link_and_active_job(app):
    client,db=app
    partner=await enroll(client,"availability-partner","partner")
    await db.users.update_one({"user_id":partner["user_id"]},{"$set":{
        "partner_status":"approved","partner_profile":{"vehicle_type":"two_wheeler"},
    }})
    await db.fleet_vehicles.delete_many({})
    vehicle={
        "vehicle_id":"availability-mini","registration_number":"AVAILMINI1",
        "vehicle_type":"mini_truck","make":"Test","model":"Mini","year":2024,
        "odometer_km":100,"partner_id":partner["user_id"],"status":"available",
        "maintenance_logs":[{"next_service_due_km":100}],
    }
    await db.fleet_vehicles.insert_one(vehicle)
    body=server.QuoteRequest(**quote_body())
    assert await server.available_fleet_vehicles(body)==[]

    await db.fleet_vehicles.update_one({"vehicle_id":"availability-mini"},{"$set":{"maintenance_logs":[]}})
    assert await server.available_fleet_vehicles(body)==[]
    await db.users.update_one({"user_id":partner["user_id"]},{"$set":{"partner_profile.vehicle_type":"mini_truck"}})
    await db.orders.insert_one({"order_id":"availability-active-order","status":"in_transit","is_test":False})
    await db.fleet_reservations.insert_one({
        "vehicle_id":"availability-mini","order_id":"availability-active-order","status":"confirmed",
    })
    assert await server.available_fleet_vehicles(body)==[]


@pytest.mark.asyncio
async def test_expired_reservation_is_reused_and_duplicate_insert_race_is_reported(app,monkeypatch):
    client,db=app
    await enroll(client,"expired-hold-customer")
    await db.fleet_vehicles.delete_many({})
    await db.fleet_vehicles.insert_one({
        "vehicle_id":"expired-hold-mini","registration_number":"EXPHOLDMINI",
        "vehicle_type":"mini_truck","make":"Test","model":"Mini","year":2024,
        "odometer_km":0,"partner_id":None,"status":"available","maintenance_logs":[],
    })
    from datetime import date, timedelta
    body={**quote_body(),"move_date":(date.today()+timedelta(days=2)).strftime("%d-%m-%Y"),
          "time_slot":"08:00-10:00"}
    move_date,time_slot,_=server.fleet_schedule(server.QuoteRequest(**body))
    expired={"vehicle_id":"expired-hold-mini","order_id":"old-order","customer_id":"old-customer",
             "move_date":move_date,"time_slot":time_slot,"status":"held","expires_at":"2000-01-01T00:00:00+00:00"}
    await db.fleet_reservations.insert_one(expired)
    booked=await client.post("/api/orders",headers=headers("expired-hold-customer"),json=body)
    assert booked.status_code==200,booked.text
    reused=await db.fleet_reservations.find_one({"vehicle_id":"expired-hold-mini"})
    assert reused["order_id"]==booked.json()["order_id"] and reused["status"]=="held"

    await db.fleet_reservations.update_one({"vehicle_id":"expired-hold-mini"},{"$set":expired})
    reservations=db.fleet_reservations
    async def lose_reservation_race(*_args,**_kwargs):
        return SimpleNamespace(modified_count=0)
    monkeypatch.setattr(server.db,"fleet_reservations",SimpleNamespace(
        find_one=reservations.find_one,find=reservations.find,update_one=lose_reservation_race,
        insert_one=reservations.insert_one,
    ))
    conflict=await client.post("/api/orders",headers=headers("expired-hold-customer"),json=body)
    assert conflict.status_code==409
    assert "just booked" in conflict.json()["detail"]


@pytest.mark.asyncio
async def test_order_creation_releases_reviewed_agreement_on_reservation_or_insert_failure(app,monkeypatch):
    client,db=app
    await enroll(client,"fleet-create-failure-customer")
    body=quote_body()
    agreement_id="fleet-reservation-failure"
    await db.transfer_agreements.insert_one({"agreement_id":agreement_id,"status":"reviewed","used_at":"now"})
    async def agreement(_body,_user):
        return {"agreement_id":agreement_id,"quote":server.compute_quote(_body)}
    monkeypatch.setattr(server,"validate_booking_agreement",agreement)
    async def unavailable(*_args):
        raise HTTPException(409,"reservation unavailable")
    monkeypatch.setattr(server,"reserve_fleet_vehicle",unavailable)
    result=await client.post("/api/orders",headers=headers("fleet-create-failure-customer"),json=body)
    assert result.status_code==409
    saved=await db.transfer_agreements.find_one({"agreement_id":agreement_id})
    assert "used_at" not in saved

    async def reserved(*_args):
        return {"vehicle_id":"test","order_id":"temporary"}
    async def fail_insert(*_args,**kwargs):
        raise PyMongoError("test insert failure")
    released=AsyncMock()
    monkeypatch.setattr(server,"reserve_fleet_vehicle",reserved)
    monkeypatch.setattr(server,"release_fleet_reservation",released)
    monkeypatch.setattr(server.db,"orders",SimpleNamespace(insert_one=fail_insert))
    with pytest.raises(PyMongoError,match="test insert failure"):
        await client.post("/api/orders",headers=headers("fleet-create-failure-customer"),json=body)
    released.assert_awaited_once()


@pytest.mark.asyncio
async def test_linked_partner_order_visibility_and_expired_assignment_are_denied(app):
    client,db=app
    owner=await enroll(client,"reserved-owner","partner")
    other=await enroll(client,"reserved-other","partner")
    for partner in (owner,other):
        await db.users.update_one({"user_id":partner["user_id"]},{"$set":{
            "partner_status":"approved","partner_profile":{"vehicle_type":"mini_truck"},
        }})
    customer=await enroll(client,"reserved-customer")
    order=(await client.post("/api/orders",headers=headers("reserved-customer"),json=quote_body())).json()
    await db.orders.update_one({"order_id":order["order_id"]},{"$set":{"status":"paid"}})
    await db.fleet_reservations.update_one({"order_id":order["order_id"]},{"$set":{"linked_partner_id":owner["user_id"]}})
    hidden=await client.get(f"/api/orders/{order['order_id']}",headers=headers("reserved-other"))
    assert hidden.status_code==404
    await db.fleet_reservations.update_one({"order_id":order["order_id"]},{"$set":{"status":"released"}})
    denied=await client.post(f"/api/orders/{order['order_id']}/accept",headers=headers("reserved-other"))
    assert denied.status_code==409


@pytest.mark.asyncio
async def test_admin_vehicle_status_reports_missing_vehicle_and_concurrent_change(app,monkeypatch):
    client,db=app
    admin=await enroll(client,"status-race-admin")
    await db.users.update_one({"user_id":admin["user_id"]},{"$set":{"role":"admin"}})
    missing=await client.patch("/api/admin/vehicles/missing-status-vehicle",headers=headers("status-race-admin"),
                               json={"status":"inactive"})
    assert missing.status_code==404
    async def concurrent_update(*_args,**_kwargs):
        return SimpleNamespace(modified_count=0)
    vehicles=db.fleet_vehicles
    monkeypatch.setattr(server.db,"fleet_vehicles",SimpleNamespace(
        find_one=vehicles.find_one,update_one=concurrent_update,
    ))
    changed=await client.patch("/api/admin/vehicles/test-mini_truck-0",headers=headers("status-race-admin"),
                               json={"status":"inactive"})
    assert changed.status_code==409


@pytest.mark.asyncio
async def test_linked_fleet_vehicle_only_offers_job_to_its_partner(app):
    client,db=app
    await db.fleet_vehicles.delete_many({})
    owner=await enroll(client,"linked-fleet-owner","partner")
    other=await enroll(client,"other-fleet-partner","partner")
    for partner in (owner,other):
        await db.users.update_one({"user_id":partner["user_id"]},{"$set":{
            "partner_status":"approved",
            "partner_profile":{"vehicle_type":"mini_truck","vehicle_number":"TEST-VEHICLE"},
        }})
    await db.fleet_vehicles.insert_one({
        "vehicle_id":"linked-mini",
        "registration_number":"TESTLINKED1",
        "vehicle_type":"mini_truck",
        "make":"Test",
        "model":"Mini",
        "year":2024,
        "odometer_km":100,
        "partner_id":owner["user_id"],
        "status":"available",
        "maintenance_logs":[],
        "created_at":"2026-12-01T00:00:00Z",
        "updated_at":"2026-12-01T00:00:00Z",
    })
    customer=await enroll(client,"linked-fleet-customer")
    order=await client.post('/api/orders',headers=headers("linked-fleet-customer"),json=quote_body())
    assert order.status_code==200,order.text
    await db.orders.update_one({"order_id":order.json()["order_id"]},{"$set":{"status":"paid"}})
    assert (await client.get("/api/partner/jobs",headers=headers("other-fleet-partner"))).json()==[]
    denied=await client.post(f"/api/orders/{order.json()['order_id']}/accept",headers=headers("other-fleet-partner"))
    assert denied.status_code==409
    accepted=await client.post(f"/api/orders/{order.json()['order_id']}/accept",headers=headers("linked-fleet-owner"))
    assert accepted.status_code==200,accepted.text


def test_public_payment_base_uses_trusted_https_configuration(monkeypatch):
    monkeypatch.setattr(server,'APP_ENV','production')
    monkeypatch.setenv('PUBLIC_API_BASE_URL','https://luggease-4oe2nqwp.uc.gateway.dev')
    assert server.public_base()=='https://luggease-4oe2nqwp.uc.gateway.dev'
    monkeypatch.setenv('PUBLIC_API_BASE_URL','http://attacker.example')
    with pytest.raises(HTTPException) as error:
        server.public_base()
    assert error.value.status_code==503
    monkeypatch.delenv('PUBLIC_API_BASE_URL')
    assert server.public_base()==server.DEFAULT_PRODUCTION_PUBLIC_API_BASE_URL


@pytest.mark.asyncio
async def test_cancelled_paid_order_marks_refund_unprocessed(app):
    client,db=app
    await enroll(client,'refund-customer')
    order=(await client.post('/api/orders',headers=headers('refund-customer'),json=quote_body())).json()
    await db.orders.update_one({'order_id':order['order_id']},{'$set':{'status':'paid'},'$unset':{'payment_plan':''}})
    response=await client.post(f"/api/orders/{order['order_id']}/cancel",headers=headers('refund-customer'))
    assert response.status_code==200
    assert 'refund_note' in response.json()
    assert 'has not been processed by the app' in response.json()['refund_note']
    assert 'support@innovease-ai.in' in response.json()['refund_note']


@pytest.mark.asyncio
async def test_cancel_detects_concurrent_status_change(app,monkeypatch):
    client,db=app
    await enroll(client,'alice')
    order=(await client.post('/api/orders',headers=headers('alice'),json=quote_body())).json()
    real=server.get_order_for
    async def race(oid,user):
        snapshot=await real(oid,user)
        await db.orders.update_one({'order_id':oid},{'$set':{'status':'in_transit'}})
        return snapshot
    monkeypatch.setattr(server,'get_order_for',race)
    result=await client.post(f"/api/orders/{order['order_id']}/cancel",headers=headers('alice'))
    assert result.status_code==409
    assert (await db.orders.find_one({'order_id':order['order_id']}))['status']=='in_transit'

@pytest.mark.asyncio
async def test_concurrent_enrollment_creates_one_profile(app):
    client,db = app
    responses = await asyncio.gather(*[client.post('/api/auth/firebase/session',headers=headers('simultaneous')) for _ in range(5)])
    assert all(r.status_code == 200 for r in responses), [(r.status_code, r.text) for r in responses]
    assert len({r.json()['user_id'] for r in responses}) == 1
    assert await db.users.count_documents({'firebase_uid':'simultaneous'}) == 1

@pytest.mark.asyncio
async def test_legacy_demo_seeding_cannot_create_unusable_firebase_accounts(app):
    client,db = app
    user = await enroll(client,'administrator',None)
    await db.users.update_one({'user_id':user['user_id']},{'$set':{'role':'admin'}})
    response = await client.post('/api/admin/seed-test-users',headers=headers('administrator'))
    assert response.status_code == 410
    assert await db.users.count_documents({}) == 1

@pytest.mark.asyncio
async def test_same_uid_insert_between_profile_lookups_is_not_a_legacy_collision(monkeypatch):
    existing={'user_id':'one','firebase_uid':'verified-uid','email':'alice@example.com','role':'customer'}
    users=type('Users',(),{})()
    users.find_one=AsyncMock(side_effect=[None,existing])
    monkeypatch.setattr(server,'db',type('Database',(),{'users':users})())
    profile=await server.firebase_profile({'uid':'verified-uid','email':'alice@example.com'},create=True)
    assert profile==existing

@pytest.mark.asyncio
async def test_places_require_login_and_validate_input(app, monkeypatch):
    client, _ = app
    assert (await client.get('/api/places/autocomplete?input=Coimbatore&session_token=abcdefghijklmnop')).status_code == 401
    await enroll(client, 'alice')
    stub = AsyncMock(return_value={'suggestions': [{'place_id':'abc', 'title':'Coimbatore', 'subtitle':'Tamil Nadu'}]})
    monkeypatch.setattr(server.google_places, 'autocomplete', stub)
    assert (await client.get('/api/places/autocomplete?input=Co&session_token=abcdefghijklmnop', headers=headers('alice'))).status_code == 422
    result = await client.get('/api/places/autocomplete?input=Coimbatore&session_token=abcdefghijklmnop', headers=headers('alice'))
    assert result.status_code == 200 and result.json()['suggestions'][0]['place_id'] == 'abc'
    stub.assert_awaited_once_with('Coimbatore', 'abcdefghijklmnop')
    details = AsyncMock(return_value={'address':'Coimbatore, Tamil Nadu, India', 'state':'Tamil Nadu', 'place_id':'abc'})
    monkeypatch.setattr(server.google_places, 'details', details)
    result = await client.get('/api/places/details/abc?session_token=abcdefghijklmnop', headers=headers('alice'))
    assert result.status_code == 200 and result.json()['state'] == 'Tamil Nadu'
    assert (await client.get('/api/places/details/abc?session_token=bad', headers=headers('alice'))).status_code == 422

@pytest.mark.asyncio
async def test_sales_invoice_private_and_only_after_payment(app):
    from io import BytesIO
    from pypdf import PdfReader
    client, db = app
    await enroll(client, 'alice'); await enroll(client, 'bob'); await enroll(client, 'driver', 'partner')
    order = (await client.post('/api/orders', headers=headers('alice'), json=quote_body())).json()
    path = f"/api/orders/{order['order_id']}/invoice.pdf"
    assert (await client.get(path)).status_code == 401
    assert (await client.get(path, headers=headers('bob'))).status_code == 404
    assert (await client.get(path, headers=headers('alice'))).status_code == 409
    order['pickup_otp']='PRIVATE-PICKUP-CODE-SENTINEL'
    supplier = {**server.SUPPLIER, 'name':'Historical Supplier LLP'}
    await db.orders.update_one({'order_id': order['order_id']}, {'$set': {
        'pickup_otp':order['pickup_otp'], 'invoice_no':'LE/TEST/001', 'invoice_date':'2026-11-15T00:00:00Z', 'status':'paid', 'invoice_supplier':supplier}})
    assert (await client.get(path, headers=headers('driver'))).status_code == 404
    result = await client.get(path, headers=headers('alice'))
    assert result.status_code == 200 and result.content.startswith(b'%PDF')
    assert result.headers['cache-control'] == 'private, no-store'
    assert 'LuggEase-Sales-Invoice-LE-TEST-001.pdf' in result.headers['content-disposition']
    document = PdfReader(BytesIO(result.content))
    content = '\n'.join(p.extract_text() for p in document.pages)
    assert 'Historical Supplier LLP' in content and 'SALES INVOICE' in content
    assert order['pickup_otp'] not in content
    assert 'pickup otp' not in content.lower() and 'pickup code' not in content.lower()

@pytest.mark.asyncio
async def test_payment_snapshots_invoice_supplier_once(app, monkeypatch):
    import hashlib
    import hmac
    from types import SimpleNamespace
    client, db = app
    owner = await enroll(client, 'alice')
    order = (await client.post('/api/orders', headers=headers('alice'), json=quote_body())).json()
    await db.orders.update_one({'order_id':order['order_id']}, {'$set':{'razorpay_order_id':'test_rzp','amount_paise':10000},'$unset':{'payment_plan':''}})
    monkeypatch.setenv('RAZORPAY_KEY_SECRET','isolated-test-secret')
    payment=SimpleNamespace(fetch=lambda _: {'order_id':'test_rzp','amount':10000,'currency':'INR','status':'captured','method':'test'})
    monkeypatch.setattr(server,'rzp_client',lambda: SimpleNamespace(payment=payment))
    signature=hmac.new(b'isolated-test-secret',b'test_rzp|test_payment',hashlib.sha256).hexdigest()
    paid=await server.mark_paid('test_rzp','test_payment',signature,owner['user_id'])
    assert paid['invoice_supplier']==server.SUPPLIER and paid['invoice_no']
    original=paid['invoice_supplier']['name']
    monkeypatch.setitem(server.SUPPLIER,'name','Future supplier name')
    repeated=await server.mark_paid('test_rzp','test_payment',signature,owner['user_id'])
    assert repeated['invoice_supplier']['name']==original and repeated['invoice_no']==paid['invoice_no']


@pytest.mark.asyncio
async def test_places_limit_bounds_upstream_cost(app,monkeypatch):
    from datetime import timedelta
    client,db=app
    instant=server.now_utc()
    monkeypatch.setattr(server,'now_utc',lambda:instant)
    for _ in range(60): await server.limit_places({'user_id':'bounded'})
    with pytest.raises(HTTPException) as error: await server.limit_places({'user_id':'bounded'})
    assert error.value.status_code==429
    monkeypatch.setattr(server,'now_utc',lambda:instant+timedelta(seconds=61))
    await server.limit_places({'user_id':'bounded'})
