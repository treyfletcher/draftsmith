"""The shared store contract, over DynamoDB Local through ``boto3`` (R61, AC22).

The class body is empty on purpose. Every case comes from
``tests/dynamo_contract.py``, the same class the offline suite runs over its
client double; only the ``table`` fixture (``conftest.py``) differs. A case
that passes there and fails here means the double is wrong about DynamoDB.
Adding, overriding or dropping a case here would break the equality of the two
runs, and ``tests/test_dynamodb_suite_wiring.py`` fails if this body stops
being empty or the two trees stop collecting the same cases.
"""

from __future__ import annotations

from tests.dynamo_contract import DynamoStoreContract


class TestStoreContractOverDynamoDBLocal(DynamoStoreContract):
    pass
