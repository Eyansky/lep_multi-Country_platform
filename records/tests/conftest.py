from concurrent.futures import ThreadPoolExecutor
from datetime import date
from threading import Event

import pytest
from django.db import connection, connections, transaction

from accounts.models import User
from countries.models import Country, CountryConfig
from records.models import BeneficiaryRecord, District, Program


@pytest.fixture
def make_country():
    def create(code, name, **flags):
        country = Country.objects.create(code=code, name=name, is_active=True)
        CountryConfig.objects.create(country=country, **flags)
        return country

    return create


@pytest.fixture
def local_refs(make_country):
    country = make_country("WES", "Westeros")
    district = District.objects.create(country=country, name="North")
    program = Program.objects.create(country=country, name="Food Assistance")
    return country, district, program


@pytest.fixture
def record_fields(local_refs):
    country, district, program = local_refs
    return {
        "country": country,
        "district": district,
        "program": program,
        "beneficiary_reference": "LEP-001",
        "registration_date": date(2025, 4, 1),
        "status": BeneficiaryRecord.Status.ACTIVE,
        "created_by": User.objects.create_user("creator"),
    }


@pytest.fixture
def run_during_row_lock():
    if connection.vendor != "postgresql":
        pytest.skip("Requires PostgreSQL row locks.")

    def run(row, operation, before_commit):
        model = type(row)
        waiting = Event()

        def observe_lock(execute, sql, params, many, context):
            if "FOR UPDATE" in sql and f'FROM "{model._meta.db_table}"' in sql:
                waiting.set()
            return execute(sql, params, many, context)

        def worker():
            try:
                with connection.execute_wrapper(observe_lock):
                    return operation()
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=1) as executor:
            with transaction.atomic():
                model.objects.select_for_update().get(pk=row.pk)
                result = executor.submit(worker)
                assert waiting.wait(5), f"Expected a lock on {model._meta.label}."
                before_commit()
            return result.result(timeout=10)

    return run
