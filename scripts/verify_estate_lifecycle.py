"""Validate old estate data and real PostgreSQL transaction ordering on a disposable database."""

import os
from datetime import datetime

from psycopg2.errors import SerializationFailure

from odoo import SUPERUSER_ID, Command, api

PREFIX = "estate_lifecycle_qa"
START = datetime(2030, 1, 2, 10)


def mark_fixture(env, key, record):
    env["ir.model.data"].create({
        "module": PREFIX, "name": key, "model": record._name, "res_id": record.id, "noupdate": True,
    })
    return record


def open_property(env, name, **values):
    property_record = env["estate.property"].create({"name": name, "expected_price": 600000, **values})
    property_record.action_list()
    return property_record


def schedule_visit(env, property_record):
    return env["estate.property.visit"].create({
        "name": "Estate lifecycle verification visit", "property_id": property_record.id, "start_at": START,
    })


def add_offer(env, property_record, buyer, price):
    return env["estate.property.offer"].create({
        "property_id": property_record.id, "buyer_id": buyer.id, "price": price,
    })


def prepare_historical_data(env):
    assert "company_id" not in env["estate.property"]._fields, "Use the previous addon version in the baseline phase."
    main = env.ref("base.main_company")
    branch = mark_fixture(env, "branch", env["res.company"].create({"name": "Estate migration branch"}))
    owner = env["res.users"].with_context(no_reset_password=True).create({
        "name": "Estate migration owner", "login": "estate.migration.owner", "company_id": branch.id,
        "company_ids": [Command.set([branch.id])],
        "groups_id": [Command.set(env.ref("estate_practice.group_estate_agent").ids)],
    })
    buyer = env["res.partner"].create({"name": "Estate migration shared purchaser"})
    fallback = env["estate.property"].create({
        "name": "Estate legacy unassigned", "expected_price": 500000, "agent_id": False,
    })
    mark_fixture(env, "without_owner", fallback)

    sold = mark_fixture(env, "sold", open_property(env, "Estate legacy sold", agent_id=owner.id))
    mark_fixture(env, "sold_visit", schedule_visit(env, sold))
    done = mark_fixture(env, "completed_visit", schedule_visit(env, sold))
    done.action_mark_done()
    winner = mark_fixture(env, "winner", add_offer(env, sold, buyer, 610000))
    pending = mark_fixture(env, "reconcile", add_offer(env, sold, buyer, 640000))
    (winner | pending).action_submit()
    winner.action_accept()
    sold.action_mark_sold()

    cancelled = mark_fixture(env, "cancelled", open_property(env, "Estate legacy cancelled"))
    mark_fixture(env, "cancelled_visit", schedule_visit(env, cancelled))
    cancel_offer = mark_fixture(env, "cancelled_offer", add_offer(env, cancelled, buyer, 660000))
    cancel_offer.action_submit()
    cancelled.action_cancel()

    suspect = mark_fixture(env, "suspect", open_property(env, "Estate legacy uncertain accepted amount"))
    suspect_offer = add_offer(env, suspect, buyer, 620000)
    suspect_pending = mark_fixture(env, "suspect_pending", add_offer(env, suspect, buyer, 650000))
    (suspect_offer | suspect_pending).action_submit()
    suspect_offer.action_accept()
    env.flush_all()

    # Fixtures reproduce records an old writer stored, beyond what normal workflow permits today.
    # These statements only run against synthetic rows in the disposable verification database.
    env.cr.execute("ALTER TABLE estate_property ADD COLUMN IF NOT EXISTS company_id integer")
    env.cr.execute("UPDATE estate_property SET company_id = NULL WHERE id IN %s", [tuple((sold | fallback).ids)])
    env.cr.execute("UPDATE estate_property_offer SET state = 'submitted' WHERE id IN %s",
                   [tuple((pending | suspect_pending).ids)])
    env.cr.execute("UPDATE estate_property SET highest_offer = %s WHERE id = %s", [640000, sold.id])
    env.cr.execute("UPDATE estate_property SET selling_price = %s WHERE id = %s", [620001, suspect.id])
    env.cr.execute("SELECT count(*) FROM estate_property WHERE id IN %s AND company_id IS NULL",
                   [tuple((sold | fallback).ids)])
    assert env.cr.fetchone()[0] == 2
    env.cr.commit()
    print(f"Prepared estate historical anomaly fixtures; companies {main.id} and {branch.id}.")


