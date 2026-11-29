"""money — what is in the wallet, and what spent it.

    GET /v1/billing/balance   get_billing_balance
    GET /v1/billing/usage     get_billing_usage

Neither call takes an org: both derive the tenant SERVER-side from the token's
``owner`` claim, so a key can only ever read its own money. There is no org
argument to pass.

``GET /v1/billing/balance`` returns a typed ``BillingCommerceBalance``;
``GET /v1/billing/usage`` still declares no response ``content`` in the spec, so
its payload is read through ``get_billing_usage_without_preload_content``.

    python -m examples.money
"""

import json

from hanzoai.cloud import BillingApi
from examples.client import run, client


def main() -> None:
    with client() as api:
        billing = BillingApi(api)
        balance = billing.get_billing_balance()
        print(f"balance: {json.dumps(balance.to_dict(), indent=2)}")

        response = billing.get_billing_usage_without_preload_content()
        body = response.read()
        # The raw variant does NOT raise on a 4xx — that check is part of the
        # typed deserialization this operation does not have. Without this,
        # a 401 body prints as though it were the usage ledger.
        if response.status >= 400:
            raise SystemExit(f"HTTP {response.status}: {body.decode(errors='replace')}")
        print(f"usage: {json.dumps(json.loads(body), indent=2)}")


if __name__ == "__main__":
    run(main)