def verify_migrated_data(env):
    def record(key):
        return env.ref(f"{PREFIX}.{key}")

    sold, winning_offer = record("sold"), record("winner")
    assert sold.state == "sold" and sold.company_id == record("branch")
    assert sold.accepted_offer_id == winning_offer and sold.buyer_id == winning_offer.buyer_id
    assert sold.selling_price == 610000 and sold.highest_offer == 610000
    assert record("reconcile").state == "rejected"
    assert record("sold_visit").state == "cancelled"
    assert record("completed_visit").state == "done"
    assert record("sold_visit").company_id == winning_offer.company_id == sold.company_id
    assert record("without_owner").company_id == env.ref("base.main_company")
    assert record("cancelled").state == "cancelled"
    assert record("cancelled_offer").state == "rejected"
    assert record("cancelled_visit").state == "cancelled"
    assert record("suspect").selling_price == 620001 and record("suspect_pending").state == "submitted"
    print("Estate lifecycle upgrade verified: backfill, terminal activity, safe repair and ambiguous data preservation.")


def verify_concurrent_visit(env):
    assert not env.registry.in_test_mode()
    with env.registry.cursor() as setup_cr:
        setup = api.Environment(setup_cr, SUPERUSER_ID, {})
        property_id = open_property(setup, "Estate race: booking vs cancellation").id

    # Keep the cancellation transaction's read snapshot open while a second connection commits the booking.
    with env.registry.cursor() as old_cr:
        closing = api.Environment(old_cr, SUPERUSER_ID, {})
        property_record = closing["estate.property"].browse(property_id)
        assert property_record.state == "listed"
        old_cr.execute("SHOW transaction_isolation")
        assert old_cr.fetchone()[0] == "repeatable read"

        with env.registry.cursor() as new_cr:
            booking = api.Environment(new_cr, SUPERUSER_ID, {})
            visit_id = schedule_visit(booking, booking["estate.property"].browse(property_id)).id

        try:
            property_record.action_cancel(request_id="race-cancel")
        except SerializationFailure as error:
            assert error.pgcode == "40001"
            old_cr.rollback()
        else:
            raise AssertionError("The obsolete cancellation snapshot should get a serialization failure.")

    with env.registry.cursor() as retry_cr:
        retry = api.Environment(retry_cr, SUPERUSER_ID, {})
        assert retry["estate.property"].browse(property_id).action_cancel(request_id="race-cancel")

    with env.registry.cursor() as read_cr:
        reading = api.Environment(read_cr, SUPERUSER_ID, {})
        property_record = reading["estate.property"].browse(property_id)
        visit = reading["estate.property.visit"].browse(visit_id)
        assert property_record.state == "cancelled" and visit.state == "cancelled"
        assert property_record.action_cancel(request_id="race-cancel")
        assert reading["estate.workflow.request"].search_count([("property_id", "=", property_id)]) == 1
    print("Estate visit race verified: stale snapshot retried, visit closed once, one request receipt.")


if env.cr.dbname != "odoo_portfolio" and not env.cr.dbname.startswith("odoo_estate_audit_"):
    raise RuntimeError("Use a disposable estate verification database.")
phase = os.environ["ODOO_ESTATE_LIFECYCLE_PHASE"]
{
    "baseline": prepare_historical_data,
    "upgraded": verify_migrated_data,
    "concurrency": verify_concurrent_visit,
}[phase](env)
